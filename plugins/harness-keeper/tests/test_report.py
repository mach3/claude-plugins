import copy
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from helpers import git, read, run, run_json, script, write

REPORT = script("scripts", "report.py")
sys.path.insert(0, os.path.dirname(REPORT))

import report  # noqa: E402

NOW = datetime.datetime(2026, 12, 20, 10, 0, 0, tzinfo=datetime.timezone.utc)


def finding(**changes):
    f = {
        "check": "D1",
        "source": "lint",
        "severity": "error",
        "kind": "defect",
        "status": "open",
        "title": "CLAUDE.md names a script that package.json does not define",
        "locations": [{"file": "CLAUDE.md", "line": 42, "quote": "Run tests with `pnpm test:unit`"}],
        "evidence": "package.json scripts: test, lint. No test:unit.",
        "suggestion": {"action": "rewrite", "detail": "Point to `pnpm test`.",
                       "reduction_rejected": None},
        "origin": None,
        "derived_from": None,
    }
    f.update(changes)
    return f


def draft(findings=None, coverage=None, producer="lint"):
    return {
        "producer": producer,
        "scope": {"files": ["CLAUDE.md"]},
        "coverage": coverage if coverage is not None else [{"check": "D1", "status": "ran"}],
        "findings": findings if findings is not None else [finding()],
    }


def at(f, **loc):
    return dict(f, locations=[dict(f["locations"][0], **loc)])


class Repo:
    def __init__(self, commit=True):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        git(self.root, "init", "-q")
        if commit:
            write(os.path.join(self.root, "README.md"), "readme\n")
            git(self.root, "add", ".")
            git(self.root, "commit", "-q", "-m", "init")

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def reports_dir(self):
        return self.path(*report.REPORTS_DIR.split("/"))

    def reports(self):
        d = self.reports_dir()
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def close(self):
        self.tmp.cleanup()


class FindingIdTest(unittest.TestCase):
    def test_lines_do_not_count_and_the_quote_does(self):
        base = finding()
        self.assertEqual(report.finding_id(base), report.finding_id(at(base, line=50)))
        self.assertNotEqual(report.finding_id(base),
                            report.finding_id(at(base, quote="Run tests with `pnpm test`")))

    def test_whitespace_width_and_location_order_do_not_count(self):
        base = finding()
        self.assertEqual(report.finding_id(base),
                         report.finding_id(at(base, quote="  Run tests\twith\n`pnpm test:unit`  ")))
        wide = finding(locations=[{"file": "CLAUDE.md", "line": 1, "quote": "ＡＢＣ　１"}])
        narrow = finding(locations=[{"file": "CLAUDE.md", "line": 1, "quote": "ABC 1"}])
        self.assertEqual(report.finding_id(wide), report.finding_id(narrow))
        a = {"file": "CLAUDE.md", "line": 1, "quote": "x"}
        b = {"file": "AGENTS.md", "line": 2, "quote": "x"}
        self.assertEqual(report.finding_id(finding(locations=[a, b])),
                         report.finding_id(finding(locations=[b, a])))

    def test_a_leading_dot_slash_does_not_count(self):
        self.assertEqual(report.finding_id(at(finding(), file="./CLAUDE.md")),
                         report.finding_id(finding()))


class ValidateTest(unittest.TestCase):
    def assertProblem(self, d, fragment):
        problems = report.validate(d)
        self.assertTrue(any(fragment in p for p in problems), problems)

    def test_valid_draft(self):
        self.assertEqual(report.validate(draft()), [])

    def test_each_problem_is_reported(self):
        missing = finding()
        del missing["evidence"]
        cases = {
            "missing evidence": (draft([missing]), "missing evidence"),
            "bad enum": (draft([finding(severity="fatal")]), "severity"),
            "bad producer": (draft(producer="ablate"), "producer"),
            "bad check": (draft([finding(check="d-1")]), "check"),
            "absolute path": (draft([at(finding(), file="/repo/CLAUDE.md")]), "relative"),
            "dotdot path": (draft([at(finding(), file="docs/../../CLAUDE.md")]), "relative"),
            "add without reason": (draft([finding(suggestion={
                "action": "add", "detail": "Add a reason.", "reduction_rejected": None})]),
                "reduction_rejected"),
            "skipped without reason": (draft(coverage=[{"check": "M1", "status": "skipped"}]),
                                       "reason"),
            "not_available without reason": (
                draft(coverage=[{"check": "C16", "status": "not_available"}]), "reason"),
            "wrong id": (draft([finding(id="D1-00000000")]), "does not match"),
        }
        for kind, (d, fragment) in cases.items():
            with self.subTest(kind=kind):
                self.assertProblem(d, fragment)

    def test_every_problem_in_one_draft(self):
        d = draft([finding(severity="fatal"), at(finding(), file="/abs")],
                  coverage=[{"check": "M1", "status": "skipped"}])
        self.assertEqual(len(report.validate(d)), 3, report.validate(d))

    def test_a_matching_id_is_accepted(self):
        f = finding()
        self.assertEqual(report.validate(draft([finding(id=report.finding_id(f))])), [])


TOKEN = "ghp_" + "a1b2c3d4e5f6g7h8"


class RedactionTest(unittest.TestCase):
    def test_every_text_field_and_group_is_written_redacted(self):
        repo = Repo()
        self.addCleanup(repo.close)
        leaky = finding(title="uses " + TOKEN, evidence="token " + TOKEN,
                        suggestion={"action": "add", "detail": "drop " + TOKEN,
                                    "reduction_rejected": "keeps " + TOKEN},
                        locations=[{"file": "CLAUDE.md", "line": 1, "quote": "key " + TOKEN}])
        clean = report.redact_finding(copy.deepcopy(leaky))
        d = dict(draft([leaky]), groups=[{"title": "Fix " + TOKEN, "reason": "Has " + TOKEN,
                                         "findings": [report.finding_id(clean)]}])
        written = report.write_report(d, cwd=repo.root)
        text = read(written["json"]) + read(written["markdown"])
        self.assertNotIn(TOKEN, text)
        self.assertEqual(text.count("<redacted>"), 12)

    def test_a_redacted_and_an_unredacted_draft_get_the_same_ids(self):
        leaky = at(finding(), quote="key " + TOKEN)
        clean = at(finding(), quote="key <redacted>")
        written = [f["id"] for f in report.prepare(draft([leaky]))[1]]
        self.assertEqual(written, [f["id"] for f in report.prepare(draft([clean]))[1]])
        self.assertEqual(written, [report.finding_id(leaky)])


class GroupsTest(unittest.TestCase):
    def setUp(self):
        self.defect = finding()
        self.ablate = finding(check="C7", kind="ablate_candidate", severity="info", title="a")
        self.rejected = finding(check="C1", status="rejected", title="r")
        self.ids = {"defect": report.finding_id(self.defect),
                    "ablate": report.finding_id(self.ablate),
                    "rejected": report.finding_id(self.rejected)}

    def problems(self, *groups):
        return report.validate(dict(draft([self.defect, self.ablate, self.rejected]),
                                    groups=list(groups)))

    def group(self, **changes):
        g = {"title": "Fix the scripts", "reason": "One edit fixes both",
             "findings": [self.ids["defect"]]}
        g.update(changes)
        return g

    def test_a_valid_group(self):
        self.assertEqual(self.problems(self.group()), [])

    def test_each_invalid_group_is_reported(self):
        cases = {
            "unknown id": (self.group(findings=["D1-00000000"]), "not a shown defect"),
            "ablate id": (self.group(findings=[self.ids["ablate"]]), "not a shown defect"),
            "rejected id": (self.group(findings=[self.ids["rejected"]]), "not a shown defect"),
            "multi-line title": (self.group(title="Fix\nthe scripts"), "title"),
            "long title": (self.group(title="x" * 257), "title"),
            "empty findings": (self.group(findings=[]), "non-empty list"),
            "no reason": (self.group(reason=" "), "reason"),
        }
        for kind, (g, fragment) in cases.items():
            with self.subTest(kind=kind):
                problems = self.problems(g)
                self.assertTrue(any(fragment in p for p in problems), problems)

    def test_an_id_in_two_groups(self):
        problems = self.problems(self.group(), self.group(title="Again"))
        self.assertTrue(any("already in groups[0]" in p for p in problems), problems)


class MergeTest(unittest.TestCase):
    def test_identical_findings_merge_their_locations(self):
        repo = Repo()
        self.addCleanup(repo.close)
        second = at(finding(), line=90)
        written = report.write_report(draft([finding(), second, copy.deepcopy(second)]),
                                      cwd=repo.root)
        merged = json.loads(read(written["json"]))["findings"]
        self.assertEqual(len(merged), 1)
        self.assertEqual([loc["line"] for loc in merged[0]["locations"]], [42, 90])

    def test_same_id_with_other_fields_differing_is_rejected(self):
        problems = report.validate(draft([finding(), finding(status="confirmed")]))
        self.assertTrue(any("same id" in p and "status" in p for p in problems), problems)


class WriteTest(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.close)

    def write(self, d=None, cwd=None):
        return report.write_report(d or draft(), cwd=cwd or self.repo.root)

    def load(self, written):
        return json.loads(read(written["json"]))

    def test_a_leading_dot_slash_is_dropped_from_the_stored_path(self):
        stored = self.load(self.write(draft([at(finding(), file="./CLAUDE.md")])))
        self.assertEqual(stored["findings"][0]["locations"][0]["file"], "CLAUDE.md")

    def test_pair_under_the_toplevel_from_a_subdirectory(self):
        os.makedirs(self.repo.path("sub", "dir"))
        written = self.write(cwd=self.repo.path("sub", "dir"))
        self.assertEqual(os.path.dirname(written["json"]),
                         self.repo.path(".claude", "harness-keeper", "reports"))
        self.assertEqual(os.path.splitext(written["json"])[0],
                         os.path.splitext(written["markdown"])[0])
        data = self.load(written)
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["producer"], "lint")
        self.assertRegex(data["generated_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(data["repo"]["head"], git(self.repo.root, "rev-parse", "HEAD"))
        self.assertRegex(data["findings"][0]["id"], r"^D1-[0-9a-f]{8}$")
        self.assertEqual(data["groups"], [])
        self.assertEqual(written["id_count"], 1)

    def test_two_writes_in_one_second_do_not_overwrite(self):
        with mock.patch.object(report, "_now", return_value=NOW):
            first = self.write()
            second = self.write()
        self.assertEqual(os.path.basename(first["json"]), "20261220T100000Z.json")
        self.assertEqual(os.path.basename(second["json"]), "20261220T100000Z-2.json")
        self.assertEqual(len(self.repo.reports()), 4)

    def test_invalid_draft_writes_nothing(self):
        with self.assertRaises(report.InvalidDraft):
            self.write(draft([finding(severity="fatal")]))
        self.assertEqual(self.repo.reports(), [])

    def test_dirty_ignores_the_reports_and_sees_tracked_changes(self):
        self.assertIs(self.load(self.write())["repo"]["dirty"], False)
        self.assertIs(self.load(self.write())["repo"]["dirty"], False)
        write(self.repo.path("README.md"), "changed\n")
        self.assertIs(self.load(self.write())["repo"]["dirty"], True)

    def test_unborn_head(self):
        empty = Repo(commit=False)
        self.addCleanup(empty.close)
        data = self.load(self.write(cwd=empty.root))
        self.assertIsNone(data["repo"]["head"])

    def test_outside_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = os.path.realpath(tmp)
            with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": os.path.dirname(tmp)}):
                written = self.write(cwd=tmp)
            self.assertTrue(written["json"].startswith(tmp + os.sep))
            self.assertEqual(self.load(written)["repo"], {"root": ".", "head": None, "dirty": None})


class PluginCommitTest(unittest.TestCase):
    def commit_of(self, plugin_root):
        scripts = os.path.join(plugin_root, "scripts")
        os.makedirs(scripts, exist_ok=True)
        shutil.copy(REPORT, scripts)
        code = "import sys; sys.path.insert(0, %r); import report; print(report.plugin_commit())"
        r = subprocess.run([sys.executable, "-c", code % scripts], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_cache_directory_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.commit_of(os.path.join(tmp, "99031dd2a90b")), "99031dd2a90b")

    def test_unrelated_enclosing_repository(self):
        repo = Repo()
        self.addCleanup(repo.close)
        self.assertEqual(self.commit_of(repo.path("plugins", "cache", "x", "0.1.0")), "None")

    def test_repository_that_tracks_the_plugin(self):
        repo = Repo()
        self.addCleanup(repo.close)
        plugin = repo.path("plugins", "harness-keeper")
        write(os.path.join(plugin, ".claude-plugin", "plugin.json"), "{}\n")
        git(repo.root, "add", ".")
        git(repo.root, "commit", "-q", "-m", "plugin")
        expected = git(repo.root, "rev-parse", "--short=12", "HEAD")
        self.assertEqual(self.commit_of(plugin), expected)


class LatestTest(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.close)
        self.dir = self.repo.reports_dir()

    def put(self, stem, producer="lint", markdown=True, body=None):
        write(os.path.join(self.dir, stem + ".json"),
              body if body is not None else json.dumps({"producer": producer}))
        if markdown:
            write(os.path.join(self.dir, stem + ".md"), "# report\n")

    def latest(self, producer=None):
        found = report.latest_report(cwd=self.repo.root, producer=producer)
        return found and os.path.basename(found["json"])

    def test_numeric_suffix_order(self):
        self.put("20261220T100000Z-9")
        self.put("20261220T100000Z-10")
        self.put("20261219T235959Z-11")
        self.assertEqual(self.latest(), "20261220T100000Z-10.json")

    def test_skips_incomplete_and_unparsable(self):
        self.put("20261220T100000Z")
        self.put("20261220T100001Z", markdown=False)
        self.put("20261220T100002Z", body="{not json")
        write(os.path.join(self.dir, ".tmp-zzzz.json"), "{}")
        self.assertEqual(self.latest(), "20261220T100000Z.json")

    def test_producer_filter(self):
        self.put("20261220T100000Z", producer="audit")
        self.put("20261220T100001Z", producer="lint")
        self.assertEqual(self.latest("audit"), "20261220T100000Z.json")
        self.assertIsNone(self.latest("inspect"))

    def test_none(self):
        self.assertIsNone(self.latest())


class ProbeFieldTest(unittest.TestCase):
    FIELD = {"scenario": "The user has a note.", "answers": ["One.", "Two.", "Three."]}

    def probed(self, **changes):
        return finding(check="C16", source="probe", probe=dict(self.FIELD, **changes))

    def test_a_probe_finding_needs_it_and_no_other_may_have_it(self):
        for f in (self.probed(), self.probed(scenario="x" * 1000)):
            self.assertEqual(report.validate(draft([f], producer="probe")), [])
        for name, f in {
                "missing": finding(check="C16", source="probe"),
                "on another source": finding(probe=self.FIELD),
                "two lines": self.probed(scenario="One\ntwo"),
                "too long": self.probed(scenario="x" * 1001),
                "two answers": self.probed(answers=["One.", "Two."]),
                "empty answer": self.probed(answers=["One.", "Two.", " "])}.items():
            with self.subTest(name=name):
                self.assertTrue(any(".probe" in p for p in report.validate(draft([f]))))

    def test_tokens_in_it_are_redacted(self):
        token = "ghp_" + "a" * 20
        _, findings, _ = report.prepare(draft([self.probed(
            scenario="Use " + token, answers=[token, "Two.", "Three."])]))
        self.assertNotIn(token, json.dumps(findings))


class MarkdownTest(unittest.TestCase):
    def render(self, findings, coverage=None):
        d = draft(findings, coverage)
        self.assertEqual(report.validate(d), [])
        return report.render_markdown({
            "producer": "audit", "generated_at": "2026-12-20T10:00:00Z",
            "repo": {"root": ".", "head": None, "dirty": None}, "coverage": d["coverage"],
            "findings": [dict(f, id=report.finding_id(f)) for f in findings]})

    def test_section_order_and_coverage_reasons(self):
        text = self.render([finding()], coverage=[
            {"check": "S1", "status": "ran"},
            {"check": "M1", "status": "skipped", "reason": "only 3 local sessions (need 10)"},
            {"check": "C16", "status": "not_available", "reason": "probe is not installed"}])
        headings = [line for line in text.splitlines() if line.startswith("## ")]
        self.assertEqual(headings, ["## Summary", "## Coverage", "## Findings",
                                    "## Ablate candidates", "## Rejected"])
        self.assertIn("| M1 | skipped | only 3 local sessions (need 10) |", text)
        self.assertIn("| C16 | not_available | probe is not installed |", text)

    def test_a_skill_that_is_not_available_is_named_under_coverage(self):
        report_ = {"producer": "audit", "generated_at": "2026-12-20T10:00:00Z",
                   "repo": {"root": ".", "head": None, "dirty": None}, "coverage": [],
                   "findings": [], "scope": {"unavailable": {"ablate": "not in this version"}}}
        text = report.render_markdown(report_)
        self.assertIn("Not available: ablate (not in this version)",
                      text[text.index("## Coverage"):text.index("## Findings")])

    def test_findings_by_severity(self):
        text = self.render([finding(check="C1", severity="info", title="i"),
                            finding(check="C2", severity="warning", title="w"),
                            finding(check="C3", severity="error", title="e")])
        findings = text[text.index("## Findings"):text.index("## Ablate candidates")]
        headings = [line for line in findings.splitlines() if line.startswith("### ")]
        self.assertEqual(headings, ["### Error", "### Warning", "### Info"])

    def test_listing_rules(self):
        candidate = finding(check="C13", status="confirmed", title="candidate",
                            locations=[{"file": "a.md", "line": 1, "quote": "same"}])
        replacing = finding(check="C13", source="inspect", title="replacing",
                            derived_from=report.finding_id(candidate),
                            locations=[{"file": "a.md", "line": 1, "quote": "same"},
                                       {"file": "b.md", "line": 1, "quote": "same"}])
        dropped = finding(check="C1", status="rejected", title="dropped")
        ablate = finding(check="C7", kind="ablate_candidate", severity="info", title="emphasis")
        text = self.render([candidate, replacing, dropped, ablate])
        self.assertNotIn(": candidate", text)
        self.assertIn(": replacing", text)
        self.assertNotIn(": dropped", text)
        self.assertIn(": emphasis", text)
        self.assertIn("- Error: 1", text)
        self.assertIn("- Ablate candidates: 1", text)
        self.assertIn("1 candidates rejected.", text)

    def test_a_finding_naming_its_own_id_stays_listed(self):
        confirmed = finding(check="C13", source="inspect", status="confirmed", title="confirmed")
        text = self.render([dict(confirmed, derived_from=report.finding_id(confirmed))])
        self.assertIn(": confirmed", text)
        self.assertIn("- Error: 1", text)

    def test_a_rejected_finding_replaces_nothing(self):
        kept = finding(check="C13", title="kept")
        refused = finding(check="C14", status="rejected", title="refused",
                          derived_from=report.finding_id(kept))
        text = self.render([kept, refused])
        self.assertIn(": kept", text)
        self.assertIn("- Error: 1", text)
        self.assertIn("1 candidates rejected.", text)

    def test_a_rejected_ablate_candidate_is_only_counted(self):
        text = self.render([finding(check="C7", kind="ablate_candidate", severity="info",
                                    status="rejected", title="emphasis")])
        self.assertNotIn(": emphasis", text)
        self.assertIn("- Ablate candidates: 0", text)
        self.assertIn("1 candidates rejected.", text)


class CliTest(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.close)
        os.makedirs(self.repo.path("sub"))
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.draft = os.path.join(self.tmp.name, "draft.json")
        write(self.draft, json.dumps(draft()))

    def test_write_then_latest_and_one_suggestion_line(self):
        r = run(REPORT, "write", self.draft, cwd=self.repo.path("sub"))
        self.assertEqual(r.returncode, 0, r.stderr)
        written = json.loads(r.stdout)
        self.assertTrue(os.path.isfile(written["json"]) and os.path.isfile(written["markdown"]))
        self.assertEqual(len(r.stderr.splitlines()), 1)
        self.assertIn(".claude/harness-keeper/", r.stderr)
        self.assertFalse(os.path.exists(self.repo.path(".gitignore")))
        found = run_json(self, REPORT, "latest", cwd=self.repo.path("sub"))
        self.assertEqual(found, {"json": written["json"], "markdown": written["markdown"]})

    def test_write_prints_only_the_paths_and_the_id_count(self):
        r = run(REPORT, "write", self.draft, cwd=self.repo.path("sub"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(set(json.loads(r.stdout)), {"json", "markdown", "id_count"})

    def test_no_suggestion_when_ignored_and_gitignore_unchanged(self):
        write(self.repo.path(".gitignore"), ".claude/harness-keeper/\n")
        before = read(self.repo.path(".gitignore"))
        r = run(REPORT, "write", self.draft, cwd=self.repo.path("sub"))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(read(self.repo.path(".gitignore")), before)

    def test_invalid_draft_and_unreadable_draft(self):
        write(self.draft, json.dumps(draft([finding(severity="fatal")])))
        r = run(REPORT, "write", self.draft, cwd=self.repo.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn("severity", r.stderr)
        write(self.draft, "{not json")
        self.assertEqual(run(REPORT, "write", self.draft, cwd=self.repo.root).returncode, 2)
        self.assertEqual(run(REPORT, "write", self.draft + ".missing",
                             cwd=self.repo.root).returncode, 2)

    def test_text_that_is_not_utf8_is_an_invalid_draft(self):
        write(self.draft, json.dumps(draft([at(finding(), quote="\ud800")])))
        r = run(REPORT, "write", self.draft, cwd=self.repo.root)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(len(r.stderr.splitlines()), 1, r.stderr)
        self.assertIn("UTF-8", r.stderr)
        self.assertEqual(self.repo.reports(), [])

    def test_latest_without_reports_and_usage_error(self):
        self.assertEqual(run(REPORT, "latest", cwd=self.repo.root).returncode, 1)
        self.assertEqual(run(REPORT, "latest", "--producer", "ablate",
                             cwd=self.repo.root).returncode, 2)


if __name__ == "__main__":
    unittest.main()
