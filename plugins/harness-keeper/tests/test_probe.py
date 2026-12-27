import json
import os
import re
import sys
import tempfile
import unittest

from helpers import Project, git, read, run, script, snapshot, write

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(script("scripts", "probe.py")))

import probe  # noqa: E402
import probe_fixture  # noqa: E402

PROBE = script("scripts", "probe.py")
OPEN = "Put the note in the right place."
LIMIT = "Do not use this for large changes."
LAST = "Tell the user when you are done."
BODY = "---\nname: %s\ndescription: A skill.\n---\n\n%s\n%s\n%s\n"


def path_of(name):
    return ".claude/skills/%s/SKILL.md" % name


def skills(*names, **extra):
    files = {path_of(name): BODY % (name, OPEN, LIMIT, LAST) for name in names}
    return dict(files, **extra)


def scenario(check="C16", situation="The user has a note.", lines=OPEN):
    return {"check": check, "situation": situation, "lines": lines}


def written(*keys, scenarios=None, boundary=None):
    return {"skills": [{"skill": key, "boundary": boundary,
                        "scenarios": scenarios or [scenario()]} for key in keys]}


def answer(sid="scenario-1", action="Write notes.md.", **extra):
    return dict({"scenario": sid, "actions": [action], "stops_at": "Done.", "assumed": [],
                 "missing": []}, **extra)


def point(title="Where the note goes", quotes=(OPEN,)):
    return {"title": title, "evidence": "Two files.", "quotes": list(quotes), "suggestion": {
        "action": "rewrite", "detail": "Name the file.", "reduction_rejected": None}}


def judged(sid="scenario-1", outcome="finding", findings=None, **extra):
    out = dict({"scenario": sid, "outcome": outcome}, **extra)
    if outcome == "finding":
        out["findings"] = [point()] if findings is None else findings
    return out


class Probe:
    def __init__(self, test, files, names=(), **kwargs):
        self.test = test
        self.p = Project(files, **kwargs)
        test.addCleanup(self.p.close)
        self.work = tempfile.TemporaryDirectory()
        test.addCleanup(self.work.cleanup)
        self.prepare(*names)

    def call(self, *args, status=0, cwd=None):
        result = run(PROBE, *args, cwd=cwd or self.p.root, env=self.p.env())
        self.test.assertEqual(result.returncode, status, result.stderr)
        self.stderr = result.stderr
        return json.loads(result.stdout) if result.stdout.strip() else None

    def prepare(self, *names, status=0, cwd=None):
        self.out = self.call("prepare", os.path.realpath(self.work.name), *names, status=status,
                             cwd=cwd)
        if self.out:
            self.dir = self.out["run"]
        return self.out

    def next(self):
        self.units = {u["unit"]: u for u in self.call("next", self.dir)["units"]}
        return sorted(self.units)

    def reply(self, unit, value):
        write(self.units[unit]["result"], value if isinstance(value, str) else json.dumps(value))

    def prompt(self, unit):
        return read(self.units[unit]["prompt"])

    def write_scenarios(self, value):
        self.next()
        self.reply("batch-1-writer", value)

    def answer_all(self, *answers):
        self.next()
        for n in (1, 2, 3):
            self.reply("batch-1-reader-%d" % n, {"answers": list(answers or [answer()])})

    def compare(self, *outcomes):
        self.next()
        self.reply("batch-1-comparer", {"scenarios": list(outcomes)})

    def finish(self):
        out = self.call("finish", self.dir)
        return out, json.loads(read(out["json"])), read(out["markdown"])

    def entry(self, data, name="alpha"):
        return next(e for e in data["scope"]["probe"]["probed"] if e["skill"] == path_of(name))


def coverage(data):
    return {c["check"]: (c["status"], c.get("reason")) for c in data["coverage"]}


class ChooseTest(unittest.TestCase):
    def test_uncommitted_skills_come_first_then_the_newest_commit(self):
        p = Probe(self, skills("a", "b", "c"))
        for name, date in (("a", "2030-01-01T00:00:00Z"), ("b", "2031-01-01T00:00:00Z")):
            p.p.write(path_of(name), BODY % (name, OPEN, LIMIT, "Changed."))
            git(p.p.root, "add", "-A")
            os.environ["GIT_COMMITTER_DATE"] = date
            self.addCleanup(os.environ.pop, "GIT_COMMITTER_DATE", None)
            git(p.p.root, "commit", "-q", "-m", name)
        self.assertEqual(p.prepare()["skills"], [path_of(n) for n in "bac"])
        p.p.write(path_of("c"), BODY % ("c", OPEN, LIMIT, "Edited."))
        p.p.write(path_of("d"), BODY % ("d", OPEN, LIMIT, LAST))
        self.assertEqual(p.prepare()["skills"], [path_of(n) for n in "cdba"])

    def test_outside_git_the_newest_file_comes_first(self):
        p = Probe(self, skills("a", "b"), in_git=False)
        os.utime(p.p.path(path_of("a")), (1, 1))
        self.assertEqual(p.prepare()["skills"], [path_of("b"), path_of("a")])

    def test_ten_skills_at_most_in_batches_of_five(self):
        names = ["s%02d" % i for i in range(11)]
        p = Probe(self, skills(*names))
        self.assertEqual(len(p.out["skills"]), 10)
        self.assertEqual(p.out["unprobed"], [{"skill": path_of("s10"),
                                              "reason": probe.OVER_LIMIT}])
        self.assertEqual(p.next(), ["batch-1-writer", "batch-2-writer"])
        listed = [len(re.findall(r"^- skill-\d+: ", p.prompt(u), re.M)) for u in sorted(p.units)]
        self.assertEqual(listed, [5, 5])
        _, _, markdown = p.finish()
        self.assertIn("- %s: `%s`" % (probe.OVER_LIMIT, path_of("s10")), markdown)

    def test_names_and_paths(self):
        nested = "pkg/.claude/skills/alpha/SKILL.md"
        p = Probe(self, skills("alpha", "beta", **{nested: BODY % ("alpha", OPEN, LIMIT, LAST)}))
        self.assertEqual(p.prepare("alpha")["skills"], [path_of("alpha"), nested])
        self.assertEqual(p.out["unprobed"], [{"skill": path_of("beta"),
                                              "reason": probe.NOT_NAMED}])
        for name in (path_of("beta"), ".claude/skills/beta", p.p.path(".claude/skills/beta")):
            with self.subTest(name=name):
                self.assertEqual(p.prepare(name)["skills"], [path_of("beta")])
        self.assertEqual(p.prepare(".claude/skills/alpha", cwd=p.p.path("pkg"))["skills"], [nested])
        p.prepare("gamma", status=2)
        self.assertIn("gamma", p.stderr)

    def test_a_skill_that_is_a_link_to_settings_is_not_copied(self):
        p = Probe(self, {".claude/settings.json": "{}\n", "CLAUDE.md": "x\n"})
        os.makedirs(p.p.path(".claude/skills/alpha"))
        os.symlink("../../settings.json", p.p.path(path_of("alpha")))
        self.assertEqual(p.prepare()["unprobed"], [{"skill": path_of("alpha"),
                                                    "reason": probe.NOT_MARKDOWN}])
        self.assertEqual(os.listdir(p.dir), ["state.json"])

    def test_a_skill_behind_a_link_is_listed_as_not_probed(self):
        for in_git in (True, False):
            with self.subTest(in_git=in_git):
                p = Probe(self, skills("alpha", **{"shared/two/SKILL.md": "x\n"}), in_git=in_git)
                os.symlink("../../shared/two", p.p.path(".claude/skills/two"))
                os.makedirs(p.p.path(".claude/skills/out"))
                os.symlink(__file__, p.p.path(path_of("out")))
                expected = {path_of("two"): probe.LINKED,
                            path_of("out"): "it resolves outside the root"}
                out = p.prepare()
                self.assertEqual(out["skills"], [path_of("alpha")])
                self.assertEqual({u["skill"]: u["reason"] for u in out["unprobed"]}, expected)
                out = p.prepare("two")
                self.assertEqual({u["skill"]: u["reason"] for u in out["unprobed"]},
                                 {path_of("two"): probe.LINKED, path_of("out"): probe.NOT_NAMED,
                                  path_of("alpha"): probe.NOT_NAMED})

    def test_a_linked_skills_directory_hides_no_skill(self):
        for link, target in ((".claude/skills", "../shared"), (".claude", "shared")):
            for in_git in (True, False):
                with self.subTest(link=link, in_git=in_git):
                    inner = "shared/two/SKILL.md" if link != ".claude" else (
                        "shared/skills/two/SKILL.md")
                    p = Probe(self, {"CLAUDE.md": "x\n", inner: "x\n"}, in_git=in_git)
                    os.makedirs(os.path.dirname(p.p.path(link)), exist_ok=True)
                    os.symlink(target, p.p.path(link))
                    out = p.prepare()
                    listed = out["skills"] + [u["skill"] for u in out["unprobed"]]
                    self.assertEqual(listed, [path_of("two")])
                    if out["unprobed"]:
                        _, data, _ = p.finish()
                        self.assertEqual(coverage(data)["C16"], ("skipped", probe.NONE_USABLE))

    def test_a_skills_path_that_is_a_file_is_no_error(self):
        p = Probe(self, {"CLAUDE.md": "x\n", ".claude/skills": "x\n"}, in_git=False)
        self.assertEqual((p.out["skills"], p.out["unprobed"]), ([], []))


class StageTest(unittest.TestCase):
    def setUp(self):
        self.a = Probe(self, dict(skills("alpha"), **{"CLAUDE.md": "Notes go in notes.md.\n",
                                                      ".mcp.json": "{}\n"}))

    def test_one_batch_from_the_writer_to_an_empty_list(self):
        before = snapshot(self.a.p.root)
        self.a.prepare()
        self.assertEqual(self.a.next(), ["batch-1-writer"])
        self.assertEqual(self.a.next(), ["batch-1-writer"])
        self.a.reply("batch-1-writer", written("skill-1"))
        self.assertEqual(self.a.next(), ["batch-1-reader-%d" % n for n in (1, 2, 3)])
        self.a.reply("batch-1-reader-2", {"answers": [answer()]})
        self.assertEqual(self.a.next(), ["batch-1-reader-1", "batch-1-reader-3"])
        for unit in self.a.units:
            self.a.reply(unit, {"answers": [answer(action="Ask where.")]})
        self.assertEqual(self.a.next(), ["batch-1-comparer"])
        self.a.reply("batch-1-comparer", {"scenarios": [judged()]})
        self.assertEqual(self.a.next(), [])
        self.a.finish()
        self.assertEqual(snapshot(self.a.p.root, (".git", "harness-keeper")), before)

    def test_a_reader_learns_neither_the_check_nor_the_lines_nor_a_project_path(self):
        self.a.write_scenarios(written("skill-1"))
        self.a.next()
        prompt = self.a.prompt("batch-1-reader-1")
        self.assertIn("The user has a note.", prompt)
        for hidden in ("C16", OPEN, self.a.p.root, "readers"):
            self.assertNotIn(hidden, prompt)
        for unit in self.a.units.values():
            self.assertNotIn("reader", unit["prompt"])

    def test_the_comparer_may_read_markdown_but_no_settings(self):
        self.a.write_scenarios(written("skill-1"))
        self.a.answer_all()
        self.a.next()
        prompt = self.a.prompt("batch-1-comparer")
        self.assertIn(self.a.p.path("CLAUDE.md"), prompt)
        self.assertNotIn(".mcp.json", prompt)
        self.assertNotIn(self.a.p.path(path_of("alpha")), prompt)

    def test_the_comparer_gets_no_file_only_this_checkout_has(self):
        a = self.a
        for rel, text in {".gitignore": ".claude/harness-keeper/\n/CLAUDE.local.md\nmine.md\n",
                          "CLAUDE.md": "@mine.md\n", "mine.md": "Notes go in notes.md.\n",
                          "docs/CLAUDE.md": "Docs.\n", "docs/CLAUDE.local.md": "Mine.\n",
                          "CLAUDE.local.md": "Notes go in notes.md.\n",
                          "AGENTS.md": "Not committed yet.\n"}.items():
            a.p.write(rel, text)
        a.prepare()
        a.write_scenarios(written("skill-1"))
        a.answer_all()
        a.next()
        prompt = a.prompt("batch-1-comparer")
        self.assertEqual({rel: a.p.path(rel) in prompt for rel in (
            "CLAUDE.md", "docs/CLAUDE.md", "AGENTS.md", "mine.md", "CLAUDE.local.md",
            "docs/CLAUDE.local.md")},
            {"CLAUDE.md": True, "docs/CLAUDE.md": True, "AGENTS.md": True, "mine.md": False,
             "CLAUDE.local.md": False, "docs/CLAUDE.local.md": False})

    def test_an_import_git_lists_under_another_path_settles_unless_it_is_ignored(self):
        shared = {"shared/rules.md": True, "sub/notes.md": True, "own/mine.md": False,
                  "sub/private.md": False, "local.md": False, "tracked.md": False,
                  "claude.LOCAL.md": False}
        a = self.a
        a.p.write("sub/.gitignore", "private.md\n")
        for rel in ("docs/rules.md", "sub/notes.md", "sub/private.md", "private/mine.md",
                    "CLAUDE.local.md"):
            a.p.write(rel, "Notes.\n")
        a.p.write(".gitignore", ".claude/harness-keeper/\nprivate/\nlocal.md\n")
        for link, target in (("shared", "docs"), ("own", "private"), ("local.md", "docs/rules.md"),
                             ("tracked.md", "private/mine.md")):
            os.symlink(target, a.p.path(link))
        if not os.path.exists(a.p.path("claude.LOCAL.md")):
            a.p.write("claude.LOCAL.md", "Notes.\n")
        a.p.write("CLAUDE.md", "".join("@%s\n" % rel for rel in shared))
        git(a.p.path("sub"), "init", "-q")
        git(a.p.root, "update-index", "--add", "--cacheinfo", "160000,%s,sub" % ("1" * 40))
        git(a.p.root, "add", "tracked.md")
        a.prepare()
        a.write_scenarios(written("skill-1"))
        a.answer_all()
        a.next()
        prompt = a.prompt("batch-1-comparer")
        self.assertEqual({rel: a.p.path(rel) in prompt for rel in shared}, shared)

    def test_outside_git_the_comparer_gets_no_local_file(self):
        a = Probe(self, dict(skills("alpha"), **{"CLAUDE.md": "Notes.\n",
                                                 "CLAUDE.local.md": "Mine.\n"}), in_git=False)
        a.write_scenarios(written("skill-1"))
        a.answer_all()
        a.next()
        prompt = a.prompt("batch-1-comparer")
        self.assertIn(a.p.path("CLAUDE.md"), prompt)
        self.assertNotIn("CLAUDE.local.md", prompt)

    def test_a_complete_second_set_of_scenarios_replaces_a_partial_first(self):
        self.a.write_scenarios(written("skill-1", scenarios=[
            scenario(), scenario(lines="Not in the skill.")]))
        self.a.next()
        self.a.reply("batch-1-writer-again", written("skill-1", scenarios=[
            scenario(situation="One."), scenario(situation="Two.")]))
        self.a.next()
        prompt = self.a.prompt("batch-1-reader-1")
        self.assertEqual([s in prompt for s in ("The user has a note.", "One.", "Two.")],
                         [False, True, True])

    def test_a_corrected_boundary_replaces_an_invented_one(self):
        self.a.write_scenarios(written("skill-1", boundary="Not in the skill.", scenarios=[
            scenario(), scenario("C17", "A big change.", LIMIT)]))
        self.a.next()
        self.a.reply("batch-1-writer-again", written("skill-1"))
        self.a.next()
        self.assertNotIn("A big change.", self.a.prompt("batch-1-reader-1"))

    def test_text_that_is_no_valid_unicode_is_sent_back(self):
        half = "\ud83d"
        self.a.write_scenarios(written("skill-1", scenarios=[scenario(situation=half)]))
        self.assertEqual(self.a.next(), ["batch-1-writer-again"])
        self.a.reply("batch-1-writer-again", written("skill-1"))
        self.a.answer_all()
        self.a.compare(judged(findings=[point(), point(half, [LAST]),
                                        dict(point("Evidence", [LAST]), evidence=half),
                                        dict(point("Detail", [LAST]), suggestion={
                                            "action": "rewrite", "detail": half})]))
        self.assertEqual(self.a.next(), ["batch-1-comparer-again"])
        self.a.reply("batch-1-comparer-again", {})
        out, data, _ = self.a.finish()
        self.assertEqual((len(data["findings"]), out["dropped"]), (1, 3))

    def test_an_unfinished_run_says_so(self):
        self.a.next()
        _, data, _ = self.a.finish()
        self.assertEqual(data["scope"]["probe"]["unprobed"],
                         [{"skill": path_of("alpha"), "reason": probe.NOT_FINISHED}])
        self.assertEqual(coverage(data)["C16"], ("skipped", probe.NOT_FINISHED))

    def test_an_unfinished_run_keeps_the_reason_of_a_skill_that_failed(self):
        a = Probe(self, skills("alpha", "beta"))
        keys = {rel: "skill-%d" % n for n, rel in enumerate(a.out["skills"], 1)}
        for _ in range(2):
            a.next()
            a.reply(next(iter(a.units)), written(keys[path_of("beta")]))
        a.next()
        _, data, _ = a.finish()
        self.assertEqual({u["skill"]: u["reason"] for u in data["scope"]["probe"]["unprobed"]},
                         {path_of("alpha"): probe.NO_SCENARIOS,
                          path_of("beta"): probe.NOT_FINISHED})

    def test_a_bad_reply_is_sent_back_once(self):
        self.a.next()
        self.a.reply("batch-1-writer", {})
        self.assertEqual(self.a.next(), ["batch-1-writer-again"])
        self.assertIn("## Problems to fix", self.a.prompt("batch-1-writer-again"))
        self.a.reply("batch-1-writer-again", "not json")
        self.assertEqual(self.a.next(), [])
        _, data, _ = self.a.finish()
        self.assertEqual(data["scope"]["probe"]["unprobed"],
                         [{"skill": path_of("alpha"), "reason": probe.NO_SCENARIOS}])
        self.assertEqual(coverage(data)["C16"], ("skipped", "the replies could not be used"))


class ScenarioRulesTest(unittest.TestCase):
    TEXTS = {"skill-1": "\n".join((OPEN, LIMIT, LAST))}

    def check(self, *scenarios, boundary=None):
        return probe.check_scenarios(written("skill-1", scenarios=list(scenarios),
                                             boundary=boundary), self.TEXTS)

    def test_an_answer_outside_the_format_is_refused(self):
        for bad in ({"actions": ["One."] * 4}, {"actions": [""]}, {"stops_at": None},
                    {"stops_at": ""}):
            with self.subTest(bad=bad):
                out, problems = probe.check_answers({"answers": [answer(**bad)]},
                                                    {"scenario-1": OPEN})
                self.assertEqual((out, len(problems)), ({}, 1))
        out, problems = probe.check_answers({"answers": [answer(actions=["One."] * 3)]},
                                            {"scenario-1": OPEN})
        self.assertEqual((list(out), problems), (["scenario-1"], []))

    def test_the_limits(self):
        c16, c17 = scenario(), scenario("C17", lines=LIMIT)
        for given, boundary, usable in [
                ([c16], None, True), ([c16] * 3, None, True), ([c16, c17], LIMIT, True),
                ([c16] * 4, None, False), ([c17], LIMIT, False), ([c16], LIMIT, False),
                ([c16, c17], None, False), ([c16, c17, c17], LIMIT, False)]:
            with self.subTest(count=len(given), boundary=boundary):
                out, problems = self.check(*given, boundary=boundary)
                self.assertEqual((bool(out), not problems), (usable, usable))

    def test_a_scenario_with_a_wrong_quote_is_left_out_alone(self):
        out, problems = self.check(scenario(), scenario(lines="Not in the skill."))
        self.assertEqual(len(out["skill-1"]["scenarios"]), 1)
        self.assertEqual(len(problems), 1)
        out, _ = self.check(scenario(situation="x" * 1001))
        self.assertEqual(out, {})

    def test_an_item_given_twice_is_left_out(self):
        reply = written("skill-1", "skill-1", scenarios=[scenario()])
        self.assertEqual(probe.check_scenarios(reply, self.TEXTS),
                         ({}, ["skill-1: given twice; keep one"]))


class JudgeTest(unittest.TestCase):
    def setUp(self):
        self.a = Probe(self, skills("alpha"))

    def to_comparer(self, *scenarios, boundary=None):
        given = list(scenarios) or [scenario()]
        self.a.write_scenarios(written("skill-1", scenarios=given, boundary=boundary))
        self.a.answer_all(*[answer("scenario-%d" % n) for n in range(1, len(given) + 1)])

    def test_a_finding_carries_its_scenario_answers_and_place(self):
        self.to_comparer(scenario(), scenario("C17", "A big change.", LIMIT), boundary=LIMIT)
        self.a.compare(judged(), judged("scenario-2", "agree"))
        out, data, markdown = self.a.finish()
        f, = data["findings"]
        self.assertEqual((f["check"], f["source"], f["severity"], f["kind"]),
                         ("C16", "probe", "warning", "defect"))
        self.assertEqual(f["locations"], [{"file": path_of("alpha"), "line": 6, "quote": OPEN}])
        self.assertEqual(f["probe"], {"scenario": "The user has a note.",
                                      "answers": ["Write notes.md. Stops: Done."] * 3})
        self.assertIsNotNone(f["origin"])
        self.assertEqual(coverage(data), {"C16": ("ran", None), "C17": ("ran", None)})
        self.assertEqual((out["dropped"], out["changed_files"]), (0, []))
        for text in ("- Scenario: The user has a note.",
                     "- Reader 3: Write notes.md. Stops: Done."):
            self.assertIn(text, markdown[markdown.index("## Findings"):])
        shown = markdown[markdown.index("Ran: C16, C17"):]
        for text in ("- `%s`: %s" % (path_of("alpha"), f["id"]), "- C16, finding, tests: " + OPEN,
                     "- C17, agree, tests: " + LIMIT):
            self.assertIn(text, shown[:shown.index("## Findings")])

    def test_a_boundary_finding_quotes_the_line_that_states_it(self):
        self.to_comparer(scenario(), scenario("C17", "A big change.", LIMIT), boundary=LIMIT)
        self.a.compare(judged(outcome="agree"),
                       judged("scenario-2", findings=[point("What is large", [LIMIT])]))
        _, data, markdown = self.a.finish()
        f, = data["findings"]
        self.assertEqual((f["check"], f["locations"], f["probe"]["scenario"]),
                         ("C17", [{"file": path_of("alpha"), "line": 7, "quote": LIMIT}],
                          "A big change."))
        self.assertIn("- C17, finding, tests: " + LIMIT, markdown)

    def test_each_reader_keeps_its_own_answer(self):
        self.a.write_scenarios(written("skill-1"))
        self.a.next()
        for n, action in enumerate(("Write a.md.", "Write b.md.", "Ask where."), 1):
            self.a.reply("batch-1-reader-%d" % n, {"answers": [answer(action=action)]})
        self.a.compare(judged())
        _, data, markdown = self.a.finish()
        self.assertEqual(data["findings"][0]["probe"]["answers"],
                         ["Write a.md. Stops: Done.", "Write b.md. Stops: Done.",
                          "Ask where. Stops: Done."])
        for text in ("- Reader 1: Write a.md.", "- Reader 2: Write b.md.",
                     "- Reader 3: Ask where."):
            self.assertIn(text, markdown)

    def test_a_skill_the_readers_failed_on_is_not_probed(self):
        self.to_comparer()
        self.a.reply("batch-1-reader-3", {})
        self.assertEqual(self.a.next(), ["batch-1-reader-3-again"])
        self.a.reply("batch-1-reader-3-again", {})
        self.assertEqual(self.a.next(), [])
        out, data, _ = self.a.finish()
        self.assertEqual(out["unprobed"], [{"skill": path_of("alpha"),
                                            "reason": probe.NO_ANSWERS}])
        self.assertEqual(coverage(data)["C16"], ("skipped", "the replies could not be used"))

    def test_a_quoted_line_with_a_token_keeps_its_place(self):
        token = "ghp_" + "a" * 20
        self.a = Probe(self, {path_of("alpha"): BODY % ("alpha", OPEN + " " + token, LIMIT, LAST)})
        self.to_comparer()
        self.a.compare(judged(findings=[point(quotes=[OPEN + " " + token])]))
        _, data, markdown = self.a.finish()
        f, = data["findings"]
        self.assertEqual(f["locations"][0]["line"], 6)
        self.assertIsNotNone(f["origin"])
        self.assertNotIn(token, json.dumps(data) + markdown)

    def test_agreement_reads_no_ambiguity_found(self):
        self.to_comparer(scenario(), scenario(situation="Another."))
        self.a.compare(judged(outcome="agree"), judged("scenario-2", "dismissed", dismissed=[
            {"point": "The date", "reason": "Not given."}]))
        _, data, markdown = self.a.finish()
        self.assertEqual(data["findings"], [])
        self.assertIn("no ambiguity found in 2 scenarios\n", markdown)
        self.assertIn("dismissed: The date (Not given.)", markdown)
        self.assertEqual(coverage(data)["C17"], ("skipped", "no skill states a boundary"))

    def test_what_the_comparer_did_not_judge_never_reads_as_agreement(self):
        wrong = judged(findings=[point(quotes=["Not in the skill."])])
        short = judged(findings=[point(quotes=["Put"])])
        for name, reply in {"failed": {}, "left out": {"scenarios": []},
                            "wrong quote": {"scenarios": [wrong]},
                            "short quote": {"scenarios": [short]},
                            "agrees with a finding": {"scenarios": [
                                dict(judged(), outcome="agree")]}}.items():
            with self.subTest(name=name):
                self.a.prepare()
                self.to_comparer()
                self.a.next()
                self.a.reply("batch-1-comparer", reply)
                self.assertEqual(self.a.next(), ["batch-1-comparer-again"])
                self.a.reply("batch-1-comparer-again", reply)
                self.assertEqual(self.a.next(), [])
                out, data, markdown = self.a.finish()
                self.assertEqual(out["unprobed"], [{"skill": path_of("alpha"),
                                                    "reason": probe.NO_OUTCOME}])
                self.assertNotIn("no ambiguity found", markdown)
                self.assertEqual(coverage(data)["C16"][0], "skipped")
                self.assertEqual(out["dropped"], 1 if name.endswith("quote") else 0)

    def test_a_finding_taken_back_after_the_resend_is_no_agreement(self):
        self.to_comparer()
        self.a.compare(judged(findings=[point(quotes=["Not in the skill."])]))
        self.a.next()
        self.a.reply("batch-1-comparer-again", {"scenarios": [judged(outcome="agree")]})
        out, _, markdown = self.a.finish()
        self.assertEqual(out["unprobed"], [{"skill": path_of("alpha"),
                                            "reason": probe.NO_OUTCOME}])
        self.assertEqual(out["dropped"], 1)
        self.assertNotIn("no ambiguity found", markdown)

    def test_a_scenario_the_writer_got_wrong_is_named_as_not_judged(self):
        given = written("skill-1", boundary=LIMIT, scenarios=[
            scenario(), scenario("C17", lines="Not in the skill.")])
        self.a.write_scenarios(given)
        self.a.next()
        self.a.reply("batch-1-writer-again", given)
        self.a.answer_all()
        self.a.compare(judged(outcome="agree"))
        _, data, markdown = self.a.finish()
        self.assertIn("no ambiguity found in 1 scenario; 1 not judged", markdown)
        self.assertEqual([(s["check"], s["outcome"]) for s in self.a.entry(data)["scenarios"]],
                         [("C16", "agree"), ("C17", None)])

    def test_a_scenario_left_out_is_named_beside_a_judged_one(self):
        self.to_comparer(scenario(), scenario("C17", "A big change.", LIMIT), boundary=LIMIT)
        self.a.compare(judged(outcome="agree"))
        self.a.next()
        self.a.reply("batch-1-comparer-again", {})
        _, data, markdown = self.a.finish()
        self.assertEqual([s["outcome"] for s in self.a.entry(data)["scenarios"]], ["agree", None])
        self.assertIn("no ambiguity found in 1 scenario; 1 not judged", markdown)
        self.assertEqual(coverage(data), {"C16": ("ran", None),
                                          "C17": ("skipped", "the replies could not be used")})

    def test_a_valid_finding_survives_an_invalid_one_and_the_second_reply(self):
        self.to_comparer()
        self.a.compare(judged(findings=[point(), point("Bad", ["Not in the skill."])]))
        self.a.next()
        self.a.reply("batch-1-comparer-again",
                     {"scenarios": [judged(findings=[point("The end", [LAST])])]})
        out, data, _ = self.a.finish()
        self.assertEqual({f["title"] for f in data["findings"]},
                         {"Where the note goes", "The end"})
        self.assertEqual(out["dropped"], 0)

    def test_the_same_lines_in_two_scenarios_give_one_finding(self):
        self.to_comparer(scenario(), scenario(situation="Another."))
        self.a.compare(judged(), judged("scenario-2", findings=[point("Another title")]))
        out, data, _ = self.a.finish()
        self.assertEqual([f["title"] for f in data["findings"]], ["Where the note goes"])
        self.assertEqual(out["dropped"], 1)
        fid = data["findings"][0]["id"]
        self.assertEqual([s["findings"] for s in self.a.entry(data)["scenarios"]], [[fid], [fid]])

    def test_a_skill_changed_during_the_run_is_not_probed(self):
        self.to_comparer()
        self.a.p.write(path_of("alpha"), "Something else.\n")
        self.a.compare(judged())
        out, data, _ = self.a.finish()
        self.assertEqual(data["findings"], [])
        self.assertEqual(out["changed_files"], [path_of("alpha")])
        self.assertEqual(out["unprobed"], [{"skill": path_of("alpha"), "reason": probe.CHANGED}])
        self.assertEqual(coverage(data)["C16"], ("skipped", "the skills changed during the run"))

    def test_an_answer_one_reader_never_gave_leaves_only_its_scenario_out(self):
        self.a.write_scenarios(written("skill-1", scenarios=[scenario(), scenario(
            situation="Another.")]))
        self.a.next()
        both = {"answers": [answer(), answer("scenario-2")]}
        self.a.reply("batch-1-reader-1", both)
        self.a.reply("batch-1-reader-2", both)
        self.a.reply("batch-1-reader-3", {"answers": [answer(), answer("scenario-2", actions=[])]})
        self.assertEqual(self.a.next(), ["batch-1-reader-3-again"])
        self.a.reply("batch-1-reader-3-again", {})
        self.a.next()
        self.assertNotIn("scenario-2", self.a.prompt("batch-1-comparer").split("## Scenarios")[1])
        self.a.reply("batch-1-comparer", {"scenarios": [judged(outcome="agree")]})
        _, data, markdown = self.a.finish()
        self.assertEqual([s["outcome"] for s in self.a.entry(data)["scenarios"]], ["agree", None])
        self.assertIn("no ambiguity found in 1 scenario; 1 not judged", markdown)

    def test_the_report_counts_the_assumptions_the_comparer_did_not_see(self):
        self.a.write_scenarios(written("skill-1"))
        good = {"line": OPEN, "chose": "notes.md", "other": "README.md"}
        self.a.answer_all(answer(assumed=[good, dict(good, line="- " + OPEN),
                                          dict(good, chose=""), dict(good, other="")]))
        self.a.next()
        shown = self.a.prompt("batch-1-comparer").split("## Scenarios")[1]
        self.assertEqual((shown.count("README.md"), "left_out" in shown), (3, False))
        self.a.compare(judged(outcome="agree"))
        _, data, markdown = self.a.finish()
        self.assertEqual([s["left_out"] for s in self.a.entry(data)["scenarios"]], [9])
        self.assertIn("no ambiguity found in 1 scenario; 9 assumptions left out", markdown)

    def test_an_assumption_that_quotes_no_line_is_left_out(self):
        kept = {"line": OPEN, "chose": "notes.md", "other": "README.md"}
        out, problems = probe.check_answers(
            {"answers": [answer(assumed=[kept, dict(kept, line="Not in the skill.")])]},
            {"scenario-1": OPEN})
        self.assertEqual((out["scenario-1"]["assumed"], problems), ([kept], []))


class EmptyTest(unittest.TestCase):
    def test_without_skills_a_report_is_still_written(self):
        p = Probe(self, {"CLAUDE.md": "x\n"})
        self.assertEqual(p.next(), [])
        _, data, _ = p.finish()
        self.assertEqual(coverage(data), {"C16": ("skipped", "no skills"),
                                          "C17": ("skipped", "no skills")})

    def test_usage_errors(self):
        p = Probe(self, {"CLAUDE.md": "x\n"})
        p.call("prepare", "relative", status=2)
        p.call("next", p.work.name, status=2)
        p.call("check", p.dir, status=2)


class FixtureTest(unittest.TestCase):
    def test_score_names_the_planted_defects_a_report_lacks(self):
        with tempfile.TemporaryDirectory() as base:
            root = os.path.join(base, "fixture")
            probe_fixture.materialize(root)
            for check, rel in probe_fixture.PLANTED:
                self.assertTrue(os.path.isfile(os.path.join(root, rel)))
        found = [{"check": check, "locations": [{"file": rel}]}
                 for check, rel in probe_fixture.PLANTED]
        absent = [{"check": check, "file": rel} for check, rel in probe_fixture.PLANTED]
        for given, expected in ((found, []), (found[:1], absent[1:]), (found[1:], absent[:1])):
            with self.subTest(expected=expected):
                self.assertEqual(probe_fixture.missing({"findings": given}), expected)


if __name__ == "__main__":
    unittest.main()
