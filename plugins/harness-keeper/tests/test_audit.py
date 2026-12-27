import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

from helpers import Project, fake_bin, git, read, run, script, snapshot, write

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(script("scripts", "audit.py")))

import audit  # noqa: E402
import report  # noqa: E402
from test_inspect import Run, finding  # noqa: E402
from test_probe import OPEN, Probe, judged, path_of, point, skills, written  # noqa: E402

AUDIT = script("scripts", "audit.py")
CLAUDE = ("# Project\n\nAlways run the linter before you commit anything.\nNever commit.\n"
          "Use tabs.\nUse spaces.\n")
FAKE_GH = """#!%s
import os, sys
d = os.environ["FAKE_GH"]
with open(os.path.join(d, "calls.log"), "a") as f:
    f.write("%%s GH_HOST=%%s\\n" %% (" ".join(sys.argv[1:]), os.environ.get("GH_HOST")))
fail = os.path.join(d, "fail")
if os.path.exists(fail):
    sys.stderr.write(open(fail).read())
    sys.exit(1)
if "--paginate" in sys.argv:
    sys.stdout.write(open(os.path.join(d, "issues.txt")).read())
else:
    print("private")
"""


def issue(number, body, author="OWNER", pull=False):
    item = {"number": number, "author_association": author, "body": body}
    if pull:
        item["pull_request"] = {}
    return item


class Audit:
    def __init__(self, test, files=None, origin="https://github.com/acme/api.git", gh=True,
                 untracked=(), **kwargs):
        self.test = test
        self.p = Project(files if files is not None else {"CLAUDE.md": CLAUDE}, **kwargs)
        test.addCleanup(self.p.close)
        for rel, text in untracked:
            self.p.write(rel, text)
        self.r = Run(test, project=self.p)
        if origin:
            git(self.p.root, "remote", "add", "origin", origin)
        self.gh = tempfile.TemporaryDirectory()
        test.addCleanup(self.gh.cleanup)
        self.bin = fake_bin(os.path.join(self.gh.name, "bin"),
                            FAKE_GH % sys.executable if gh else None)
        self.issues([])

    def issues(self, *pages):
        write(os.path.join(self.gh.name, "issues.txt"),
              "".join(json.dumps(p) + "\n" for p in pages or [[]]))

    def fail_gh(self, message):
        write(os.path.join(self.gh.name, "fail"), message)

    def calls(self):
        path = os.path.join(self.gh.name, "calls.log")
        return read(path).splitlines() if os.path.exists(path) else []

    def env(self):
        return self.p.env(FAKE_GH=self.gh.name, PATH=self.bin)

    def call(self, command, status=0, more=()):
        result = run(AUDIT, command, self.r.dir, *more, cwd=self.p.root, env=self.env())
        self.test.assertIn(result.returncode, status if isinstance(status, tuple) else (status,),
                           result.stderr)
        self.stderr = result.stderr
        return json.loads(result.stdout) if result.stdout.strip() else None

    def reply(self, *findings):
        self.r.reply("file", findings)

    def groups(self, value):
        write(os.path.join(self.r.dir, audit.GROUPS),
              value if isinstance(value, str) else json.dumps(value))

    def merged(self):
        with open(os.path.join(self.r.dir, audit.AUDIT), encoding="utf-8") as f:
            return json.load(f)

    def finish(self, status=(0, 1)):
        out = self.call("finish", status)
        with open(out["json"], encoding="utf-8") as f:
            return out, json.load(f)


def c1(quote, title="A problem"):
    return finding("C1", "CLAUDE.md", quote, title=title)


TABS = c1("Use tabs.", "Tabs or spaces")
LINTER = c1("Always run the linter before you commit anything.\nNever commit.", "Commit rules")


class ModeTest(unittest.TestCase):
    def test_no_origin_and_another_host_write_files(self):
        for origin in (None, "https://gitlab.com/acme/api.git",
                       "https://github.example.com/acme/api.git"):
            with self.subTest(origin=origin):
                a = Audit(self, origin=origin)
                a.reply(TABS)
                out = a.call("merge")
                self.assertEqual((out["mode"], out["target"]), ("files", None))
                self.assertEqual(a.calls(), [])
                done, data = a.finish()
                self.assertEqual(data["scope"]["filing"]["mode"], "files")
                self.assertEqual(len(done["drafts"]), 1)
                self.assertIsNone(done["drafts"][0]["payload"])
                self.assertEqual(os.listdir(os.path.dirname(done["drafts"][0]["md"])), ["1.md"])

    def test_outside_git_writes_files(self):
        a = Audit(self, origin=None, in_git=False)
        a.reply(TABS)
        self.assertEqual(a.call("merge")["reason"], "not in a git repository")

    def test_github_names_the_target_and_asks_gh_only_to_read(self):
        a = Audit(self, origin="git@github.com:acme/api.git")
        a.reply(TABS)
        out = a.call("merge")
        self.assertEqual(out["mode"], "github")
        self.assertEqual(out["target"], {"repo": "acme/api", "visibility": "private"})
        self.assertTrue(all(c.startswith("api ") and "GH_HOST=github.com" in c
                            and "POST" not in c for c in a.calls()), a.calls())
        done, _ = a.finish()
        payload = json.loads(read(done["drafts"][0]["payload"]))
        md = read(done["drafts"][0]["md"])
        self.assertEqual(md, "# %s\n\n%s" % (payload["title"], payload["body"]))

    def test_gh_failing_or_missing_disables_filing(self):
        failing = Audit(self)
        failing.fail_gh("HTTP 401: Bad credentials\nmore\n")
        failing.reply(TABS)
        out = failing.call("merge")
        self.assertEqual(out["mode"], "disabled")
        self.assertIn("HTTP 401: Bad credentials", out["reason"])
        self.assertNotIn("more", out["reason"])
        done, data = failing.finish()
        self.assertEqual(done["drafts"], [])
        self.assertEqual(len(data["groups"]), 1)
        self.assertFalse(os.path.exists(os.path.splitext(done["json"])[0] + ".issues"))
        missing = Audit(self, gh=False)
        missing.reply(TABS)
        self.assertEqual(missing.call("merge")["reason"], "gh is not installed")


class FinishTest(unittest.TestCase):
    def setUp(self):
        self.a = Audit(self, origin=None)
        self.a.reply(TABS)
        self.a.call("merge")
        self.reports = self.a.p.path(".claude/harness-keeper/reports")

    def test_without_a_probe_run_its_checks_are_skipped(self):
        _, data = self.a.finish()
        self.assertEqual([(c["check"], c["status"]) for c in data["coverage"]
                          if c.get("reason") == audit.NOT_PROBED],
                         [("C16", "skipped"), ("C17", "skipped")])
        self.assertEqual(data["scope"]["unavailable"], {"ablate": audit.ABLATE_REASON})

    def test_drafts_that_cannot_be_written_disable_filing_and_keep_the_report(self):
        with mock.patch.object(audit, "write_drafts", side_effect=OSError("disk full")):
            out, written, _ = audit.finish(self.a.r.dir)
        self.assertEqual((out["mode"], out["drafts"]), ("disabled", []))
        self.assertIn("disk full", out["reason"])
        self.assertTrue(os.path.isfile(written["json"]))

    def test_a_result_that_cannot_be_handed_over_leaves_no_report_or_drafts(self):
        with mock.patch("sys.stdout") as stdout, mock.patch("sys.stderr"):
            stdout.write.side_effect = OSError("closed")
            code = audit.main(["finish", self.a.r.dir])
        self.assertEqual(code, 2)
        self.assertEqual(os.listdir(self.reports), [])


class ProbeRunTest(unittest.TestCase):
    def setUp(self):
        self.files = dict(skills("alpha"), **{"CLAUDE.md": CLAUDE})
        self.probe = Probe(self, self.files)
        self.probe.write_scenarios(written("skill-1"))
        self.probe.answer_all()
        self.probe.compare(judged(findings=[point(), point("Same lines")]))

    def audit(self):
        with mock.patch(__name__ + ".Project", return_value=self.probe.p):
            return Audit(self, origin=None)

    def test_its_findings_are_grouped_and_drafted_with_their_scenario(self):
        a = self.audit()
        a.reply(TABS)
        self.assertEqual(a.call("merge", more=[self.probe.dir])["fileable"], 2)
        self.assertIn("- Scenario: The user has a note.",
                      read(os.path.join(a.r.dir, audit.FINDINGS)))
        out, data = a.finish()
        self.assertEqual({(c["check"], c["status"]) for c in data["coverage"]
                          if c["check"] in ("C16", "C17")}, {("C16", "ran"), ("C17", "skipped")})
        self.assertEqual(data["scope"]["probe"]["probed"][0]["skill"], path_of("alpha"))
        self.assertEqual((out["unprobed"], out["dropped"]), ([], 1))
        body = next(read(d["md"]) for d in out["drafts"] if d["findings"][0].startswith("C16"))
        for text in ("- Scenario: The user has a note.", "- Reader 3: Write notes.md.", OPEN):
            self.assertIn(text, body)

    def test_files_changed_in_either_run_are_listed_once(self):
        self.probe.p.write(path_of("alpha"), "Something else.\n")
        a = self.audit()
        a.p.write("CLAUDE.md", CLAUDE + "More.\n")
        a.call("merge", more=[self.probe.dir])
        a.p.write(path_of("alpha"), "Another thing.\n")
        a.call("merge", more=[self.probe.dir])
        out, data = a.finish()
        both = [path_of("alpha"), "CLAUDE.md"]
        self.assertEqual((out["changed_files"], data["scope"]["changed_during_run"]), (both, both))
        self.assertEqual([u["skill"] for u in out["unprobed"]], [path_of("alpha")])

    def test_a_run_on_another_project_or_a_relative_path_is_refused(self):
        other = Audit(self, origin=None)
        other.call("merge", status=2, more=[self.probe.dir])
        self.assertIn("is a run on", other.stderr)
        a = self.audit()
        a.call("merge", status=2, more=[os.path.relpath(self.probe.dir, a.p.root)])
        self.assertIn("absolute", a.stderr)


class LookupTest(unittest.TestCase):
    def setUp(self):
        self.a = Audit(self)
        self.a.reply(TABS, LINTER)
        first = self.a.call("merge")
        self.assertEqual(first["fileable"], 2)
        self.a.groups({"groups": [{"title": "Tabs", "reason": "r",
                                   "findings": list(self.a.merged()["fileable"])}]})
        done, self.data = self.a.finish()
        self.body = json.loads(read(done["drafts"][0]["payload"]))["body"]
        ids = {f["title"]: f["id"] for f in self.data["findings"]}
        self.tabs, self.linter = ids["Tabs or spaces"], ids["Commit rules"]

    def merge(self, *pages):
        self.a.issues(*pages)
        self.a.call("merge")
        return self.a.merged()

    def test_a_trusted_issue_carries_its_ids_and_others_do_not(self):
        only_tabs = audit.issue_block({}, [f for f in self.data["findings"]
                                           if f["id"] == self.tabs])
        m = self.merge([issue(7, only_tabs, author="MEMBER"),
                        issue(8, self.body, author="NONE"),
                        issue(9, self.body, pull=True)],
                       [issue(10, "no block", author="COLLABORATOR"),
                        issue(11, None), issue(12, {"not": "text"}), issue(None, self.body)])
        self.assertEqual(m["carried"], {self.tabs: [7]})
        self.assertEqual(list(m["fileable"]), [self.linter])

    def test_the_same_check_and_files_under_another_id_is_similar(self):
        other = dict(next(f for f in self.data["findings"] if f["id"] == self.tabs),
                     id="C1-00000000")
        m = self.merge([issue(3, audit.issue_block({}, [other]))])
        self.assertEqual(m["carried"], {})
        self.assertEqual(m["similar"], {self.tabs: [3], self.linter: [3]})
        self.assertEqual(len(m["fileable"]), 2)
        done, _ = self.a.finish()
        self.assertEqual(done["drafts"][0]["similar"], {self.tabs: [3], self.linter: [3]})

    def test_a_block_that_does_not_parse_is_unreadable(self):
        broken = self.body.replace('{"schema_version"', '{"schema_version"oops')
        m = self.merge([issue(4, broken)])
        self.assertEqual((m["unreadable"], m["carried"]), ([4], {}))

    def test_a_filed_finding_is_not_drafted_again(self):
        self.a.issues([issue(5, self.body)])
        self.assertEqual(self.a.call("merge")["fileable"], 0)
        done, data = self.a.finish()
        self.assertEqual((done["drafts"], data["groups"]), ([], []))
        self.assertEqual(sorted(done["carried"]), sorted([self.tabs, self.linter]))


class RepairTest(unittest.TestCase):
    def test_groups_are_repaired_and_every_finding_is_held_once(self):
        a = Audit(self, origin=None)
        a.reply(TABS, LINTER)
        a.call("merge")
        tabs, linter = list(a.merged()["fileable"])
        a.groups({"groups": [
            {"title": "One\ntwo", "reason": "Both",
             "findings": [tabs, "C1-00000000", tabs, ["not", "an id"]]},
            {"title": "Empty", "reason": "x", "findings": ["C9-00000000"]},
            "not a group"]})
        out, data = a.finish()
        self.assertEqual([(g["title"], g["findings"]) for g in data["groups"]],
                         [("One two", [tabs]), ("Commit rules", [linter])])
        self.assertEqual(data["groups"][1]["reason"], audit.NOT_GROUPED)
        self.assertEqual(len(out["repairs"]), 8, out["repairs"])

    def test_a_group_without_a_title_takes_its_first_finding_title(self):
        groups, repairs = audit.repair({"groups": [{"reason": "r", "findings": ["C1-0000aaaa"]}]},
                                       {"C1-0000aaaa": "Tabs or spaces"})
        self.assertEqual(groups[0]["title"], "Tabs or spaces")
        self.assertEqual(repairs, ["groups[0]: no title given, the first finding's title is used"])

    def test_an_unparsable_groups_file_gives_one_group_per_finding(self):
        a = Audit(self, origin=None)
        a.reply(TABS, LINTER)
        a.call("merge")
        a.groups("{not json")
        _, data = a.finish()
        self.assertEqual([len(g["findings"]) for g in data["groups"]], [1, 1])


class FileableTest(unittest.TestCase):
    def test_untracked_files_and_ablate_candidates_are_not_filed(self):
        a = Audit(self, origin=None, untracked=[(".claude/rules/new.md", "Prefer small commits.\n")])
        a.reply(TABS, finding("C1", ".claude/rules/new.md", "Prefer small commits."),
                finding("C7", "CLAUDE.md", "Never commit."))
        a.call("merge")
        m = a.merged()
        where = {f["id"]: (f["check"], f["locations"][0]["file"])
                 for f in report.shown(report.prepare(m["draft"])[1])}
        self.assertEqual(sorted(where.values()), [("C1", ".claude/rules/new.md"),
                                                  ("C1", "CLAUDE.md"), ("C7", "CLAUDE.md")])
        self.assertEqual([where[i] for i in m["fileable"]], [("C1", "CLAUDE.md")])


class LocalFilesTest(unittest.TestCase):
    def test_outside_git_a_local_settings_file_is_not_filed(self):
        a = Audit(self, origin=None, in_git=False,
                  files={"CLAUDE.md": CLAUDE, "CLAUDE.local.md": "Use tabs locally.\n"})
        a.reply(TABS, finding("C1", "CLAUDE.local.md", "Use tabs locally."))
        a.call("merge")
        m = a.merged()
        where = {f["id"]: f["locations"][0]["file"]
                 for f in report.shown(report.prepare(m["draft"])[1])}
        self.assertEqual(sorted(where.values()), ["CLAUDE.local.md", "CLAUDE.md"])
        self.assertEqual([where[i] for i in m["fileable"]], ["CLAUDE.md"])


class BodyTest(unittest.TestCase):
    ENVELOPE = {"schema_version": 1, "producer": "audit", "generated_at": "2026-12-24T00:00:00Z",
                "plugin_commit": None, "repo": {"head": None, "dirty": None}}

    def finding(self, **changes):
        f = {"check": "C1", "source": "inspect", "severity": "warning", "kind": "defect",
             "status": "open", "title": "Ask @team </details> <b>",
             "locations": [{"file": "CLAUDE.md", "line": 3,
                            "quote": "Run ```` x ```` & </details> @here"}],
             "evidence": "See <details> & @owner `@x && <y>`, #12 GH-3 "
                         "https://github.com/a/b/issues/1 hooks#permission a@b.c",
             "suggestion": {"action": "rewrite", "detail": "Drop @mention.",
                            "reduction_rejected": None},
             "origin": None, "derived_from": None}
        f.update(changes)
        return dict(f, id=report.finding_id(f))

    def test_the_block_reads_back_with_lf_and_crlf(self):
        f = self.finding()
        body = audit.issue_body("Reason @x", [f], self.ENVELOPE)
        for text in (body, body.replace("\n", "\r\n")):
            items = audit.block_findings(audit.BLOCK.findall(text)[-1])
            self.assertEqual(items, [f])
            self.assertEqual(report.check_finding("f", items[0]), [])
            self.assertEqual(report.finding_id(items[0]), f["id"])

    def test_an_empty_quote_has_no_fence(self):
        f = self.finding(locations=[{"file": "a.json", "line": 3, "quote": ""}])
        body = audit.issue_body("Reason", [f], self.ENVELOPE)
        self.assertNotIn("```", body.split("<details>")[0])

    def test_text_outside_fences_cannot_mention_or_close_the_block(self):
        body = audit.issue_body("Reason @x", [self.finding()], self.ENVELOPE)
        fence = "`````\nRun ```` x ```` & </details> @here\n`````"
        self.assertIn(fence, body)
        prose, block = body.replace(fence, "").split("<details>\n")
        self.assertNotRegex(re.sub(r"`[^`]*`", "", prose),
                            r"(?<![\w.])@\w|#[0-9]|GH-[0-9]|github\.com")
        self.assertNotIn("</details>", prose)
        self.assertIn("@\u200bowner", prose)
        self.assertIn("#\u200b12 GH\u200b-3", prose)
        self.assertIn("`@x && <y>`", prose)
        self.assertIn("hooks#permission a@b.c", prose)
        self.assertIn("&lt;details&gt;", prose)
        data = block.split("\n")[3]
        self.assertFalse(set("<>&`") & set(data), data)

    def test_a_title_cannot_mention_or_reference(self):
        f = self.finding()
        group = {"title": "Ask @team about #12", "reason": "r", "findings": [f["id"]]}
        (title, _, _), = audit.parts(group, {f["id"]: f}, self.ENVELOPE)[0]
        self.assertEqual(title, "Ask @\u200bteam about #\u200b12")

    def test_backticks_that_open_no_code_span_do_not_shield_a_mention(self):
        self.assertEqual(audit._text("``@team` x`"), "``@\u200bteam` x`")
        self.assertEqual(audit._text("\\`@team `"), "\\`@\u200bteam `")
        self.assertEqual(audit._text("``a ` @b``"), "``a ` @b``")
        self.assertEqual(audit._text("\\``@x` y"), "\\``@x` y")

    def test_a_token_cut_by_the_title_limit_is_still_redacted(self):
        token = "ghp_" + "A" * 20
        title = audit._group_title("x" * (report.GROUP_TITLE_MAX - 10) + " " + token)
        self.assertNotIn("ghp_", title)
        self.assertLessEqual(len(title), report.GROUP_TITLE_MAX)

    def test_a_block_keeps_only_well_formed_findings(self):
        good = self.finding()
        text = json.dumps({"findings": [good, {"id": "bad"}, dict(good, locations=[]),
                                        dict(good, check=None)]})
        self.assertEqual(audit.block_findings(text), [good])
        for bad in ('{"x": 1}', "[]", "not json"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                audit.block_findings(bad)

    def test_a_failed_write_leaves_no_drafts_directory(self):
        f = self.finding()
        stored = dict(self.ENVELOPE, findings=[f], groups=[
            {"title": "t", "reason": "r", "findings": [f["id"]]}])
        with tempfile.TemporaryDirectory() as tmp:
            json_path = os.path.join(tmp, "20261224T000000Z.json")
            with mock.patch.object(audit.json, "dump", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    audit.write_drafts(stored, json_path, "github", {})
            self.assertEqual(os.listdir(tmp), [])

    def test_long_groups_are_split_and_a_finding_over_the_limit_is_left_out(self):
        def sized(n, size):
            return self.finding(evidence="e" * size, locations=[
                {"file": "CLAUDE.md", "line": n, "quote": "quote %d" % n}])

        big = [sized(i, 30000) for i in range(3)]
        huge = sized(9, 70000)
        group = {"title": "x" * 256, "reason": "r",
                 "findings": [f["id"] for f in big + [huge]]}
        by_id = {f["id"]: f for f in big + [huge]}
        parts, too_long = audit.parts(group, by_id, self.ENVELOPE)
        self.assertEqual(too_long, [huge["id"]])
        self.assertEqual([len(chunk) for _, _, chunk in parts], [1, 1, 1])
        self.assertEqual([t[-6:] for t, _, _ in parts], [" (1/3)", " (2/3)", " (3/3)"])
        self.assertTrue(all(len(t) <= 256 and len(b) <= audit.BODY_MAX for t, b, _ in parts))


class HarnessTest(unittest.TestCase):
    def test_audit_changes_no_file_outside_its_reports(self):
        a = Audit(self)
        a.reply(TABS)
        skip = (".git", "harness-keeper")
        before = snapshot(a.p.root, skip)
        a.call("merge")
        a.finish()
        self.assertEqual(snapshot(a.p.root, skip), before)


class CliTest(unittest.TestCase):
    def test_finish_before_merge_and_bad_arguments(self):
        a = Audit(self, origin=None)
        a.call("finish", status=2)
        self.assertIn("audit.py merge", a.stderr)
        self.assertEqual(run(AUDIT, "merge", "relative").returncode, 2)
        self.assertEqual(run(AUDIT, "file", a.r.dir).returncode, 2)


if __name__ == "__main__":
    unittest.main()
