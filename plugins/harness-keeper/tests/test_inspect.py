import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest

from helpers import Project, git, read, run, script, write

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(script("scripts", "inspection.py")))

import inspection  # noqa: E402
import inspect_fixture  # noqa: E402
import probe  # noqa: E402
from lint_checks import REGISTRY  # noqa: E402

INSPECTION = script("scripts", "inspection.py")
PARAGRAPH = ("Before you open a pull request, run the full test suite, read the diff once more "
             "and write down every command you ran so the reviewer can repeat it.")
SKILLS = {
    ".claude/skills/alpha/SKILL.md": "---\nname: alpha\ndescription: Alpha.\n---\n\n%s\n"
                                     % PARAGRAPH,
    ".claude/skills/beta/SKILL.md": "---\nname: beta\ndescription: Beta.\n---\n\n%s\n"
                                    % PARAGRAPH.replace("once more", "again"),
}
CLAUDE = "# Project\n\nAlways run the linter before you commit anything.\nNever commit.\n"


def finding(check, rel, quote, title="A problem", action="rewrite", **extra):
    out = {"check": check, "title": title, "evidence": "Why.",
           "locations": [{"file": rel, "quote": quote}],
           "suggestion": {"action": action, "detail": "Fix it.", "reduction_rejected": None}}
    out.update(extra)
    return out


class Run:
    def __init__(self, test, files=None, project=None, inspection=INSPECTION, **kwargs):
        self.test = test
        self.inspection = inspection
        self.p = project or Project(files, **kwargs)
        if project is None:
            test.addCleanup(self.p.close)
        self.work = tempfile.TemporaryDirectory()
        test.addCleanup(self.work.cleanup)
        self.out = self.call("prepare", os.path.realpath(self.work.name), status=0)
        self.dir = self.out["run"]
        with open(os.path.join(self.dir, "state.json"), encoding="utf-8") as f:
            self.state = json.load(f)

    def call(self, command, path=None, status=None):
        result = run(self.inspection, command, path or self.dir, cwd=self.p.root, env=self.p.env())
        if status is not None:
            self.test.assertEqual(result.returncode, status, result.stderr)
        self.status, self.stderr = result.returncode, result.stderr
        return json.loads(result.stdout) if result.stdout.strip() else None

    def unit(self, kind):
        return next(u["unit"] for u in self.state["units"] if u["kind"] == kind)

    def reply(self, kind, findings=(), judgments=()):
        with open(os.path.join(self.dir, self.unit(kind) + ".result.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"findings": list(findings), "judgments": list(judgments)}, f)

    def prompt(self, kind):
        return read(next(u["prompt"] for u in self.out["units"] if u["unit"] == self.unit(kind)))

    def problems(self, kind):
        out = self.call("check", status=0)
        return next(u for u in out["units"] if u["unit"] == self.unit(kind))

    def finish(self, status=None):
        out = self.call("finish", status=status)
        self.test.assertIsNotNone(out, self.stderr)
        with open(out["json"], encoding="utf-8") as f:
            data = json.load(f)
        with open(out["markdown"], encoding="utf-8") as f:
            markdown = f.read()
        return out, data, markdown

    def candidate(self):
        return self.state["candidates"][0]["id"]


def of(report, check, source="inspect"):
    return [f for f in report["findings"] if f["check"] == check and f["source"] == source]


def coverage(report, check):
    return [c for c in report["coverage"] if c["check"] == check]


class ChecksTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.dir = os.path.realpath(work.name)

    def test_a_bad_section_is_refused_by_name(self):
        good = "## C1\n\nunit: file; severity: info\n\nA problem.\n"
        path = os.path.join(self.dir, "checks.md")
        rules, recheck, reply = ("## %s\n\nText.\n\n" % s for s in ("Rules", "Recheck", "Reply"))
        write(path, rules + good + recheck + reply)
        self.assertEqual(inspection.load_checks(path),
                         {"C1": inspection.Check("file", "info", "A problem.")})
        for name, section, problem in (
                ("C2", "severity: info\n\nA problem.", "has no unit"),
                ("C2", "unit: file\n\nA problem.", "has no severity"),
                ("C2", "A problem.", "not a property"),
                ("C2", "unit: file; severity: info", "has no definition"),
                ("C2", "unit: file; severity: info; ablat: always\n\nA problem.", "'ablat'"),
                ("C2", "unit: file; severity: info; unit: code\n\nA problem.", "given twice"),
                ("C2", "unit: files; severity: info\n\nA problem.", "'files'"),
                ("C2", "unit: file; severity: high\n\nA problem.", "'high'"),
                ("C2", "unit: file; severity: info; ablate: yes\n\nA problem.", "'yes'"),
                ("C2", "unit: file; severity: info; needs: svn\n\nA problem.", "'svn'"),
                ("C2", "unit: file; severity: info; overlaps: S4 S5\n\nA problem.", "overlaps"),
                ("c2", "unit: file; severity: info\n\nA problem.", "not a check ID"),
                ("C1", "unit: file; severity: info\n\nA problem.", "two sections"),
                ("C2", "unit: file; severity: info\n\nA problem.\n\n##C3\n\n"
                       "unit: file; severity: info\n\nAnother.", "missing or mistyped"),
                ("C2", "unit: file; severity: info\n\nA problem.\n\n##C3\n\n"
                       "ablate: always; unit: file; severity: info\n\nAnother.",
                 "missing or mistyped"),
                ("Reply", "Reply.\n\n##C3\n\nunit: file; severity: info\n\nAnother.",
                 "missing or mistyped")):
            with self.subTest(section=section):
                prompts = rules + recheck + (reply if name != "Reply" else "")
                write(path, "%s%s\n## %s\n\n%s\n" % (prompts, good, name, section))
                with self.assertRaisesRegex(ValueError, r"\b%s\b.*%s" % (name, problem)):
                    inspection.load_checks(path)
        for name in ("Rules", "Recheck", "Reply"):
            section = "## %s\n\nText.\n" % name
            for broken in ("##%s\n\nText.\n" % name, "## %s\n" % name):
                with self.subTest(broken=broken):
                    write(path, (rules + good + recheck + reply).replace(section, broken))
                    with self.assertRaisesRegex(ValueError, r"\b%s\b.*missing or empty" % name):
                        inspection.load_checks(path)

    def with_check(self, section):
        for part in ("scripts", "schemas"):
            shutil.copytree(script(part), os.path.join(self.dir, part))
        checks = os.path.join(self.dir, "scripts", "inspect_checks.md")
        write(checks, "%s\n%s\n" % (read(checks), section))
        return os.path.join(self.dir, "scripts", "inspection.py")

    def test_a_check_is_added_in_its_definition_alone(self):
        path = self.with_check("## C99\n\nunit: file; severity: error; overlaps: S4\n\n"
                               "A planted problem.")
        files = {"CLAUDE.md": CLAUDE + "See [the guide](docs/missing.md).\n"}
        r = Run(self, files, inspection=path)
        self.assertIn("### C99\n\nA planted problem.\n", r.prompt("file"))
        self.assertNotIn("severity: error", r.prompt("file"))
        r.reply("file", [finding("C99", "CLAUDE.md", "Never commit."),
                         finding("C99", "CLAUDE.md", "See [the guide](docs/missing.md).")])
        r.reply("cross")
        r.reply("code")
        out, data, _ = r.finish()
        [f] = of(data, "C99")
        self.assertEqual((f["severity"], f["kind"], f["locations"][0]["quote"]),
                         ("error", "defect", "Never commit."))
        self.assertEqual(out["dropped"], 1)
        self.assertEqual(coverage(data, "C99"), [{"check": "C99", "status": "ran"}])

    def test_any_unit_whose_check_needs_git_gets_the_history(self):
        path = self.with_check("## C99\n\nunit: code; severity: error; needs: git\n\n"
                               "A planted problem.")
        files = {"CLAUDE.md": CLAUDE, ".claude/settings.json": "{}\n"}
        r = Run(self, files, inspection=path)
        self.assertRegex(r.prompt("code"), r"### `\.claude/settings\.json`\n- [0-9a-f]{12} ")
        self.assertNotIn("## Git history", r.prompt("cross"))
        outside = Run(self, files, in_git=False, inspection=path).prompt("code")
        self.assertNotIn("C99", outside)
        self.assertNotIn("## Git history", outside)

    def test_the_checks_fit_lint_probe_and_the_candidates(self):
        self.assertEqual(inspection.checks_of("candidates"), ["C13"])
        lint = {name for name, _ in REGISTRY}
        self.assertEqual(set(inspection.CHECKS) & (lint | set(probe.CHECKS)), {"C13"})
        for name, check in inspection.CHECKS.items():
            self.assertLessEqual(set(check.overlaps), lint, name)


class SplitTest(unittest.TestCase):
    def test_few_small_files_share_one_unit(self):
        self.assertEqual(inspection.split_files({"a.md": 10, "b.md": 20}), [["a.md", "b.md"]])

    def test_never_more_than_eight_units_and_no_file_is_cut(self):
        sizes = {"f%02d.md" % i: 50000 for i in range(20)}
        sizes["big.md"] = 400000
        units = inspection.split_files(sizes)
        self.assertEqual(len(units), 8)
        self.assertEqual(sorted(p for u in units for p in u), sorted(sizes))
        self.assertIn(["big.md"], units)


class PrepareTest(unittest.TestCase):
    def test_units_follow_the_files(self):
        r = Run(self, {"CLAUDE.md": CLAUDE})
        self.assertEqual([u["kind"] for u in r.state["units"]], ["file", "cross", "code"])
        self.assertEqual(r.state["candidates"], [])
        r2 = Run(self, dict(SKILLS, **{"CLAUDE.md": CLAUDE}))
        self.assertEqual([u["kind"] for u in r2.state["units"]], ["file", "cross", "code"])
        self.assertEqual(len(r2.state["candidates"]), 1)
        self.assertIn(r2.candidate(), r2.prompt("cross"))
        self.assertIn("### C13 candidates\n\n%s\n" % inspection.CHECKS["C13"].definition,
                      r2.prompt("cross"))

    def test_each_run_gets_its_own_directory(self):
        r = Run(self, {"CLAUDE.md": CLAUDE})
        again = r.call("prepare", os.path.realpath(r.work.name), status=0)
        self.assertNotEqual(again["run"], r.dir)

    def test_history_only_in_git(self):
        self.assertIn("## Git history", Run(self, {"CLAUDE.md": CLAUDE}).prompt("file"))
        self.assertNotIn("## Git history",
                         Run(self, {"CLAUDE.md": CLAUDE}, in_git=False).prompt("file"))

    def test_refuses_a_relative_path(self):
        r = Run(self, {"CLAUDE.md": CLAUDE})
        r.call("prepare", "relative", status=2)


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.r = Run(self, {"CLAUDE.md": CLAUDE, "notes/crlf.md": "x",
                            ".claude/rules/crlf.md": "first line here\r\nsecond line here\r\n",
                            "src/app.py": "print('hello world')\n"})

    def test_a_verbatim_quote_passes_and_a_paraphrase_does_not(self):
        self.r.reply("file", [finding("C1", "CLAUDE.md", "Always run the linter before you commit"
                                      " anything.\nNever commit.")])
        self.assertEqual(self.r.problems("file")["status"], "ok")
        self.r.reply("file", [finding("C1", "CLAUDE.md", "Always run the linter before commits.")])
        self.assertIn("verbatim", self.r.problems("file")["problems"][0])

    def test_line_breaks_match_a_crlf_file(self):
        self.r.reply("file", [finding("C3", ".claude/rules/crlf.md",
                                      "first line here\nsecond line here")])
        self.assertEqual(self.r.problems("file")["status"], "ok")

    def test_a_short_quote_is_refused(self):
        self.r.reply("file", [finding("C1", "CLAUDE.md", "Never")])
        self.assertIn("at least 8", self.r.problems("file")["problems"][0])

    def test_only_the_code_unit_quotes_files_outside_the_layer(self):
        quote = "print('hello world')"
        self.r.reply("file", [finding("C9", "src/app.py", quote)])
        self.assertIn("may quote", self.r.problems("file")["problems"][0])
        self.r.reply("code", [finding("D5", "src/app.py", quote)])
        self.assertEqual(self.r.problems("code")["status"], "ok")

    def test_ignored_files_are_never_quoted(self):
        self.r.p.write(".env", "SECRET_VALUE=abcdefghij\n")
        self.r.reply("code", [finding("D5", ".env", "SECRET_VALUE=abcdefghij")])
        self.assertIn("may quote", self.r.problems("code")["problems"][0])

    def test_outside_git_the_code_unit_never_quotes_a_hidden_file(self):
        r = Run(self, {"CLAUDE.md": CLAUDE}, in_git=False)
        r.p.write(".env", "SECRET_VALUE=abcdefghij\n")
        r.reply("code", [finding("D5", ".env", "SECRET_VALUE=abcdefghij")])
        self.assertIn("may quote", r.problems("code")["problems"][0])

    def test_a_check_outside_the_unit_is_refused(self):
        self.r.reply("file", [finding("D4", "CLAUDE.md", "Never commit.")])
        self.assertIn("not one of this unit's checks", self.r.problems("file")["problems"][0])

    def test_add_needs_a_reason_against_reducing(self):
        self.r.reply("file", [finding("C3", "CLAUDE.md", "Never commit.", action="add")])
        self.assertIn("reduction_rejected", self.r.problems("file")["problems"][0])

    def test_two_findings_with_one_id_collide(self):
        self.r.reply("file", [finding("C1", "CLAUDE.md", "Never commit.", title="One"),
                              finding("C1", "CLAUDE.md", "Never commit.", title="Two")])
        self.assertIn("same ID", self.r.problems("file")["problems"][0])

    def test_a_judgments_value_that_is_not_a_list_is_sent_back(self):
        r = Run(self, dict(SKILLS))
        with open(os.path.join(r.dir, r.unit("cross") + ".result.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"findings": [], "judgments": 1}, f)
        self.assertIn("must be a list", r.problems("cross")["problems"][0])

    def test_the_code_unit_quotes_a_tracked_file_with_a_non_ascii_name(self):
        self.r.p.write("src/日本語.py", "print('konnichiwa')\n")
        git(self.r.p.root, "add", "src/日本語.py")
        git(self.r.p.root, "commit", "-qm", "add")
        self.r.reply("code", [finding("D5", "src/日本語.py", "print('konnichiwa')")])
        self.assertEqual(self.r.problems("code")["status"], "ok")

    def test_history_checks_are_not_judged_outside_git(self):
        r = Run(self, {"CLAUDE.md": CLAUDE}, in_git=False)
        r.reply("file", [finding("C21", "CLAUDE.md", "Never commit.")])
        self.assertIn("not one of this unit's checks", r.problems("file")["problems"][0])

    def test_a_missing_reply_is_reported(self):
        self.assertEqual(self.r.problems("file")["status"], "missing")


class FinishTest(unittest.TestCase):
    def confirm(self, skills, first_line_only=False):
        r = Run(self, dict(skills))
        cid = r.candidate()
        paragraphs = [(rel, text.split("---\n\n")[1].strip()) for rel, text in skills.items()]
        if first_line_only:
            paragraphs = [(rel, q.splitlines()[0]) for rel, q in paragraphs]
        r.reply("cross", judgments=[{
            "candidate": cid, "verdict": "confirmed", "reason": "Copies.", "title": "Drifted copy",
            "evidence": "Same rule twice.",
            "locations": [{"file": rel, "quote": q} for rel, q in paragraphs],
            "suggestion": {"action": "merge", "detail": "Share one file."}}])
        out, data, markdown = r.finish(status=0)
        confirmed = of(data, "C13")
        self.assertEqual(len(confirmed), 1)
        self.assertEqual((confirmed[0]["status"], confirmed[0]["derived_from"]), ("confirmed", cid))
        self.assertEqual(out["counts"]["warning"], 1)
        self.assertEqual(markdown.count("#### C13-"), 1)
        return cid, confirmed[0], data

    def test_a_confirmed_candidate_with_other_quotes_stays_hidden(self):
        wrapped = {rel: text.replace(" read the diff", "\nread the diff")
                   for rel, text in SKILLS.items()}
        cid, confirmed, data = self.confirm(wrapped, first_line_only=True)
        self.assertNotEqual(confirmed["id"], cid)
        self.assertEqual([f["id"] for f in of(data, "C13", "lint")], [cid])

    def test_a_confirmed_candidate_with_the_same_quotes_is_replaced_in_place(self):
        cid, confirmed, data = self.confirm(SKILLS)
        self.assertEqual(confirmed["id"], cid)
        self.assertEqual(of(data, "C13", "lint"), [])

    def test_a_malformed_or_repeated_judgment_is_sent_back(self):
        r = Run(self, dict(SKILLS))
        cid = r.candidate()
        rejected = {"candidate": cid, "verdict": "rejected", "reason": "Different."}
        r.reply("cross", judgments=[dict(rejected, candidate=[cid])])
        self.assertIn("must name one of", r.problems("cross")["problems"][0])
        r.reply("cross", judgments=[rejected, rejected])
        self.assertIn("judged twice", r.problems("cross")["problems"][0])

    def test_a_confirmation_quoting_other_files_is_sent_back(self):
        r = Run(self, dict(SKILLS, **{"CLAUDE.md": CLAUDE}))
        r.reply("cross", judgments=[{
            "candidate": r.candidate(), "verdict": "confirmed", "reason": "Copies.",
            "title": "Drifted copy", "evidence": "Same rule twice.",
            "locations": [{"file": "CLAUDE.md", "quote": "Never commit."},
                          {"file": "CLAUDE.md", "quote": "Always run the linter"}],
            "suggestion": {"action": "merge", "detail": "Share one file."}}])
        self.assertIn("candidate's own files", r.problems("cross")["problems"][0])

    def test_rejected_and_unjudged_candidates(self):
        r = Run(self, dict(SKILLS))
        r.reply("cross", judgments=[{"candidate": r.candidate(), "verdict": "rejected",
                                     "reason": "They must differ."}])
        _, data, _ = r.finish()
        self.assertEqual(of(data, "C13", "lint")[0]["status"], "rejected")
        r2 = Run(self, dict(SKILLS))
        _, data2, _ = r2.finish()
        self.assertEqual(of(data2, "C13", "lint")[0]["status"], "open")

    def test_severity_and_kind_come_from_the_check(self):
        r = Run(self, {"CLAUDE.md": CLAUDE})
        r.reply("file", [finding("C1", "CLAUDE.md", "Always run the linter before you commit"),
                         finding("C7", "CLAUDE.md", "Never commit."),
                         finding("C9", "CLAUDE.md", "# Project\n\nAlways run the linter"),
                         finding("C21", "CLAUDE.md", "before you commit anything."),
                         finding("C5", "CLAUDE.md", "# Project", ablate=True),
                         finding("C5", "CLAUDE.md", "run the linter before you commit")])
        out, data, _ = r.finish(status=1)
        self.assertEqual(of(data, "C1")[0]["severity"], "error")
        self.assertEqual([of(data, c)[0]["kind"] for c in ("C7", "C9", "C21")],
                         ["ablate_candidate"] * 3)
        self.assertEqual({f["locations"][0]["quote"]: f["kind"] for f in of(data, "C5")},
                         {"# Project": "ablate_candidate",
                          "run the linter before you commit": "defect"})
        self.assertEqual(out["counts"]["error"], 1)

    def test_line_is_null_for_a_repeated_quote(self):
        text = "# Project\n\nRun the tests first.\n\n## Again\n\nRun the tests first.\n"
        r = Run(self, {"CLAUDE.md": text})
        r.reply("file", [finding("C6", "CLAUDE.md", "Run the tests first."),
                         finding("C8", "CLAUDE.md", "## Again\n\nRun the tests first.")])
        _, data, _ = r.finish()
        self.assertIsNone(of(data, "C6")[0]["locations"][0]["line"])
        self.assertEqual(of(data, "C8")[0]["locations"][0]["line"], 5)

    def test_origin_prefers_the_merge_commit_over_the_subject(self):
        p = Project({"CLAUDE.md": "# Project\n"})
        self.addCleanup(p.close)
        git(p.root, "switch", "-q", "-c", "feat/7-rule")
        p.write("CLAUDE.md", "# Project\n\nAlways write a changelog entry.\n")
        git(p.root, "commit", "-qam", "feat: add a rule (#7)")
        git(p.root, "switch", "-q", "main")
        git(p.root, "merge", "-q", "--no-ff", "feat/7-rule", "-m", "Merge pull request #12 from x")
        p.write("CLAUDE.md", "# Project\n\nAlways write a changelog entry.\n\nNo merges here.\n")
        git(p.root, "commit", "-qam", "docs: add another (#9)")
        git(p.root, "switch", "-q", "-c", "feat/8-other")
        p.write("README.md", "other\n")
        git(p.root, "add", "README.md")
        git(p.root, "commit", "-qm", "docs: unrelated")
        git(p.root, "switch", "-q", "main")
        git(p.root, "merge", "-q", "--no-ff", "feat/8-other", "-m", "Merge pull request #15 from y")
        r = Run(self, project=p)
        r.reply("file", [finding("C5", "CLAUDE.md", "Always write a changelog entry."),
                         finding("C21", "CLAUDE.md", "No merges here.")])
        _, data, _ = r.finish()
        self.assertEqual(of(data, "C5")[0]["origin"]["pr"], 12)
        self.assertEqual(of(data, "C21")[0]["origin"]["pr"], 9)

    def test_origin_names_the_commit_of_the_quote_s_unique_line(self):
        p = Project({"CLAUDE.md": "# Project\n\n---\n\nFirst rule here.\n"})
        self.addCleanup(p.close)
        p.write("CLAUDE.md", "# Project\n\n---\n\nFirst rule here.\n\n---\nSecond rule added.\n")
        git(p.root, "commit", "-qam", "docs: add a second rule")
        second = git(p.root, "rev-parse", "HEAD")
        r = Run(self, project=p)
        r.reply("file", [finding("C5", "CLAUDE.md", "---\nSecond rule added.")])
        _, data, _ = r.finish()
        self.assertEqual(of(data, "C5")[0]["origin"]["commit"], second)

    def test_origin_is_null_for_an_uncommitted_file(self):
        r = Run(self, {"CLAUDE.md": CLAUDE}, commit=False)
        r.reply("file", [finding("C5", "CLAUDE.md", "Never commit.")])
        _, data, _ = r.finish()
        self.assertIsNone(of(data, "C5")[0]["origin"])

    def test_a_finding_lint_already_made_is_dropped(self):
        r = Run(self, {"CLAUDE.md": "# Project\n\nSee [the guide](docs/missing.md).\n"})
        self.assertTrue([f for f in r.state["lint"]["findings"] if f["check"] == "S4"])
        r.reply("file", [finding("C2", "CLAUDE.md", "See [the guide](docs/missing.md).")])
        out, data, _ = r.finish()
        self.assertEqual(of(data, "C2"), [])
        self.assertEqual(out["dropped"], 1)

    def test_a_token_quoted_by_a_judge_is_redacted_in_the_report(self):
        token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0"
        r = Run(self, {"CLAUDE.md": CLAUDE + "Use the token %s for the API.\n" % token})
        r.reply("file", [finding("C4", "CLAUDE.md", "Use the token %s for the API." % token,
                                 evidence="It holds %s." % token)])
        out, data, markdown = r.finish()
        self.assertNotIn(token, read(out["json"]))
        self.assertNotIn(token, markdown)
        self.assertIn("<redacted>", of(data, "C4")[0]["locations"][0]["quote"])

    def test_a_file_changed_during_the_run_is_listed_and_its_stale_quote_dropped(self):
        r = Run(self, {"CLAUDE.md": CLAUDE})
        r.reply("file", [finding("C5", "CLAUDE.md", "Never commit.")])
        r.p.write("CLAUDE.md", "# Project\n")
        out, data, _ = r.finish()
        self.assertEqual(out["changed_files"], ["CLAUDE.md"])
        self.assertEqual(data["scope"]["changed_during_run"], ["CLAUDE.md"])
        self.assertEqual(of(data, "C5"), [])

    def test_a_repeated_finding_is_left_out_of_the_report(self):
        r = Run(self, {"CLAUDE.md": CLAUDE})
        r.reply("file", [finding("C3", "CLAUDE.md", "Never commit.", title="One"),
                         finding("C3", "CLAUDE.md", "Never commit.", title="Two")])
        out, data, _ = r.finish(status=0)
        self.assertEqual([f["title"] for f in of(data, "C3")], ["One"])
        self.assertEqual(out["dropped"], 1)
        self.assertEqual(coverage(data, "C3")[0]["reason"], "not read: CLAUDE.md")

    def test_a_unit_without_a_reply_leaves_its_checks_skipped(self):
        r = Run(self, {"CLAUDE.md": CLAUDE})
        r.reply("code", [])
        r.reply("cross", [])
        out, data, _ = r.finish()
        self.assertEqual(out["failed_units"], [r.unit("file")])
        self.assertEqual(coverage(data, "C1")[0],
                         {"check": "C1", "status": "skipped", "reason": "not read: CLAUDE.md"})
        self.assertEqual(coverage(data, "D4")[0], {"check": "D4", "status": "ran"})
        self.assertEqual(coverage(data, "C10")[0], {"check": "C10", "status": "ran"})
        self.assertEqual(len(coverage(data, "C13")), 1)

    def test_the_harness_is_unchanged_by_a_run(self):
        files = dict(SKILLS, **{"CLAUDE.md": CLAUDE, ".claude/settings.json": "{}\n"})
        r = Run(self, files)

        def digest():
            out = {}
            for rel in files:
                with open(r.p.path(rel), "rb") as f:
                    out[rel] = hashlib.sha256(f.read()).hexdigest()
            return out
        before = digest()
        r.reply("file", [finding("C5", "CLAUDE.md", "Never commit.")])
        r.call("check", status=0)
        r.finish()
        self.assertEqual(digest(), before)


class FixtureTest(unittest.TestCase):
    def test_the_fixture_gives_every_unit_and_a_c13_candidate(self):
        p = Project({})
        self.addCleanup(p.close)
        root = os.path.join(os.path.dirname(p.root), "fixture")
        inspect_fixture.materialize(root)
        result = run(INSPECTION, "prepare", os.path.join(os.path.dirname(p.root), "work"),
                     cwd=root, env=p.env())
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(os.path.join(json.loads(result.stdout)["run"], "state.json"),
                  encoding="utf-8") as f:
            state = json.load(f)
        self.assertEqual([u["kind"] for u in state["units"]], ["file", "cross", "code"])
        self.assertEqual(len(state["candidates"]), 1)
        self.assertEqual(len(state["history"]["CLAUDE.md"]), 3)
        checks, rel, piece = inspect_fixture.PLANTED[0]
        hit = {"check": checks[0], "status": "open",
               "locations": [{"file": rel, "quote": "- %s." % piece}]}
        absent = inspect_fixture.missing({"findings": [hit]})
        self.assertEqual(len(absent), len(inspect_fixture.PLANTED) - 1)
        self.assertNotIn(list(checks), [m["checks"] for m in absent])


if __name__ == "__main__":
    unittest.main()
