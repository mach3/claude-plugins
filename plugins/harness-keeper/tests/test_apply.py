import json
import os
import sys
import tempfile
import unittest

from helpers import SECRET, Project, fake_bin, git, read, run, script, snapshot, write

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(script("scripts", "apply.py")))

import audit  # noqa: E402
import report  # noqa: E402
from test_inspect import Run, finding  # noqa: E402
from test_lint_mcp import Transcripts  # noqa: E402
from test_probe import OPEN, answer, path_of, skills  # noqa: E402

APPLY = script("scripts", "apply.py")
CLAUDE = ("# Project\n\nUse tabs everywhere.\nUse spaces everywhere.\n\n"
          "See [the guide](docs/gone.md).\n")
TABS = finding("C1", "CLAUDE.md", "Use tabs everywhere.", title="Tabs or spaces")
BOTH = dict(TABS, locations=[{"file": "CLAUDE.md", "quote": "Use tabs everywhere."},
                             {"file": "CLAUDE.md", "quote": "Use spaces everywhere."}])
ENVELOPE = {"schema_version": 1, "producer": "audit", "generated_at": "2026-12-24T00:00:00Z",
            "plugin_commit": None, "repo": {"head": None, "dirty": None}}
FAKE_GH = """#!%s
import os, sys
d = os.environ["FAKE_GH"]
with open(os.path.join(d, "calls.log"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
path = os.path.join(d, "issue.json")
if not os.path.exists(path):
    sys.exit("HTTP 404: Not Found")
sys.stdout.write(open(path).read())
"""


def stored(raw, **changes):
    f = {"check": raw["check"], "source": "inspect", "severity": "warning", "kind": "defect",
         "status": "open", "title": raw["title"], "evidence": raw["evidence"],
         "locations": [dict(loc, line=None) for loc in raw["locations"]],
         "suggestion": raw["suggestion"], "origin": None, "derived_from": None}
    f.update(changes)
    return dict(f, id=changes.get("id") or report.finding_id(f))


def lint_finding(check, rel, quote, **changes):
    return stored(finding(check, rel, quote), source="lint", **changes)


def settings(**value):
    return json.dumps(value, indent=2) + "\n"


class Apply:
    def __init__(self, test, files=None, untracked=(), **kwargs):
        self.test = test
        self.p = Project(files if files is not None else {"CLAUDE.md": CLAUDE}, **kwargs)
        test.addCleanup(self.p.close)
        for rel, text in untracked:
            self.p.write(rel, text)
        self.work = tempfile.TemporaryDirectory()
        test.addCleanup(self.work.cleanup)
        self.dir = None
        bin_dir = fake_bin(os.path.join(self.work.name, "bin"), FAKE_GH % sys.executable)
        self.env = self.p.env(FAKE_GH=self.work.name, PATH=bin_dir)

    def call(self, *args, status=0):
        result = run(APPLY, *args, cwd=self.p.root, env=self.env)
        self.test.assertEqual(result.returncode, status, result.stderr)
        self.stderr = result.stderr
        return json.loads(result.stdout) if result.stdout.strip() else None

    def report(self, *findings, groups=(), **envelope):
        path = os.path.join(self.work.name, "report.json")
        write(path, json.dumps(dict(ENVELOPE, findings=findings, groups=list(groups), **envelope)))
        return path

    def prepare(self, source="latest", status=0):
        out = self.call("prepare", os.path.realpath(self.work.name), source, status=status)
        if out:
            self.dir = out["run"]
            self.state = json.loads(read(os.path.join(self.dir, "state.json")))
        return out

    def prepare_findings(self, *findings):
        return self.prepare(self.report(*findings))

    def prepare_lint(self):
        self.p.report(self.test)
        self.prepare()
        out = {}
        for r in self.state["records"]:
            out.setdefault(r["check"], []).append(r)
        return out

    def statuses(self):
        return {r["id"]: r["status"] for r in self.state["records"]}

    def plan(self, *fixes, dropped=()):
        write(os.path.join(self.dir, "plan.json"), json.dumps(
            {"fixes": list(fixes), "dropped": [{"finding": d, "reason": "r"} for d in dropped]}))
        return self.call("plan", self.dir)

    def accept(self, *fixes, **kwargs):
        out = self.plan(*fixes, **kwargs)
        self.test.assertEqual(out["problems"], [])
        return {f["path"]: f for f in out["files"]}

    def verify(self, *numbers):
        return self.call("verify", self.dir, *map(str, numbers or (1,)))

    def raw_run(self):
        return "".join(read(os.path.join(base, name))
                       for base, _, names in os.walk(self.dir) for name in names)


def fix(ids, files=("CLAUDE.md",), **extra):
    return dict({"title": "A fix", "action": "remove", "findings": list(ids),
                 "files": list(files), "delete": []}, **extra)


def verdicts(out):
    return {f["id"]: f["status"] for f in out["findings"]}


class SourceTest(unittest.TestCase):
    def setUp(self):
        self.a = Apply(self)
        git(self.a.p.root, "remote", "add", "origin", "https://github.com/acme/api.git")
        self.f = stored(TABS)

    def issue(self, **changes):
        item = {"number": 7, "author_association": "OWNER", "title": "Fix the rules",
                "state": "closed", "html_url": "https://github.com/acme/api/issues/7",
                "body": audit.issue_body("Why", [self.f], ENVELOPE)}
        item.update(changes)
        write(os.path.join(self.a.work.name, "issue.json"), json.dumps(item))

    def test_latest_and_a_relative_report_path(self):
        self.a.prepare(status=2)
        self.assertIn("no report", self.a.stderr)
        r = Run(self, project=self.a.p)
        r.reply("file", [TABS])
        written, _, _ = r.finish()
        for source in ("latest", os.path.relpath(written["json"], self.a.p.root)):
            with self.subTest(source=source):
                out = self.a.prepare(source)
                self.assertIn(self.f["id"], out["applicable"])
                self.assertEqual((out["source"]["kind"], out["source"]["path"]),
                                 ("report", written["json"]))

    def test_an_issue_by_number_and_url(self):
        self.issue()
        for source in ("7", "https://github.com/ACME/api/issues/7"):
            with self.subTest(source=source):
                out = self.a.prepare(source)
                self.assertEqual(out["applicable"], [self.f["id"]])
                self.assertEqual(out["source"], {
                    "kind": "issue", "path": None, "url": "https://github.com/acme/api/issues/7",
                    "title": "Fix the rules", "state": "closed", "producer": "audit",
                    "generated_at": "2026-12-24T00:00:00Z"})
                self.assertIn("## Fix the rules", read(out["findings"]))
        self.assertEqual(set(read(os.path.join(self.a.work.name, "calls.log")).splitlines()),
                         {"api repos/acme/api/issues/7"})

    def test_only_the_last_block_counts(self):
        other = audit.issue_block(ENVELOPE, [stored(BOTH)])
        self.issue(body=other + audit.issue_block(ENVELOPE, [self.f]))
        self.assertEqual(self.a.prepare("7")["applicable"], [self.f["id"]])

    def test_refused_issues(self):
        cases = {
            "not opened by": {"author_association": "NONE"},
            "pull request": {"pull_request": {}},
            "now at": {"html_url": "https://github.com/acme/other/issues/9"},
            "no harness-keeper findings block": {"body": "text"},
            "schema_version": {"body": audit.issue_block(dict(ENVELOPE, schema_version=2),
                                                         [self.f])},
        }
        for message, changes in cases.items():
            with self.subTest(message=message):
                self.issue(**changes)
                self.a.prepare("7", status=2)
                self.assertIn(message, self.a.stderr)
        self.issue()
        for source in ("https://github.com/other/api/issues/7",
                       "https://github.com/acme/api/pull/7"):
            with self.subTest(source=source):
                self.a.prepare(source, status=2)

    def test_an_issue_about_a_guarded_file_has_no_title(self):
        self.a.p.write(".mcp.json", SecretTest.LITERAL)
        body = audit.issue_block(ENVELOPE, [SecretTest.quoting(self), self.f])
        self.issue(title="Drop %s" % SECRET, body=body)
        out = self.a.prepare("7")
        self.assertIsNone(out["source"]["title"])
        self.assertNotIn(SECRET, json.dumps(out) + self.a.raw_run())

    def test_an_invalid_finding_hides_the_title_only_when_a_file_is_guarded(self):
        body = audit.issue_block(
            ENVELOPE, [self.f, stored(TABS, id="C1-00000000"), {"check": "C1"}])
        self.issue(body=body)
        out = self.a.prepare("7")
        self.assertEqual((out["counts"]["invalid"], out["source"]["title"]), (2, "Fix the rules"))
        self.assertIn("## Fix the rules", read(out["findings"]))
        self.a.p.write(".mcp.json", SecretTest.LITERAL)
        out = self.a.prepare("7")
        self.assertIsNone(out["source"]["title"])
        self.assertNotIn("Fix the rules", self.a.raw_run())

    def test_a_finding_that_may_be_an_invalid_m3_hides_the_title(self):
        m3 = lint_finding("M3", ".mcp.json", "mcpServers.db.env.DB_PASSWORD", id="M3-00000000")
        for bad in (m3, dict(m3, check="M33"), dict(m3, check=None), "M3"):
            with self.subTest(bad=bad):
                self.issue(title="Drop %s" % SECRET, body=audit.issue_block(ENVELOPE, [bad]))
                out = self.a.prepare("7")
                self.assertEqual(out["counts"]["invalid"], 1)
                self.assertNotIn(SECRET, json.dumps(out) + self.a.raw_run())

    def test_the_reason_of_an_invalid_finding_leaves_out_what_may_be_a_secret(self):
        m3 = lint_finding("M3", ".mcp.json", "mcpServers.db.env.DB_PASSWORD")
        c1 = dict(self.f, severity="oops; findings[0]: %s" % SECRET)
        path = dict(m3, locations=[dict(m3["locations"][0], file="../%s" % SECRET)])
        cases = {"severity": ([dict(m3, severity=SECRET)], "findings[0].severity"),
                 "file": ([path], "findings[0].locations[0].file"),
                 "beside an M3 finding": ([c1, m3], "findings[0].severity")}
        for name, (findings, place) in cases.items():
            with self.subTest(name=name):
                out = self.a.prepare_findings(*findings)
                record, = [r for r in self.a.state["records"] if r["status"] == "invalid"]
                self.assertTrue(record["reason"].startswith(place + ": "), record["reason"])
                self.assertNotIn(SECRET, json.dumps(out) + self.a.raw_run())
        self.a.prepare_findings(dict(self.f, severity="oops"))
        self.assertIn("'oops' is not one of", self.a.state["records"][0]["reason"])

    def test_an_issue_does_not_take_over_an_entry_it_leaves_out(self):
        rel, rules = ".claude/settings.json", ["Read(/Users/ann/a/x)", "Read(/Users/ann/b/x)"]
        self.a.p.write(rel, settings(permissions={"allow": rules}))
        second = self.a.prepare_lint()["P6"][1]["finding"]
        self.issue(body=audit.issue_block(ENVELOPE, [second]))
        self.a.p.write(rel, settings(permissions={"allow": rules[:1]}))
        self.a.prepare("7")
        record, = self.a.state["records"]
        self.assertEqual(record["status"], "stale")
        self.assertIn("run audit again", record["reason"])

    def test_an_invalid_finding_hides_the_title_when_a_file_held_a_secret(self):
        held = lint_finding("M3", ".mcp.json", "mcpServers.db.env.DB_PASSWORD")
        body = audit.issue_block(ENVELOPE, [held, {"check": "C1"}])
        self.issue(title="Drop %s" % SECRET, body=body)
        self.a.p.write(".mcp.json", SecretTest.LITERAL.replace(SECRET, "${DB}"))
        out = self.a.prepare("7")
        self.assertEqual((out["guarded"], out["counts"]["invalid"]), ({}, 1))
        self.assertNotIn(SECRET, json.dumps(out) + self.a.raw_run())

    def test_gh_failing_and_no_github_origin(self):
        self.a.prepare("7", status=2)
        self.assertIn("404", self.a.stderr)
        git(self.a.p.root, "remote", "set-url", "origin", "https://gitlab.com/acme/api.git")
        self.a.prepare("7", status=2)
        self.assertIn("not on github.com", self.a.stderr)

    def test_unreadable_reports(self):
        self.a.prepare("missing.json", status=2)
        self.a.prepare(self.a.report(self.f, schema_version=2), status=2)
        self.assertIn("schema_version", self.a.stderr)


class StatusTest(unittest.TestCase):
    def status(self, a, *findings):
        a.prepare_findings(*findings)
        return [r["status"] for r in a.state["records"]]

    def test_inspect_quotes(self):
        a = Apply(self)
        gone = {"file": "CLAUDE.md", "quote": "Use nothing at all."}
        self.assertEqual(self.status(a, stored(BOTH)), ["holds"])
        changed = stored(dict(BOTH, locations=[BOTH["locations"][0], gone]))
        self.assertEqual(self.status(a, changed), ["changed"])
        self.assertIn("No longer in the file:\n\n- `CLAUDE.md`\n  > Use nothing at all.",
                      read(os.path.join(a.dir, "findings.md")))
        self.assertEqual(self.status(a, stored(dict(BOTH, locations=[gone]))), ["stale"])
        deleted = {"file": "docs/old.md", "quote": "A line of old text."}
        self.assertEqual(self.status(a, stored(dict(
            BOTH, locations=[BOTH["locations"][0], deleted]))), ["stale"])

    def test_a_stale_finding_is_reported_with_its_reason(self):
        a = Apply(self)
        gone = stored(finding("C1", "CLAUDE.md", "Use nothing at all."))
        out = a.prepare_findings(stored(TABS), gone)
        self.assertEqual((out["counts"]["stale"], out["applicable"]), (1, [stored(TABS)["id"]]))
        self.assertIn("## stale\n\n- %s: A problem | CLAUDE.md | its quotes are no longer in the "
                      "files" % gone["id"], read(out["findings"]).split("# Not applied")[1])

    def test_a_redacted_quote_still_holds(self):
        token = "ghp_" + "A" * 20
        a = Apply(self, {"CLAUDE.md": "Log in with %s first.\n" % token})
        f = stored(finding("C3", "CLAUDE.md", "Log in with <redacted> first."))
        self.assertEqual(self.status(a, f), ["holds"])
        self.assertNotIn(token, a.raw_run())

    def test_lint_findings(self):
        a = Apply(self)
        found = a.prepare_lint()["S4"][0]
        self.assertEqual(found["status"], "holds")
        self.assertEqual(found["finding"]["locations"][0]["line"], 6)
        a.p.write("docs/gone.md", "x")
        a.prepare()
        self.assertEqual(a.statuses()[found["id"]], "stale")
        self.assertEqual(self.status(a, lint_finding("M1", ".mcp.json", "mcpServers.a")), ["stale"])
        a.p.write(".mcp.json", settings(mcpServers={"a": {"command": "x"}}))
        self.assertEqual(self.status(a, lint_finding("M1", ".mcp.json", "mcpServers.a")),
                         ["unchecked"])

    def test_an_entry_that_moved_in_its_list_still_holds(self):
        def allow(*rules):
            return settings(permissions={"allow": list(rules)})

        rel, bad, third = ".claude/settings.json", "Read(/Users/ann/a/x)", "Read(/Users/ann/b/x)"
        a = Apply(self, {rel: allow("Bash(ls)", bad, third)})
        first, second = [r["id"] for r in a.prepare_lint()["P6"]]
        source = a.report(*[r["finding"] for r in a.state["records"] if r["check"] == "P6"])
        a.p.write(rel, allow(bad))
        self.assertEqual(a.prepare(source)["applicable"], [first])
        self.assertEqual(a.statuses()[second], "stale")
        self.assertIn("permissions.allow[0]", read(os.path.join(a.dir, "findings.md")))
        a.accept(fix([first], [rel]))
        self.assertEqual(verdicts(a.verify()), {first: "remains"})
        a.p.write(rel, allow())
        self.assertEqual(verdicts(a.verify()), {first: "gone"})

    def test_the_current_lint_finding_replaces_the_stored_one(self):
        a = Apply(self)
        a.prepare_lint()
        old = dict(a.state["records"][0]["finding"], evidence="Do something else instead.")
        old["locations"] = [dict(old["locations"][0], line=99)]
        a.prepare_findings(old)
        now = a.state["records"][0]["finding"]
        self.assertEqual((now["locations"][0]["line"], now["evidence"]),
                         (6, "Nothing exists at the linked path."))

    def test_candidates_are_never_applicable(self):
        a = Apply(self)
        self.assertEqual(self.status(
            a, stored(dict(TABS, check="C7"), kind="defect"),
            stored(dict(TABS, check="C5"), kind="ablate_candidate"),
            lint_finding("C13", "CLAUDE.md", "Use tabs everywhere.")),
            ["ablate", "ablate", "unjudged"])

    def test_a_defect_of_a_check_that_may_give_candidates_is_applicable(self):
        a = Apply(self)
        self.assertEqual(self.status(a, stored(dict(TABS, check="C5"), kind="defect")), ["holds"])

    def test_findings_that_cannot_be_trusted(self):
        a = Apply(self, untracked=[(".env", "KEY=value-of-key\n")])
        quote = "KEY=value-of-key"
        cases = {
            "id": stored(TABS, id="C1-00000000"),
            "source": stored(TABS, source="lint"),
            "lint check from inspect": stored(finding("S4", "CLAUDE.md", "Use tabs everywhere.")),
            "probe": stored(TABS, source="probe"),
            "outside the harness": stored(finding("D4", ".env", quote)),
            "short quote": stored(finding("C1", "CLAUDE.md", "Use")),
            "parent directory": stored(TABS, locations=[{"file": "../x", "line": None,
                                                         "quote": "Use tabs everywhere."}]),
            "missing field": {k: v for k, v in stored(TABS).items() if k != "evidence"},
            "not an object": "C1",
        }
        for name, f in cases.items():
            with self.subTest(name=name):
                self.assertEqual(self.status(a, f), ["invalid"])
        self.assertEqual(self.status(a, stored(finding("D4", "gone.env", quote))), ["stale"])

    def test_code_checks_may_quote_tracked_project_files(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE, "package.json": '{"name": "acme-api"}\n'})
        quote = '"name": "acme-api"'
        self.assertEqual(self.status(a, stored(finding("D4", "package.json", quote)),
                                     stored(finding("C1", "package.json", quote))),
                         ["invalid", "holds"])

    def test_rejected_and_replaced_findings_are_left_out(self):
        a = Apply(self)
        first = stored(TABS)
        self.assertEqual(self.status(a, first, stored(BOTH, derived_from=first["id"]),
                                     stored(dict(TABS, check="C3"), status="rejected")), ["holds"])

    def test_a_tracked_local_settings_file_is_manual(self):
        a = Apply(self, {".claude/settings.local.json": "{}\n"})
        git(a.p.root, "add", "-f", ".claude/settings.local.json")
        self.assertEqual(a.prepare_lint()["P5"][0]["status"], "manual")


class SecretTest(unittest.TestCase):
    LITERAL = settings(mcpServers={"db": {"command": "x", "env": {"DB_PASSWORD": SECRET}}})

    def quoting(self):
        return stored(finding("P4", ".mcp.json", '"DB_PASSWORD": "%s"' % SECRET,
                              title="Password %s is shared" % SECRET), evidence=SECRET)

    def test_a_file_with_a_secret_is_manual_and_the_secret_is_never_written(self):
        a = Apply(self, {".mcp.json": self.LITERAL, "CLAUDE.md": CLAUDE})
        records = a.prepare_lint()
        self.assertEqual(records["M3"][0]["status"], "manual")
        self.assertIn("in mcpServers.db.env.DB_PASSWORD", records["M3"][0]["reason"])
        out = a.prepare(a.report(self.quoting(), stored(TABS), groups=[
            {"title": "Drop %s" % SECRET, "reason": SECRET,
             "findings": [self.quoting()["id"], stored(TABS)["id"]]}]))
        self.assertEqual(out["applicable"], [stored(TABS)["id"]])
        self.assertEqual(out["guarded"], {".mcp.json": "holds a literal secret"})
        self.assertEqual(a.statuses()[self.quoting()["id"]], "manual")
        a.accept(fix([stored(TABS)["id"]]))
        self.assertTrue(a.verify()["judges"])
        self.assertNotIn(SECRET, a.raw_run() + json.dumps(out))

    def test_a_file_that_cannot_be_checked_is_guarded(self):
        for broken in (self.LITERAL[:-3], self.LITERAL.encode("utf-16")):
            with self.subTest(broken=broken[:10]):
                a = Apply(self, {".mcp.json": broken})
                a.prepare_findings(self.quoting(),
                                   lint_finding("S1", ".mcp.json", ""))
                self.assertEqual(set(a.statuses().values()), {"manual"})
                self.assertNotIn(SECRET, a.raw_run())

    def test_a_guarded_file_is_guarded_under_its_real_name(self):
        a = Apply(self, {".claude/shared.json": settings(env={"API_TOKEN": SECRET})})
        os.symlink("shared.json", a.p.path(".claude/settings.json"))
        a.prepare_findings(
            stored(finding("P4", ".claude/shared.json", '"API_TOKEN": "%s"' % SECRET)))
        self.assertEqual(set(a.statuses().values()), {"manual"})
        self.assertEqual(set(a.state["guarded"]), {".claude/settings.json", ".claude/shared.json"})
        out = a.plan(fix(["C1-00000000"], [".claude/shared.json"]))
        self.assertTrue(any("must be changed by the user" in p for p in out["problems"]), out)

    def test_a_file_whose_name_differs_in_case_is_guarded(self):
        a = Apply(self, {".claude/Settings.json": settings(env={"API_TOKEN": SECRET})})
        if not os.path.exists(a.p.path(".claude/settings.json")):
            self.skipTest("the file system tells case apart")
        a.prepare_findings(
            stored(finding("P4", ".claude/Settings.json", '"API_TOKEN": "%s"' % SECRET)))
        self.assertEqual(set(a.statuses().values()), {"manual"})
        self.assertIn(".claude/Settings.json", a.state["guarded"])
        self.assertNotIn(SECRET, a.raw_run())

    def test_text_written_while_a_file_held_a_secret_stays_out_once_it_is_replaced(self):
        a = Apply(self, {".mcp.json": self.LITERAL, "CLAUDE.md": CLAUDE})
        source = a.report(lint_finding("M3", ".mcp.json", "mcpServers.db.env.DB_PASSWORD"),
                          self.quoting())
        a.p.write(".mcp.json", self.LITERAL.replace(SECRET, "${DB}"))
        out = a.prepare(source)
        self.assertEqual(out["guarded"], {})
        self.assertEqual(a.statuses()[self.quoting()["id"]], "manual")
        self.assertNotIn(SECRET, a.raw_run() + json.dumps(out))

    def test_a_secret_repeated_in_a_rule_is_not_quoted(self):
        rel, rule = ".claude/settings.local.json", "Bash(PGPASSWORD=%s psql:*)" % SECRET
        a = Apply(self, {"CLAUDE.md": CLAUDE}, untracked=[
            (rel, settings(env={"PGPASSWORD": SECRET}, permissions={"allow": [rule, rule]}))])
        a.prepare_findings(stored(TABS))
        a.accept(fix([stored(TABS)["id"]]))
        a.p.write(rel, settings(env={"PGPASSWORD": SECRET},
                                permissions={"allow": [rule, rule], "deny": [rule]}))
        out = a.verify()
        self.assertIn("P2", [f["check"] for f in out["new"]])
        self.assertNotIn(SECRET, a.raw_run() + json.dumps(out))

    def test_a_secret_written_after_prepare_is_neither_planned_nor_backed_up(self):
        rel = ".claude/settings.local.json"
        a = Apply(self, {"CLAUDE.md": CLAUDE}, untracked=[(rel, "{}\n")])
        a.prepare_findings(stored(TABS))
        a.p.write(rel, settings(env={"API_TOKEN": SECRET}))
        out = a.plan(fix([stored(TABS)["id"]], [rel]))
        self.assertIn("must be changed by the user", out["problems"][0])
        self.assertNotIn(SECRET, a.raw_run())


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.a = Apply(self, {"CLAUDE.md": CLAUDE, "README.md": "# Read me\n",
                              "src/x.py": "x = 1\n", ".claude/skills/s/SKILL.md":
                              "---\nname: s\ndescription: S.\n---\n"})
        self.tabs, self.spaces = stored(TABS)["id"], stored(BOTH)["id"]
        self.a.prepare_findings(stored(TABS), stored(BOTH))

    def problems(self, *fixes, **kwargs):
        return " | ".join(self.a.plan(*fixes, **kwargs)["problems"])

    def test_every_applicable_finding_is_in_one_place(self):
        self.assertIn("%s: is in no fix" % self.spaces, self.problems(fix([self.tabs])))
        self.assertIn("fix 1 and fix 2", self.problems(
            fix([self.tabs, self.spaces]), fix([self.tabs])))
        self.assertIn("fix 1 and dropped", self.problems(
            fix([self.tabs, self.spaces]), dropped=[self.tabs]))
        self.assertIn("not an applicable finding", self.problems(
            fix([self.tabs, self.spaces, "C1-00000000"])))
        self.assertEqual(self.problems(fix([self.tabs]), dropped=[self.spaces]), "")

    def test_malformed_plans(self):
        ids = [self.tabs, self.spaces]
        for text, bad in [("action", fix(ids, action="improve")), ("title", fix(ids, title="")),
                          ("no finding", fix([])), ("no file", fix(ids, [])),
                          ("list of strings", fix(ids, [1])), ("must be an object", "x")]:
            with self.subTest(text=text):
                self.assertIn(text, self.problems(bad))
        write(os.path.join(self.a.dir, "plan.json"), "{")
        self.a.call("plan", self.a.dir, status=2)

    def test_refused_paths(self):
        os.symlink("CLAUDE.md", self.a.p.path("AGENTS.md"))
        os.symlink("skills", self.a.p.path(".claude/linked"))
        for rel, message in {
                "AGENTS.md": "name the real file (CLAUDE.md)",
                ".claude/linked/s/SKILL.md": ".claude/skills/s/SKILL.md",
                "README.md": "not a harness file", "src/x.py": "not a harness file",
                ".claude/worktrees/x": "new files go under", ".claude/Worktrees/x":
                "new files go under", "scripts/x.sh": "new files go under",
                "../x": "not a plain path", "/etc/hosts": "not a plain path",
                ".claude//x.md": "not a plain path"}.items():
            with self.subTest(rel=rel):
                self.assertIn(message, self.problems(fix([self.tabs, self.spaces], [rel])))
        self.assertIn("cannot be deleted", self.problems(
            fix([self.tabs, self.spaces], delete=["src/x.py"])))
        self.assertFalse(os.path.exists(os.path.join(self.a.dir, "baseline.json")))

    def test_flags(self):
        self.a.p.write("CLAUDE.md", CLAUDE + "@README.md\n")
        self.a.p.write(".claude/settings.local.json", "{}\n")
        files = self.a.accept(fix([self.tabs, self.spaces], [
            "CLAUDE.md", "README.md", ".claude/settings.local.json", ".claude/hooks/x.sh",
            ".claude/skills/s/SKILL.md", ".claude/rules/new.md"]))
        self.assertEqual({rel: f["flags"] for rel, f in files.items()}, {
            "CLAUDE.md": ["uncommitted"], "README.md": ["shared_document"],
            ".claude/settings.local.json": ["untracked", "grants"],
            ".claude/hooks/x.sh": ["grants"], ".claude/skills/s/SKILL.md": ["grants"],
            ".claude/rules/new.md": []})
        self.assertFalse(files[".claude/hooks/x.sh"]["exists"])
        backup = os.path.join(self.a.dir, "backup")
        self.assertEqual(read(os.path.join(backup, "CLAUDE.md")), CLAUDE + "@README.md\n")
        self.assertEqual(read(os.path.join(backup, ".claude/settings.local.json")), "{}\n")
        self.assertFalse(os.path.exists(os.path.join(backup, "README.md")))

    def test_json_broken_through_the_file_a_link_points_to_is_named(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE, "config/claude.json": "{}\n"})
        os.makedirs(a.p.path(".claude"))
        os.symlink("../config/claude.json", a.p.path(".claude/settings.json"))
        a.prepare_findings(stored(TABS))
        a.accept(fix([stored(TABS)["id"]], ["config/claude.json"]))
        a.p.write("config/claude.json", "{")
        self.assertEqual(a.verify()["broken"], ["config/claude.json"])

    def test_a_file_replaced_by_a_link_to_a_planned_one_is_outside_the_plan(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE, "AGENTS.md": "Agents.\n"})
        a.prepare_findings(stored(TABS))
        a.accept(fix([stored(TABS)["id"]], ["AGENTS.md"]))
        os.remove(a.p.path("CLAUDE.md"))
        os.symlink("AGENTS.md", a.p.path("CLAUDE.md"))
        self.assertEqual(a.verify()["outside_plan"], ["CLAUDE.md"])

    def test_a_link_that_no_longer_leads_to_the_planned_file_is_outside_the_plan(self):
        def replace(a):
            os.remove(a.p.path("CLAUDE.md"))
            a.p.write("CLAUDE.md", "Other text.\n")

        edit, delete = {"files": ["AGENTS.md"]}, {"files": [], "delete": ["AGENTS.md"]}
        changes = {"removed": (edit, lambda a: os.remove(a.p.path("CLAUDE.md"))),
                   "replaced": (edit, replace),
                   "dangling": (delete, lambda a: os.remove(a.p.path("AGENTS.md")))}
        for name, (paths, change) in changes.items():
            with self.subTest(name):
                a = Apply(self, {"AGENTS.md": CLAUDE})
                os.symlink("AGENTS.md", a.p.path("CLAUDE.md"))
                f = stored(finding("C1", "AGENTS.md", TABS["locations"][0]["quote"]))
                a.prepare_findings(f)
                a.accept(dict(fix([f["id"]]), **paths))
                self.assertEqual(a.verify()["outside_plan"], [])
                change(a)
                self.assertEqual(a.verify()["outside_plan"], ["CLAUDE.md"])

    def test_an_ignored_file_a_fix_creates_can_be_broken(self):
        self.a.p.write(".gitignore", ".claude/settings.json\n")
        self.a.accept(fix([self.tabs, self.spaces], ["CLAUDE.md", ".claude/settings.json"]))
        self.a.p.write(".claude/settings.json", "{")
        self.assertEqual(self.a.verify()["broken"], [".claude/settings.json"])

    def test_a_link_swapped_for_the_same_text_is_outside_the_plan(self):
        swaps = {"a file": lambda path: write(path, CLAUDE),
                 "another link": lambda path: os.symlink("docs/other.md", path)}
        for name, swap in swaps.items():
            with self.subTest(name):
                a = Apply(self, {"AGENTS.md": CLAUDE, "docs/other.md": CLAUDE})
                os.symlink("AGENTS.md", a.p.path("CLAUDE.md"))
                a.prepare_findings(stored(TABS))
                a.accept(fix([stored(TABS)["id"]], ["AGENTS.md"]))
                a.p.write("AGENTS.md", "Use spaces everywhere.\n")
                self.assertEqual(a.verify()["outside_plan"], [])
                os.remove(a.p.path("CLAUDE.md"))
                swap(a.p.path("CLAUDE.md"))
                self.assertEqual(a.verify()["outside_plan"], ["CLAUDE.md"])

    def test_a_committed_link_whose_target_a_fix_creates_is_not_outside_the_plan(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE, ".claude/rules/a.md": "A.\n"})
        os.symlink("../shared/style.md", a.p.path(".claude/rules/style.md"))
        git(a.p.root, "add", "-f", ".claude")
        git(a.p.root, "commit", "-qm", "link")
        a.prepare_findings(stored(TABS))
        a.accept(fix([stored(TABS)["id"]], [".claude/shared/style.md"]))
        a.p.write(".claude/shared/style.md", "Style.\n")
        self.assertEqual(a.verify()["outside_plan"], [])

    def test_a_link_that_spells_the_planned_file_in_another_case(self):
        a = Apply(self, {"AGENTS.md": CLAUDE})
        if not os.path.exists(a.p.path("agents.md")):
            self.skipTest("the file system tells case apart")
        os.symlink("agents.md", a.p.path("CLAUDE.md"))
        a.prepare_findings(stored(TABS))
        a.accept(fix([stored(TABS)["id"]], ["AGENTS.md"]))
        a.p.write("AGENTS.md", "Use spaces everywhere.\n")
        self.assertEqual(a.verify()["outside_plan"], [])

    def test_a_link_to_a_name_that_is_not_utf8_does_not_stop_the_plan(self):
        os.symlink(b"caf\xe9.txt", os.fsencode(self.a.p.path("note")))
        self.a.accept(fix([self.tabs, self.spaces]))
        self.assertEqual(self.a.verify()["outside_plan"], [])

    def test_a_file_broken_before_the_run_is_not_blamed_on_the_edits(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE, "config/data.json": "{ bad\n"})
        os.makedirs(a.p.path(".claude"))
        os.symlink("../config/data.json", a.p.path(".claude/data.json"))
        a.prepare_findings(stored(TABS))
        a.accept(fix([stored(TABS)["id"]], ["config/data.json"]))
        self.assertEqual(a.verify()["broken"], [])

    def test_a_trailing_comma_an_edit_leaves_is_broken(self):
        self.a.p.write(".gitignore", ".claude/settings.json\n")
        self.a.accept(fix([self.tabs, self.spaces], [".claude/settings.json"]))
        self.a.p.write(".claude/settings.json", '{"permissions": {"allow": [],}}\n')
        self.assertEqual(self.a.verify()["broken"], [".claude/settings.json"])

    def test_a_linked_skill_named_like_an_excluded_directory_grants(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE, ".claude/skills/a/SKILL.md": "---\nname: a\n---\n",
                         ".claude/common/w/SKILL.md": "---\nname: w\ndescription: W.\n---\n"})
        os.symlink("../common/w", a.p.path(".claude/skills/worktrees"))
        a.prepare_findings(stored(TABS))
        files = a.accept(fix([stored(TABS)["id"]], [".claude/common/w/SKILL.md"]))
        self.assertEqual(files[".claude/common/w/SKILL.md"]["flags"], ["grants"])

    def test_a_broken_file_is_named_though_only_its_link_shows_the_format(self):
        cases = {".claude/settings.json": ("config/settings.jsonc", "{}\n", b"{"),
                 ".claude/rules/r.md": ("docs/RULES", "Rules.\n", b"\xff\n")}
        for link, (rel, text, broken) in cases.items():
            with self.subTest(link):
                a = Apply(self, {"CLAUDE.md": CLAUDE, rel: text})
                os.makedirs(os.path.dirname(a.p.path(link)))
                os.symlink(a.p.path(rel), a.p.path(link))
                a.prepare_findings(stored(TABS))
                a.accept(fix([stored(TABS)["id"]], [rel]))
                self.assertEqual(a.verify()["broken"], [])
                with open(a.p.path(rel), "wb") as f:
                    f.write(broken)
                self.assertEqual(a.verify()["broken"], [rel])

    def test_a_file_a_dangling_link_leads_to_grants(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE, ".claude/skills/a/SKILL.md": "---\nname: a\n---\n",
                         ".claude/commands/a.md": "A.\n"})
        os.symlink("../common/w", a.p.path(".claude/skills/w"))
        os.symlink("../common/c.md", a.p.path(".claude/commands/c.md"))
        a.prepare_findings(stored(TABS))
        files = a.accept(fix([stored(TABS)["id"]],
                             [".claude/common/w/SKILL.md", ".claude/common/c.md"]))
        self.assertEqual([f["flags"] for f in files.values()], [["grants"]] * 2)

    def test_what_can_run_grants(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE + "@scripts/guard.sh\n", "scripts/guard.sh": "true\n",
                         ".claude/agents/a.md": "---\nname: a\ndescription: A.\n---\n",
                         ".mcp.json": "{}\n", "pkg/.claude/rules/r.md": "A rule.\n",
                         ".claude/common/y/SKILL.md": "---\nname: y\ndescription: Y.\n---\n"})
        os.symlink("../../.claude/common", a.p.path("pkg/.claude/skills"))
        git(a.p.root, "add", "-f", "pkg")
        a.prepare_findings(stored(TABS))
        files = a.accept(fix([stored(TABS)["id"]], [
            ".claude/agents/a.md", ".claude/commands/c.md", ".mcp.json",
            ".claude/common/y/SKILL.md", "scripts/guard.sh"]))
        self.assertEqual([f["flags"] for f in files.values()],
                         [["grants"]] * 4 + [["shared_document", "grants"]])

    def test_only_an_imported_json_file_that_holds_commands_grants(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE + "@package.json\n@web/package.json\n@data.json\n",
                         "package.json": "{}\n", "web/package.json": "{}\n",
                         "data.json": "{}\n"})
        a.prepare_findings(stored(TABS))
        files = a.accept(fix([stored(TABS)["id"]],
                             ["package.json", "web/package.json", "data.json"]))
        self.assertEqual([f["flags"] for f in files.values()],
                         [["shared_document", "grants"]] * 2 + [["shared_document"]])

    def test_the_file_a_harness_file_links_to_can_be_edited(self):
        a = Apply(self, {"docs/agents.md": CLAUDE, "docs/other.md": "Other.\n"})
        os.symlink("docs/agents.md", a.p.path("CLAUDE.md"))
        git(a.p.root, "add", "CLAUDE.md")
        git(a.p.root, "commit", "-qm", "link")
        ids = [stored(TABS)["id"]]
        a.prepare_findings(stored(TABS))
        self.assertIn("name the real file (docs/agents.md)", a.plan(fix(ids))["problems"][0])
        self.assertIn("not a harness file", a.plan(fix(ids, ["docs/other.md"]))["problems"][0])
        self.assertIn("cannot be deleted",
                      a.plan(fix(ids, [], delete=["docs/agents.md"]))["problems"][0])
        files = a.accept(fix(ids, ["docs/agents.md"]))
        self.assertEqual(files["docs/agents.md"]["flags"], ["shared_document"])
        a.p.write("docs/agents.md", "Use spaces everywhere.\n")
        self.assertEqual(a.verify()["outside_plan"], [])

    def test_a_name_that_differs_only_in_case_still_grants(self):
        files = self.a.accept(fix([self.tabs, self.spaces], [
            ".claude/Settings.json", ".claude/skills/x/skill.md"]))
        self.assertEqual([f["flags"] for f in files.values()], [["grants"], ["grants"]])

    def test_a_file_the_harness_links_to_grants_what_the_link_does(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE, ".claude/shared.json": "{}\n",
                         ".claude/common/x/SKILL.md": "---\nname: x\ndescription: X.\n---\n"})
        os.symlink("shared.json", a.p.path(".claude/settings.json"))
        os.symlink("common", a.p.path(".claude/skills"))
        git(a.p.root, "add", "-f", ".claude")
        git(a.p.root, "commit", "-qm", "links")
        a.prepare_findings(stored(TABS))
        files = a.accept(fix([stored(TABS)["id"]], [
            ".claude/shared.json", ".claude/common/x/SKILL.md", ".claude/common/new/SKILL.md"]))
        self.assertEqual([f["flags"] for f in files.values()], [["grants"]] * 3)

    def test_changes_git_status_hides_are_backed_up(self):
        git(self.a.p.root, "update-index", "--skip-worktree", "CLAUDE.md")
        self.a.p.write("CLAUDE.md", CLAUDE + "mine\n")
        self.a.accept(fix([self.tabs, self.spaces]))
        self.assertEqual(read(os.path.join(self.a.dir, "backup", "CLAUDE.md")), CLAUDE + "mine\n")

    def test_a_rerun_keeps_the_first_backup_and_accepts_what_was_done(self):
        self.a.p.write("CLAUDE.md", CLAUDE + "mine\n")
        self.a.p.write(".gitignore", ".claude/hooks/\n")
        planned = fix([self.tabs, self.spaces], ["CLAUDE.md", ".claude/hooks/x.sh"],
                      delete=[".claude/skills/s/SKILL.md"])
        self.a.accept(planned)
        self.a.p.write("CLAUDE.md", "edited\n")
        self.a.p.write(".claude/hooks/x.sh", "true\n")
        os.remove(self.a.p.path(".claude/skills/s/SKILL.md"))
        files = self.a.accept(planned)
        self.assertFalse(files[".claude/skills/s/SKILL.md"]["exists"])
        self.assertEqual(read(os.path.join(self.a.dir, "backup", "CLAUDE.md")), CLAUDE + "mine\n")

    def test_newer_text_is_kept_beside_the_first_backup(self):
        planned = fix([self.tabs, self.spaces])
        for text in ("one\n", "two\n", "two\n", "one\n"):
            self.a.p.write("CLAUDE.md", text)
            out = self.a.plan(planned)
        self.assertEqual([(os.path.basename(d), read(os.path.join(d, "CLAUDE.md")))
                          for d in out["backups"]], [("backup", "one\n"), ("backup-2", "two\n")])

    def test_text_that_was_committed_at_the_first_plan_is_not_in_the_first_backup(self):
        self.assertEqual(self.a.plan(fix([self.tabs, self.spaces]))["backups"], [])
        self.a.p.write("CLAUDE.md", "edited\n")
        out = self.a.plan(fix([self.tabs, self.spaces]))
        self.assertEqual([os.path.basename(d) for d in out["backups"]], ["backup-2"])

    def test_a_changed_file_whose_name_is_not_utf8_does_not_stop_plan(self):
        blob = git(self.a.p.root, "hash-object", "-w", "CLAUDE.md")
        git(self.a.p.root, "update-index", "--add", "--cacheinfo",
            "100644,%s,%s" % (blob, os.fsdecode(b"caf\xe9.txt")))
        self.a.accept(fix([self.tabs, self.spaces]))

    def test_a_deleted_file_is_flagged_and_backed_up(self):
        self.a.p.write(".claude/rules/mine.md", "Mine.\n")
        rel = ".claude/rules/mine.md"
        files = self.a.accept(fix([self.tabs, self.spaces], [], delete=[rel]))
        self.assertEqual(files[rel]["flags"], ["untracked"])
        self.assertEqual(read(os.path.join(self.a.dir, "backup", rel)), "Mine.\n")

    def test_outside_git_everything_is_backed_up(self):
        a = Apply(self, in_git=False)
        a.prepare_findings(stored(TABS))
        self.assertEqual(a.accept(fix([self.tabs]))["CLAUDE.md"]["flags"], ["no_git"])
        self.assertEqual(read(os.path.join(a.dir, "backup", "CLAUDE.md")), CLAUDE)


class VerifyLintTest(unittest.TestCase):
    def test_a_fixed_finding_is_gone_and_an_untouched_one_remains(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE + "\nSee [another](docs/other.md).\n"})
        ids = [r["id"] for r in a.prepare_lint()["S4"]]
        a.accept(fix(ids[:1]), fix(ids[1:]))
        self.assertEqual(set(verdicts(a.verify(1, 2)).values()), {"remains"})
        a.p.write("CLAUDE.md", "See [another](docs/other.md) and [a third](docs/third.md).\n")
        out = a.verify(1, 2)
        self.assertEqual(verdicts(out), {ids[0]: "gone", ids[1]: "remains"})
        self.assertEqual([(f["check"], f["locations"][0]["quote"]) for f in out["new"]],
                         [("S4", "[a third](docs/third.md)")])
        self.assertEqual((out["outside_plan"], out["judges"]), ([], []))

    def test_list_positions_are_counted(self):
        def allow(*rules):
            return settings(permissions={"allow": list(rules)})

        one, two = "Read(/Users/ann/a/x)", "Read(/Users/ann/b/x)"
        a = Apply(self, {".claude/settings.json": allow(one, two)})
        first, second = [r["id"] for r in a.prepare_lint()["P6"]]
        a.accept(fix([first], [".claude/settings.json"]), fix([second], [".claude/settings.json"]))
        a.p.write(".claude/settings.json", allow(two))
        out = a.verify(1)
        self.assertEqual((verdicts(out), out["new"]), ({first: "gone"}, []))
        self.assertEqual(set(verdicts(a.verify(1, 2)).values()), {"remains"})
        a.p.write(".claude/settings.json", allow(one, two, "Read(/Users/ann/c/x)"))
        out = a.verify(1)
        self.assertEqual((verdicts(out), len(out["new"])), ({first: "remains"}, 1))

    def test_removing_an_unused_server_is_gone_though_m1_cannot_run_again(self):
        servers = {"a": {"command": "x"}, "b": {"command": "x"}}
        a = Apply(self, {".mcp.json": settings(mcpServers=servers)})
        Transcripts(a.p).sessions(10)
        found = {r["finding"]["locations"][0]["quote"][-1]: r["id"]
                 for r in a.prepare_lint()["M1"]}
        a.accept(fix([found["a"]], [".mcp.json"]), dropped=[found["b"]])
        self.assertEqual(verdicts(a.verify()), {found["a"]: "remains"})
        a.p.write(".mcp.json", settings(mcpServers={"b": servers["b"]}))
        self.assertEqual(verdicts(a.verify()), {found["a"]: "gone"})
        a.p.write(".mcp.json", settings(mcpServers=servers))
        a.p.write(".claude/settings.json", settings(disabledMcpjsonServers=["a"]))
        self.assertEqual(verdicts(a.verify()), {found["a"]: "gone"})
        a.p.write(".mcp.json", "{")
        self.assertEqual(verdicts(a.verify()), {found["a"]: "unchecked"})

    def test_a_problem_a_skipped_check_hid_is_uncovered(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE, ".claude/settings.json": "{"})
        found = a.prepare_lint()["S4"][0]["id"]
        a.accept(fix([found]))
        a.p.write(".claude/settings.json", settings(permissions={"allow": [
            "Bash(sh -c:*)", "Bash(sh:*)", "Read(/Users/ann/x/y)"]}))
        out = a.verify()
        self.assertEqual(out["new"], [])
        self.assertEqual({f["check"] for f in out["uncovered"]}, {"P1", "P2", "P6"})
        self.assertEqual(out["outside_plan"], [".claude/settings.json"])

    def test_a_file_that_only_had_trailing_commas_can_still_be_broken(self):
        rel = ".claude/settings.json"
        a = Apply(self, {rel: '{"permissions": {"allow": ["Bash(sh:*)"],}}\n'})
        found = a.prepare_lint()
        a.accept(fix([found["P1"][0]["id"]], [rel]), dropped=[found["S1"][0]["id"]])
        self.assertEqual(a.verify()["broken"], [])
        a.p.write(rel, "{")
        self.assertEqual(a.verify()["broken"], [rel])

    def test_a_check_that_no_longer_runs_is_unchecked(self):
        rel = ".claude/settings.json"
        a = Apply(self, {rel: settings(permissions={"allow": ["Bash(sh:*)"]})})
        found = a.prepare_lint()["P1"][0]["id"]
        a.accept(fix([found], [rel]))
        self.assertEqual(a.verify()["broken"], [])
        a.p.write(rel, "{")
        out = a.verify()
        self.assertEqual((verdicts(out), out["broken"]), ({found: "unchecked"}, [rel]))


class VerifyInspectTest(unittest.TestCase):
    def setUp(self):
        self.a = Apply(self, {"CLAUDE.md": CLAUDE, ".mcp.json": SecretTest.LITERAL})
        self.tabs, self.both = stored(TABS), stored(BOTH)
        self.a.prepare_findings(self.tabs, self.both)
        self.a.accept(fix([self.tabs["id"]], title="Say spaces only"), fix([self.both["id"]]))
        self.a.p.write("CLAUDE.md", "Use spaces everywhere.\n")

    def reply(self, judge, value):
        write(judge["result"], json.dumps(value))

    def test_the_prompt_tells_neither_the_plan_nor_a_guarded_file(self):
        out = self.a.verify(1)
        self.assertEqual(verdicts(out), {self.tabs["id"]: "pending"})
        judge, = out["judges"]
        self.assertEqual(judge["agent"], "harness-keeper:inspector")
        prompt = read(judge["prompt"])
        self.assertIn("Use tabs everywhere.", prompt)
        self.assertIn("Internal contradiction", prompt)
        self.assertNotIn(self.both["id"], prompt)
        for trace in ("Say spaces only", "Fix it.", "- `.mcp.json`", SECRET):
            self.assertNotIn(trace, prompt)

    def test_verdicts(self):
        def verdict(f, value, reason="Read it."):
            return {"finding": f["id"], "verdict": value, "reason": reason}

        judge, = self.a.verify(1, 2)["judges"]
        for given, expected in [
                ([verdict(self.tabs, "gone"), verdict(self.both, "remains")], ["gone", "remains"]),
                ([verdict(self.tabs, "gone")], ["gone", "unchecked"]),
                ([verdict(self.tabs, "fixed"), verdict(self.both, "gone", "")],
                 ["unchecked", "unchecked"]),
                ([verdict(self.tabs, "gone"), verdict(self.tabs, "remains")],
                 ["unchecked", "unchecked"])]:
            with self.subTest(given=given):
                self.reply(judge, {"verdicts": given})
                out = self.a.verify(1, 2)
                self.assertEqual([f["status"] for f in out["findings"]], expected)
                self.assertEqual(out["judges"], [])
        self.reply(judge, {})
        self.assertEqual(set(verdicts(self.a.verify(1, 2)).values()), {"unchecked"})

    def test_another_edit_or_other_numbers_ask_again(self):
        first, = self.a.verify(1)["judges"]
        self.reply(first, {})
        self.assertEqual(self.a.verify(1)["judges"], [])
        self.assertTrue(self.a.verify(1, 2)["judges"])
        self.a.p.write("CLAUDE.md", "Use spaces.\n")
        self.assertNotEqual(self.a.verify(1)["judges"][0]["result"], first["result"])

    def test_only_a_check_that_judges_by_history_gets_it(self):
        stacked = stored(dict(TABS, check="C20"))
        for f, expected in ((self.tabs, False), (stacked, True)):
            with self.subTest(check=f["check"]):
                self.a.p.write("CLAUDE.md", CLAUDE)
                self.a.prepare_findings(f)
                self.a.accept(fix([f["id"]]))
                prompt = read(self.a.verify()["judges"][0]["prompt"])
                self.assertEqual("## Git history" in prompt, expected)
                head = git(self.a.p.root, "rev-parse", "HEAD")
                self.assertEqual("- %s" % head[:12] in prompt, expected)

    def test_a_file_that_became_guarded_is_not_sent_to_the_inspector(self):
        rel, quote = ".claude/settings.json", '"Bash(git push:*)"'
        a = Apply(self, {rel: settings(permissions={"allow": ["Bash(git push:*)"]})})
        f = stored(finding("P3", rel, quote))
        a.prepare_findings(f)
        a.accept(fix([f["id"]], [rel]))
        a.p.write(rel, settings(env={"API_TOKEN": SECRET}))
        out = a.verify()
        self.assertEqual((verdicts(out), out["judges"]), ({f["id"]: "unchecked"}, []))
        self.assertEqual([n["check"] for n in out["new"]], ["M3"])
        self.assertNotIn(SECRET, json.dumps(out) + a.raw_run())


class OutsidePlanTest(unittest.TestCase):
    def test_changes_no_approved_fix_names_are_listed(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE, "src/x.py": "x = 1\n", "src/y.py": "y = 1\n",
                         ".claude/rules/r.md": "A rule.\n"}, untracked=[("notes.txt", "a\n")])
        a.p.write("src/y.py", "y = 2\n")
        tabs, both = stored(TABS), stored(BOTH)
        a.prepare_findings(tabs, both)
        a.accept(fix([tabs["id"]]), fix([both["id"]], [".claude/rules/r.md"]))
        self.assertEqual(a.verify(1)["outside_plan"], [])
        for rel in ("CLAUDE.md", "src/x.py", ".claude/rules/r.md", "notes.txt", "new.txt"):
            a.p.write(rel, "changed\n")
        self.assertEqual(a.verify(1)["outside_plan"],
                         [".claude/rules/r.md", "new.txt", "notes.txt", "src/x.py"])

    def test_a_new_ignored_settings_file_is_listed(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE,
                         ".gitignore": ".mcp.json\n.claude/settings.local.json\n"})
        tabs = stored(TABS)
        a.prepare_findings(tabs)
        a.accept(fix([tabs["id"]]))
        a.p.write(".claude/settings.local.json", settings(permissions={"allow": ["Bash"]}))
        a.p.write(".mcp.json", settings(mcpServers={}))
        self.assertEqual(a.verify()["outside_plan"], [".claude/settings.local.json", ".mcp.json"])

    def test_a_document_a_fix_starts_to_import_is_not_listed(self):
        for in_git in (True, False):
            with self.subTest(in_git=in_git):
                a = Apply(self, {"CLAUDE.md": CLAUDE, "docs/new.md": "New.\n"}, in_git=in_git)
                tabs = stored(TABS)
                a.prepare_findings(tabs)
                a.accept(fix([tabs["id"]]))
                a.p.write("CLAUDE.md", "@docs/new.md\n")
                self.assertEqual(a.verify()["outside_plan"], [])
                a.p.write(".claude/rules/new.md", "x\n")
                self.assertEqual(a.verify()["outside_plan"], [".claude/rules/new.md"])

    def test_reverting_a_change_that_was_there_at_plan_is_listed(self):
        a = Apply(self, {"CLAUDE.md": CLAUDE, "src/y.py": "y = 1\n"})
        a.p.write("src/y.py", "y = 2\n")
        tabs = stored(TABS)
        a.prepare_findings(tabs)
        a.accept(fix([tabs["id"]]))
        a.p.write("src/y.py", "y = 1\n")
        self.assertEqual(a.verify()["outside_plan"], ["src/y.py"])


class HarnessTest(unittest.TestCase):
    def test_no_command_changes_a_project_file(self):
        a = Apply(self, untracked=[("notes.txt", "a\n")])
        a.p.write("CLAUDE.md", CLAUDE + "mine\n")
        before = snapshot(a.p.root)
        tabs = stored(TABS)
        a.prepare_findings(tabs)
        a.accept(fix([tabs["id"]], ["CLAUDE.md", ".claude/rules/new.md"]))
        a.verify()
        self.assertEqual(snapshot(a.p.root), before)


class CliTest(unittest.TestCase):
    def test_bad_arguments_and_order(self):
        a = Apply(self)
        for args in ([], ["prepare", a.work.name], ["verify", a.work.name], ["apply", "x"],
                     ["verify", a.work.name, "one"], ["prepare", "relative", "latest"],
                     ["plan", a.work.name]):
            with self.subTest(args=args):
                a.call(*args, status=2)
        tabs = stored(TABS)
        a.prepare_findings(tabs)
        a.call("verify", a.dir, "1", status=2)
        self.assertIn("run apply.py plan first", a.stderr)
        a.accept(fix([tabs["id"]]))
        a.call("verify", a.dir, "2", status=2)


ALPHA, BETA = path_of("alpha"), path_of("beta")


def probed(rel, quote=OPEN, situation="The user has a note.", **changes):
    return stored(finding("C16", rel, quote), source="probe",
                  probe={"scenario": situation, "answers": ["A.", "B.", "C."]}, **changes)


class VerifyProbeTest(unittest.TestCase):
    def setUp(self):
        self.a = Apply(self, dict(skills("alpha", "beta"), **{"CLAUDE.md": CLAUDE}))
        self.alpha, self.beta, self.tabs = probed(ALPHA), probed(BETA), stored(TABS)

    def approve(self, *findings):
        self.a.prepare_findings(*findings)
        self.a.accept(*[fix([f["id"]], [f["locations"][0]["file"]]) for f in findings])
        self.numbers = range(1, len(findings) + 1)

    def edit(self, rel, text="Put the note in notes.md."):
        self.a.p.write(rel, read(self.a.p.path(rel)).replace(OPEN, text))

    def verify(self):
        return self.a.verify(*self.numbers)

    def names(self, out):
        return [os.path.basename(j["prompt"]) for j in out["judges"]]

    def read_again(self, out, count=1, value=None):
        self.assertEqual([j["agent"] for j in out["judges"]], ["harness-keeper:prober"] * 3)
        for judge in out["judges"]:
            write(judge["result"], json.dumps(value if value is not None else {
                "answers": [answer("scenario-%d" % n) for n in range(1, count + 1)]}))
        return self.verify()

    def compare(self, out, **by_id):
        judge, = out["judges"]
        write(judge["result"], json.dumps({"verdicts": [
            {"finding": fid, "verdict": verdict, "reason": "Read."}
            for fid, verdict in by_id.items()]}))
        return self.verify()

    def test_a_finding_from_a_report_is_applicable_and_one_off_a_skill_is_not(self):
        f = dict(self.alpha)
        for given, status in [(f, "holds"),
                              (probed("CLAUDE.md", "Use tabs everywhere."), "invalid"),
                              (dict(f, probe=dict(f["probe"], answers=[])), "invalid"),
                              (probed(ALPHA, "Not in the file."), "stale"),
                              (stored(finding("C1", ALPHA, OPEN), source="probe",
                                      probe=f["probe"]), "invalid"),
                              (probed(ALPHA, "Put"), "invalid"),
                              (stored(dict(self.alpha, locations=self.alpha["locations"]
                                           + self.beta["locations"]), source="probe",
                                      probe=f["probe"]), "invalid")]:
            with self.subTest(status=status):
                self.a.prepare_findings(given)
                self.assertEqual(list(self.a.statuses().values()), [status])

    def issue(self, *findings):
        git(self.a.p.root, "remote", "add", "origin", "https://github.com/acme/api.git")
        write(os.path.join(self.a.work.name, "issue.json"), json.dumps({
            "number": 7, "author_association": "OWNER", "title": "Fix the rules", "state": "open",
            "html_url": "https://github.com/acme/api/issues/7",
            "body": audit.issue_body("Why", list(findings), ENVELOPE)}))
        return self.a.prepare("7")

    def test_a_finding_from_an_issue_is_applicable(self):
        self.assertEqual(self.issue(self.alpha)["applicable"], [self.alpha["id"]])

    def test_an_invalid_one_does_not_hide_the_issue_title(self):
        for check in ("C16", "C17"):
            with self.subTest(check=check):
                self.a = Apply(self, dict(skills("alpha"), **{"CLAUDE.md": CLAUDE}))
                bad = dict(self.alpha, check=check, id="%s-00000000" % check)
                out = self.issue(self.alpha, bad)
                self.assertEqual((out["counts"]["invalid"], out["source"]["title"]),
                                 (1, "Fix the rules"))

    def test_more_than_five_skills_are_read_in_two_batches(self):
        names = ["s%d" % n for n in range(6)]
        self.a = Apply(self, skills(*names))
        self.approve(*[probed(path_of(n)) for n in names])
        judges = self.verify()["judges"]
        self.assertEqual(len(judges), 6)
        asked = [read(j["prompt"]).split("## Scenarios")[1] for j in judges]
        self.assertEqual([text.count('"scenario": ') for text in asked], [5] * 3 + [1] * 3)

    def test_three_readers_then_one_comparer(self):
        self.approve(self.alpha)
        self.edit(ALPHA)
        out = self.verify()
        self.assertEqual(verdicts(out), {self.alpha["id"]: "pending"})
        prompt = read(out["judges"][0]["prompt"])
        self.assertIn("The user has a note.", prompt)
        for hidden in (OPEN, self.alpha["id"], self.a.p.root, "reread"):
            self.assertNotIn(hidden, prompt)
        self.assertEqual(self.names(self.verify()), self.names(out))
        out = self.read_again(out)
        self.assertIn(OPEN, read(out["judges"][0]["prompt"]))
        out = self.compare(out, **{self.alpha["id"]: "gone"})
        self.assertEqual((verdicts(out), out["judges"]), ({self.alpha["id"]: "gone"}, []))

    def test_an_edit_elsewhere_asks_no_reader_again(self):
        self.approve(self.alpha, self.beta)
        out = self.read_again(self.verify(), count=2)
        ids = (self.alpha["id"], self.beta["id"])
        out = self.compare(out, **dict.fromkeys(ids, "remains"))
        self.assertEqual(set(verdicts(out).values()), {"remains"})
        self.a.p.write("package.json", "{}\n")
        self.assertEqual(self.verify()["judges"], [])
        self.a.p.write("CLAUDE.md", CLAUDE + "Notes go in notes.md.\n")
        out = self.verify()
        self.assertEqual(len(out["judges"]), 1)
        self.assertIn("## Findings", read(out["judges"][0]["prompt"]))
        self.edit(ALPHA)
        out = self.verify()
        self.assertEqual(len(out["judges"]), 3)
        out = self.read_again(out)
        self.assertIn("## Findings", read(out["judges"][0]["prompt"]))
        out = self.compare(out, **dict.fromkeys(ids, "gone"))
        self.assertEqual(set(verdicts(out).values()), {"gone"})

    def test_a_local_file_settles_nothing(self):
        self.a.p.write("CLAUDE.local.md", "Notes go in notes.md.\n")
        self.a.p.write(".gitignore", ".claude/harness-keeper/\nmine.md\n")
        self.a.p.write("CLAUDE.md", CLAUDE + "@mine.md\n")
        self.a.p.write("mine.md", "Notes go in notes.md.\n")
        self.approve(self.alpha)
        out = self.read_again(self.verify())
        prompt = read(out["judges"][0]["prompt"])
        self.assertIn(self.a.p.path("CLAUDE.md"), prompt)
        self.assertNotIn("CLAUDE.local.md", prompt)
        self.assertNotIn("mine.md", prompt)

    def test_gone_names_the_assumptions_the_comparer_did_not_see(self):
        bad = {"answers": [answer(assumed=[{"line": "Not there.", "chose": "a", "other": "b"}])]}
        for value, verdict, reason in ((bad, "gone", "Read. (3 assumptions left out)"),
                                       (bad, "remains", "Read."), (None, "gone", "Read.")):
            with self.subTest(verdict=verdict, reason=reason):
                self.approve(self.alpha)
                out = self.read_again(self.verify(), value=value)
                self.assertNotIn("left_out", read(out["judges"][0]["prompt"]))
                out = self.compare(out, **{self.alpha["id"]: verdict})
                self.assertEqual([(f["status"], f["reason"]) for f in out["findings"]],
                                 [(verdict, reason)])

    def test_beside_an_inspect_finding(self):
        self.approve(self.tabs, self.alpha)
        out = self.verify()
        self.assertEqual([j["agent"].split(":")[1] for j in out["judges"]],
                         ["inspector"] + ["prober"] * 3)

    def test_other_numbers_later_keep_what_was_judged(self):
        self.approve(self.alpha, self.beta)
        out = self.read_again(self.verify(), count=2)
        write(out["judges"][0]["result"], json.dumps({"verdicts": [
            {"finding": self.alpha["id"], "verdict": "gone", "reason": "Read."}]}))
        self.assertEqual(verdicts(self.a.verify(2)), {self.beta["id"]: "unchecked"})
        self.assertEqual(verdicts(self.a.verify(1)), {self.alpha["id"]: "gone"})

    def test_answers_that_cannot_be_used_leave_it_unchecked_at_once(self):
        self.approve(self.alpha)
        out = self.read_again(self.verify(), value={})
        self.assertEqual((verdicts(out), out["judges"]), ({self.alpha["id"]: "unchecked"}, []))

    def test_a_verdict_that_is_no_valid_unicode_leaves_it_unchecked(self):
        self.approve(self.alpha)
        out = self.read_again(self.verify())
        write(out["judges"][0]["result"], json.dumps({"verdicts": [
            {"finding": self.alpha["id"], "verdict": "gone", "reason": "\ud83d"}]}))
        self.assertEqual(verdicts(self.verify()), {self.alpha["id"]: "unchecked"})

    def test_a_deleted_skill_is_unchecked(self):
        self.approve(self.alpha)
        os.unlink(self.a.p.path(ALPHA))
        out = self.verify()
        self.assertEqual((verdicts(out), out["judges"]), ({self.alpha["id"]: "unchecked"}, []))


if __name__ == "__main__":
    unittest.main()
