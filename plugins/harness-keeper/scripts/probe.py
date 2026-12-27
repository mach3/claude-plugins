#!/usr/bin/env python3
"""The deterministic phases of /harness-keeper:probe.

usage:
  probe.py prepare DIR [SKILL...]
      Choose up to 10 SKILL.md files of the project layer of the current directory's git
      toplevel (or of the current directory outside git), only among the named ones when there
      are names (a skill's directory name, or a path), and copy them into a new run directory
      DIR/probe-<random>.
      Prints {"run", "skills", "unprobed": [{"skill", "reason"}]}.
  probe.py next RUN
      Read the replies so far and print the probers to launch now:
      {"units": [{"unit", "prompt", "result"}]}. An empty list means that nothing is left.
      The stage comes from the reply files alone, so it can be run again at any time.
  probe.py finish RUN
      Write one report under .claude/harness-keeper/reports/ and print {"json", "markdown",
      "counts", "dropped", "unprobed", "changed_files"}.

Exit codes: prepare and next exit 0, or 2 when they could not run. finish exits 0 when the
report shows no error finding, 1 when it shows one, and 2 when no report was written.

A batch is up to 5 skills: one prober writes scenarios, three answer them, one compares the
answers. A reply with problems is sent back once. This script writes only inside the run
directory and the report; the only external program is git, for read-only calls.
"""
import sys

# The plugin's hook allows `python3 <script>` only, so -B cannot be passed; without this,
# importing the checks writes __pycache__ into the installed plugin.
sys.dont_write_bytecode = True

import copy  # noqa: E402
import glob  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import tempfile  # noqa: E402

import inspection  # noqa: E402
import report  # noqa: E402
from inspection import UsageError  # noqa: E402
from lint import fail, project_root  # noqa: E402
from lint_checks.harness import SKILL, Harness, git, inside  # noqa: E402

PROMPTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_prompts.md")
CHECKS = ("C16", "C17")
AGENT = "harness-keeper:prober"
MAX_SKILLS = 10
BATCH_SKILLS = 5
MAX_SCENARIOS = 3
MAX_ACTIONS = 3
OUTCOMES = ("finding", "agree", "dismissed")
OVER_LIMIT = "over the limit of %d skills per run" % MAX_SKILLS
NOT_NAMED = "not named for this run"
LINKED = "it is in a directory reached through a symbolic link"
NOT_MARKDOWN = "it cannot be read as Markdown in UTF-8"
CHANGED = "changed during the run"
NO_SCENARIOS = "the scenario writer gave no usable scenario"
NO_ANSWERS = "no scenario got a usable answer from all three readers"
NO_OUTCOME = "the comparer gave no usable outcome"
NOT_FINISHED = "the run was not finished"
NONE_USABLE = "no skill could be probed"
NO_LINES = "no usable scenario"
LINK = re.compile(r"(?:^|/)\.claude(/skills(/[^/]+)?)?$")


def markdown_files(harness):
    """A .md file can be a symlink to a settings file, which can hold a secret."""
    return [rel for rel in harness.md_files()
            if os.path.realpath(harness.abs(rel)).lower().endswith(".md")]


def _ignored(harness, rel):
    """Asks in each path's own directory: git refuses a path beyond a symlink or in a submodule."""
    parts = rel.split("/")
    steps = [harness.abs("/".join(parts[:n])) for n in range(1, len(parts) + 1)]
    for path in [p for p in steps if os.path.islink(p)] + [os.path.realpath(steps[-1])]:
        result = git(os.path.dirname(path), "check-ignore", "-q", "--", os.path.basename(path))
        if result is not None and result.returncode == 0:
            return True
    return False


def settling_files(harness, rels):
    """Those of the Markdown files rels that can settle a point. CLAUDE.local.md and files git
    ignores cannot: nobody else who uses the skill has them."""
    listed = set(harness.candidates() if harness.in_git else rels)
    return [rel for rel in rels if rel.split("/")[-1].lower() != "claude.local.md"
            and (rel in listed and not os.path.islink(harness.abs(rel))
                 or not _ignored(harness, rel))]


def snapshot(harness, rel, target):
    """Copy the skill to target; the digest and the copy come from one read."""
    with open(harness.abs(rel), "rb") as f:
        data = f.read()
    with open(target, "wb") as f:
        f.write(data)
    return hashlib.sha256(data).hexdigest()


def skill_text(path):
    with open(path, encoding="utf-8", newline="") as f:
        return inspection.lf(f.read())


def _out_of_reach(harness):
    out = {s["path"]: s["reason"] for s in harness.skipped if SKILL.search(s["path"])}
    names = harness.candidates()
    if not harness.in_git:
        names += [".claude", ".claude/skills"]
        names += map(harness.rel, glob.glob(os.path.join(
            glob.escape(harness.abs(".claude/skills")), "*")))
    for rel in names:
        m = LINK.search(rel)
        if not m or not os.path.islink(harness.abs(rel)):
            continue
        below = "SKILL.md" if m.group(2) else "*/SKILL.md" if m.group(1) else "skills/*/SKILL.md"
        for path in glob.glob(os.path.join(glob.escape(harness.abs(rel)), below)):
            if report.is_utf8(path) and harness.rel(path) not in harness.files:
                out[harness.rel(path)] = LINKED
    return out


def _by_recency(harness, skills):
    if not harness.in_git:
        return sorted(skills, key=lambda rel: (-os.path.getmtime(harness.abs(rel)), rel))
    if not skills:
        return []
    changed = inspection.git_lines(harness.root, "diff", "--name-only", "HEAD", "--", *skills)
    committed, stamp = {}, 0
    for line in inspection.git_lines(harness.root, "log", "--no-renames", "--format=%x1f%ct",
                                     "--name-only", "--", *skills) or []:
        if line.startswith("\x1f"):
            stamp = int(line[1:])
        elif line:
            committed[line] = max(stamp, committed.get(line, 0))
    tracked = set(inspection.git_lines(harness.root, "ls-files", "--cached", "--", *skills) or [])

    def key(rel):
        uncommitted = changed is None or rel in changed or rel not in tracked
        return not uncommitted, -committed.get(rel, 0), rel

    return sorted(skills, key=key)


def _named(harness, skills, names, cwd):
    chosen = []
    bases = (os.path.realpath(cwd or os.getcwd()), harness.root)
    for name in names:
        found = [rel for rel in skills if SKILL.search(rel).group(1) == name]
        for base in bases:
            if found:
                break
            path = os.path.normpath(os.path.join(base, name))
            if not inside(path, harness.root):
                path = os.path.realpath(path)
            target = harness.rel(path)
            found = [rel for rel in skills if target in (rel, os.path.dirname(rel))]
        if not found:
            raise UsageError("no skill of this project is named %s; there are: %s"
                             % (name, ", ".join(skills) or "none"))
        chosen += [rel for rel in found if rel not in chosen]
    return chosen


def prepare(parent, names=(), cwd=None):
    try:
        root, in_git = project_root(cwd)
        harness = Harness(root, in_git)
    except ValueError as e:
        raise UsageError("%s; probe reads a project layer only" % e)
    except OSError as e:
        raise UsageError("cannot read the project layer: %s" % e)
    markdown = markdown_files(harness)
    every = [rel for rel in harness.files if SKILL.search(rel)]
    linked = _out_of_reach(harness)
    known = every + sorted(linked)
    chosen = (_named(harness, known, names, cwd) if names else
              _by_recency(harness, every) + sorted(linked))
    unprobed = [{"skill": rel, "reason": linked.get(rel, NOT_MARKDOWN)} for rel in chosen
                if rel not in markdown]
    usable = [rel for rel in chosen if rel in markdown]
    unprobed += [{"skill": rel, "reason": OVER_LIMIT} for rel in usable[MAX_SKILLS:]]
    unprobed += [{"skill": rel, "reason": NOT_NAMED} for rel in known if rel not in chosen]
    os.makedirs(parent, exist_ok=True)
    run = tempfile.mkdtemp(prefix="probe-", dir=parent)
    skills = []
    for n, rel in enumerate(usable[:MAX_SKILLS], 1):
        name = "skill-%d.md" % n
        skills.append({"key": "skill-%d" % n, "file": rel, "copy": name,
                       "sha256": snapshot(harness, rel, os.path.join(run, name))})
    report.write_whole(os.path.join(run, inspection.STATE), json.dumps({
        "root": root, "in_git": in_git, "skills": skills, "unprobed": unprobed,
        "markdown": settling_files(harness, markdown)}, ensure_ascii=False))
    return {"run": run, "skills": [s["file"] for s in skills], "unprobed": unprobed}


def sections():
    return inspection.check_sections(PROMPTS_FILE)


def _json_block(value):
    return ["```json", json.dumps(value, ensure_ascii=False, indent=2), "```", ""]


def skill_list(skills):
    """skills: {key: path of the copy}."""
    return ["## Skills", ""] + ["- %s: `%s`" % item for item in skills.items()] + [""]


def other_files(root, rels):
    return (["## Other Markdown files", "",
             "Read one when it could settle a point: it is a harness file of the same project.", ""]
            + (["- `%s`" % os.path.join(root, *rel.split("/")) for rel in rels] or ["None."])
            + [""])


def _task(role, points=False, checks=False):
    text = sections()
    lines = ["# Task", "", text[role], ""]
    if points:
        lines += ["## Points", "", text["Points"], ""]
    if checks:
        lines += ["## Checks", ""] + ["- `%s`: %s" % (c, text[c]) for c in CHECKS] + [""]
    return lines + ["## Limits", "", text["Limits"], ""]


def reader_prompt(scenarios, skills):
    """scenarios: [{"id", "skill", "situation"}]."""
    lines = _task("Reader") + skill_list(skills) + ["## Scenarios", ""]
    return "\n".join(lines + _json_block([
        {"scenario": s["id"], "skill": s["skill"], "situation": s["situation"]}
        for s in scenarios]))


def _writer_prompt(skills):
    return "\n".join(_task("Writer", checks=True) + skill_list(skills))


def _compared(answers):
    return [{k: a[k] for k in ("actions", "stops_at", "assumed", "missing")} for a in answers]


def left_out(answers):
    """How many assumptions the readers gave that the comparer does not see."""
    return sum(a["left_out"] for a in answers)


def _comparer_prompt(scenarios, answers, skills, root, others):
    lines = _task("Comparer", points=True, checks=True) + skill_list(skills)
    lines += other_files(root, others) + ["## Scenarios", ""]
    return "\n".join(lines + _json_block([
        {"scenario": s["id"], "skill": s["skill"], "check": s["check"],
         "situation": s["situation"], "lines": s["lines"],
         "answers": _compared(answers[s["id"]])}
        for s in scenarios]))


def judge_prompt(findings, copies, root, others):
    """The comparer's task when findings are judged again after a fix."""
    lines = _task("Judge", points=True) + ["## Skills", ""]
    lines += ["- `%s`" % path for path in copies] + [""]
    lines += other_files(root, others) + ["## Findings", ""]
    return "\n".join(lines + _json_block(
        [dict(f, answers=_compared(f["answers"])) for f in findings]))


def _items(reply, key, name, expected, problems):
    raw = reply.get(key) if isinstance(reply, dict) else None
    if not isinstance(raw, list):
        problems.append("the reply must be a JSON object with a list under %r" % key)
        return {}
    out, twice = {}, set()
    for item in raw:
        value = item.get(name) if isinstance(item, dict) else None
        if not isinstance(value, str) or value not in expected:
            problems.append("%s: every item names one of %s under %r"
                            % (key, ", ".join(expected), name))
        elif value in out:
            twice.add(value)
        else:
            out[value] = item
    for value in sorted(twice):
        problems.append("%s: given twice; keep one" % value)
        del out[value]
    problems += ["%s: missing from the reply" % value for value in expected
                 if value not in out and value not in twice]
    return out


def _verbatim(value, text):
    return report.is_text(value) and inspection.lf(value) in text


def check_scenarios(reply, texts):
    """({skill key: {"boundary", "complete", "rejected", "scenarios"}}, problems); rejected holds
    the check of each scenario that was left out."""
    problems, out = [], {}
    for key, item in _items(reply, "skills", "skill", list(texts), problems).items():
        found, scenarios = [], []
        boundary, raw = item.get("boundary"), item.get("scenarios")
        if boundary is not None and not _verbatim(boundary, texts[key]):
            found.append("%s.boundary: must be null, or a line copied exactly from the skill" % key)
        if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_SCENARIOS:
            problems += found + ["%s.scenarios: must be a list of 1 to %d scenarios"
                                 % (key, MAX_SCENARIOS)]
            continue
        checks = [s.get("check") if isinstance(s, dict) else None for s in raw]
        wanted = 0 if boundary is None else 1
        if checks.count("C16") < 1 or checks.count("C17") != wanted \
                or any(c not in CHECKS for c in checks):
            problems += found + ["%s.scenarios: needs at least one C16, and exactly one C17 when "
                                 "boundary is given, none otherwise" % key]
            continue
        rejected = []
        for i, s in enumerate(raw):
            where = "%s.scenarios[%d]" % (key, i)
            situation = s.get("situation")
            situation = report.one_line(situation) if isinstance(situation, str) else None
            wrong = []
            if not report.is_scenario(situation):
                wrong.append("%s.situation: must be a text of at most %d characters"
                             % (where, report.SCENARIO_MAX))
            if not _verbatim(s.get("lines"), texts[key]):
                wrong.append("%s.lines: must be copied exactly from the skill" % where)
            if not wrong:
                scenarios.append({"check": s["check"], "situation": situation,
                                  "lines": inspection.lf(s["lines"])})
            else:
                rejected.append(s["check"])
            found += wrong
        problems += found
        if scenarios:
            out[key] = {"boundary": boundary is not None, "complete": not found,
                        "rejected": rejected,
                        "scenarios": scenarios}
    return out, problems


def _texts(value):
    return isinstance(value, list) and all(map(report.is_text, value))


def check_answers(reply, texts):
    """({scenario id: answer}, problems); texts maps each scenario id to its skill's text. An
    answer's left_out counts the assumptions that quote no line of the skill or are incomplete."""
    problems, out = [], {}
    for sid, item in _items(reply, "answers", "scenario", list(texts), problems).items():
        found = []
        actions, missing = item.get("actions"), item.get("missing", [])
        assumed = item.get("assumed", [])
        if not _texts(actions) or not 1 <= len(actions) <= MAX_ACTIONS:
            found.append("%s.actions: must be a list of 1 to %d sentences" % (sid, MAX_ACTIONS))
        if not report.is_text(item.get("stops_at")):
            found.append("%s.stops_at: must be a non-empty string" % sid)
        if not _texts(missing):
            found.append("%s.missing: must be a list of strings" % sid)
        if not isinstance(assumed, list):
            found.append("%s.assumed: must be a list" % sid)
        problems += found
        if found:
            continue
        kept = [{k: a[k] for k in ("line", "chose", "other")} for a in assumed
                if isinstance(a, dict) and _verbatim(a.get("line"), texts[sid])
                and report.is_text(a.get("chose")) and report.is_text(a.get("other"))]
        out[sid] = {
            "actions": [report.one_line(a) for a in actions],
            "stops_at": report.one_line(item["stops_at"]),
            "assumed": kept,
            "left_out": len(assumed) - len(kept),
            "missing": [report.one_line(m) for m in missing]}
    return out, problems


def answer_text(answer):
    return "%s Stops: %s" % (" ".join(answer["actions"]), answer["stops_at"])


def _finding(where, raw, scenario, answers, files):
    if not isinstance(raw, dict):
        return None, ["%s: must be an object" % where]
    quotes = raw.get("quotes")
    if not isinstance(quotes, list) or not quotes:
        return None, ["%s.quotes: must be a non-empty list" % where]
    rel, problems = scenario["file"], []
    for j, quote in enumerate(quotes):
        problems += inspection.quote_problems("%s.quotes[%d]" % (where, j),
                                              {"file": rel, "quote": quote}, "file", files)
    if problems:
        return None, problems
    finding = {
        "check": scenario["check"], "source": "probe", "severity": "warning", "kind": "defect",
        "status": "open", "title": raw.get("title"),
        "locations": [{"file": rel, "line": None, "quote": inspection.lf(q)} for q in quotes],
        "evidence": raw.get("evidence"),
        "suggestion": inspection.reply_suggestion(raw.get("suggestion")),
        "origin": None, "derived_from": None,
        "probe": {"scenario": scenario["situation"],
                  "answers": [answer_text(a) for a in answers]}}
    problems = report.check_finding(where, report.redact_finding(copy.deepcopy(finding)))
    return (None, problems) if problems else (finding, [])


def check_outcomes(reply, scenarios, answers, files):
    """({scenario id: {"outcome", "findings", "dismissed", "invalid"}}, problems); invalid counts
    the findings that were left out."""
    problems, out = [], {}
    by_id = {s["id"]: s for s in scenarios}
    for sid, item in _items(reply, "scenarios", "scenario", list(by_id), problems).items():
        outcome = item.get("outcome")
        raw, points = item.get("findings") or [], item.get("dismissed") or []
        if outcome not in OUTCOMES:
            problems.append("%s.outcome: must be one of %s" % (sid, ", ".join(OUTCOMES)))
            continue
        if not isinstance(raw, list) or bool(raw) != (outcome == "finding"):
            problems.append("%s.findings: a finding outcome needs a list of findings, and no other "
                            "outcome has one" % sid)
            continue
        if not isinstance(points, list) or not all(
                isinstance(p, dict) and report.is_text(p.get("point"))
                and report.is_text(p.get("reason")) for p in points) \
                or (outcome == "dismissed" and not points):
            problems.append("%s.dismissed: must be a list of {point, reason}, not empty for a "
                            "dismissed outcome" % sid)
            continue
        findings, invalid = [], 0
        for i, f in enumerate(raw):
            finding, found = _finding("%s.findings[%d]" % (sid, i), f, by_id[sid], answers[sid],
                                      files)
            problems += found
            if finding:
                findings.append(finding)
            else:
                invalid += 1
        if raw and not findings:
            out[sid] = {"outcome": None, "findings": [], "dismissed": [], "invalid": invalid}
            continue
        out[sid] = {"outcome": outcome, "findings": findings, "invalid": invalid,
                    "dismissed": [{k: report.redact(report.one_line(p[k]))
                                   for k in ("point", "reason")} for p in points]}
    return out, problems


def _first_of(first, second):
    return dict(second, **first)


def _complete_of(first, second):
    out = dict(second, **first)
    out.update((k, v) for k, v in second.items() if v["complete"] and not out[k]["complete"])
    return out


def _joined(first, second):
    out = dict(second)
    for sid, a in first.items():
        b = second.get(sid)
        if b is None or not a["invalid"] or not b["findings"]:
            out[sid] = a
        elif a["outcome"]:
            known = {report.finding_id(f) for f in a["findings"]}
            out[sid] = dict(a, invalid=b["invalid"], findings=a["findings"] + [
                f for f in b["findings"] if report.finding_id(f) not in known])
    return out


def _read_reply(path):
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        return "", None
    try:
        return text, json.loads(text)
    except (ValueError, RecursionError):
        return text, None


def unit(run, name):
    """The path is all a prober is told at launch, so it must not say that it is one of several."""
    stem = os.path.join(run, "task-" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:8])
    return {"unit": name, "prompt": stem + ".prompt.md", "result": stem + ".result.json"}


def _ask(run, name, prompt, validate, join, pending):
    first = unit(run, name)
    given = _read_reply(first["result"])
    if given is None:
        pending.append((first, prompt))
        return {}
    value, problems = validate(given[1])
    if not problems:
        return value
    again = unit(run, name + "-again")
    second = _read_reply(again["result"])
    if second is None:
        lines = ["", "## Your previous reply", "", given[0].strip() or "(none)", "",
                 "## Problems to fix", "",
                 "Give the whole reply again. Correct these problems and change nothing else.", ""]
        pending.append((again, prompt + "\n".join(lines + ["- %s" % p for p in problems]) + "\n"))
        return value
    return join(value, validate(second[1])[0])


class Copies(inspection.Files):
    """The skills as every prober reads them, whatever happens to the files meanwhile."""

    def __init__(self, run, state):
        super().__init__(state["root"], state["in_git"], [s["file"] for s in state["skills"]])
        self._text = {s["file"]: skill_text(os.path.join(run, s["copy"]))
                      for s in state["skills"]}


def _batch(run, state, files, number, skills):
    pending, name = [], "batch-%d-" % number
    copies = {s["key"]: os.path.join(run, s["copy"]) for s in skills}
    texts = {s["key"]: files.text(s["file"]) for s in skills}
    by_key = {s["key"]: s["file"] for s in skills}
    written = _ask(run, name + "writer", _writer_prompt(copies),
                   lambda reply: check_scenarios(reply, texts), _complete_of, pending)
    entries, scenarios = {}, []
    for s in skills:
        entry = written.get(s["key"])
        entries[s["key"]] = {"skill": s["file"], "scenarios": [],
                             "reason": NOT_FINISHED if pending else NO_SCENARIOS,
                             "rejected": entry["rejected"] if entry else [],
                             "boundary": entry["boundary"] if entry else None}
    if not pending:
        for key, entry in written.items():
            for s in entry["scenarios"]:
                scenarios.append(dict(s, id="scenario-%d" % (len(scenarios) + 1), skill=key,
                                      file=by_key[key], outcome=None, findings=[], dismissed=[],
                                      invalid=0, left_out=0))
    if scenarios:
        prompt = reader_prompt(scenarios, copies)
        by_scenario = {s["id"]: texts[s["skill"]] for s in scenarios}
        readers = [_ask(run, "%sreader-%d" % (name, n), prompt,
                        lambda reply: check_answers(reply, by_scenario), _first_of, pending)
                   for n in range(1, report.READERS + 1)]
        answers = {s["id"]: [r[s["id"]] for r in readers] for s in scenarios
                   if all(s["id"] in r for r in readers)}
        answered = [s for s in scenarios if s["id"] in answers]
        for s in scenarios:
            entries[s["skill"]]["scenarios"].append(s)
            entries[s["skill"]]["reason"] = NOT_FINISHED if pending else NO_ANSWERS
        if answered and not pending:
            others = [rel for rel in state["markdown"] if rel not in by_key.values()]
            outcomes = _ask(run, name + "comparer",
                            _comparer_prompt(answered, answers, copies, state["root"], others),
                            lambda reply: check_outcomes(reply, answered, answers, files),
                            _joined, pending)
            for s in answered:
                s.update(outcomes.get(s["id"], {}), left_out=left_out(answers[s["id"]]))
                entries[s["skill"]]["reason"] = NOT_FINISHED if pending else NO_OUTCOME
    return list(entries.values()), pending


def _batches(run, state):
    files = Copies(run, state)
    entries, pending = [], []
    for i in range(0, len(state["skills"]), BATCH_SKILLS):
        found, awaited = _batch(run, state, files, i // BATCH_SKILLS + 1,
                                state["skills"][i:i + BATCH_SKILLS])
        entries += found
        pending += awaited
    return files, entries, pending


def next_units(run):
    _, _, pending = _batches(run, inspection.load_state(run))
    for item, prompt in pending:
        report.write_whole(item["prompt"], prompt)
    return {"units": [item for item, _ in pending]}


def _skip_reason(check, entries, changed, unprobed):
    if not entries:
        return NONE_USABLE if unprobed else "no skills"
    if any(s["check"] == check and s["outcome"] for e in entries if e["skill"] in changed
           for s in e["scenarios"]):
        return "the skills changed during the run"
    if check == "C17" and all(e["boundary"] is False for e in entries):
        return "no skill states a boundary"
    if any(e["reason"] == NOT_FINISHED for e in entries):
        return NOT_FINISHED
    return "the replies could not be used"


def draft(run):
    """Returns (state, draft, extras): the probe draft, and the extras dropped, unprobed and
    changed_files."""
    state = inspection.load_state(run)
    files, entries, _ = _batches(run, state)
    changed = inspection.changed_files(state["root"],
                                       {s["file"]: s["sha256"] for s in state["skills"]})
    findings, probed, unprobed, dropped = {}, [], [], 0
    judged = dict.fromkeys(CHECKS, False)
    for entry in entries:
        rel, scenarios = entry["skill"], entry["scenarios"]
        if rel in changed or not any(s["outcome"] for s in scenarios):
            unprobed.append({"skill": rel,
                             "reason": CHANGED if rel in changed else entry["reason"]})
            dropped += sum(s["invalid"] + len(s["findings"]) for s in scenarios)
            continue
        shown = []
        for s in scenarios:
            ids = []
            dropped += s["invalid"]
            for f in s["findings"]:
                # A redacted quote no longer occurs in the text.
                for loc in f["locations"]:
                    loc["line"] = inspection.line_of(files.text(rel), loc["quote"])
                f["origin"] = inspection.trace_origin(files, f["locations"][0])
                fid = report.finding_id(report.redact_finding(f))
                ids.append(fid)
                if fid in findings:
                    dropped += 1
                else:
                    findings[fid] = f
            if s["outcome"]:
                judged[s["check"]] = True
            shown.append({"check": s["check"], "lines": report.redact(s["lines"]),
                          "outcome": s["outcome"], "findings": list(dict.fromkeys(ids)),
                          "dismissed": s["dismissed"], "left_out": s["left_out"]})
        shown += [{"check": check, "lines": NO_LINES, "outcome": None, "findings": [],
                   "dismissed": [], "left_out": 0} for check in entry["rejected"]]
        probed.append({"skill": rel, "scenarios": shown})
    unprobed += state["unprobed"]
    coverage = [{"check": check, "status": "ran"} if judged[check] else
                {"check": check, "status": "skipped",
                 "reason": _skip_reason(check, entries, changed, unprobed)} for check in CHECKS]
    return state, {
        "producer": "probe", "coverage": coverage, "findings": list(findings.values()),
        "scope": {"files": [s["file"] for s in state["skills"]], "changed_during_run": changed,
                  "probe": {"probed": probed, "unprobed": unprobed}},
    }, {"dropped": dropped, "unprobed": unprobed, "changed_files": changed}


def finish(run):
    state, built, extras = draft(run)
    written = report.write_report(built, cwd=state["root"])
    out = {"json": written["json"], "markdown": written["markdown"],
           "counts": report.counts(written["findings"]), **extras}
    return out, written, state["root"]


def main(argv, cwd=None):
    command = argv[0] if argv else None
    if not (command == "prepare" and len(argv) > 1
            or command in ("next", "finish") and len(argv) == 2):
        return fail("usage: probe.py prepare DIR [SKILL...] | next RUN | finish RUN")
    path = argv[1]

    def action():
        if command == "finish":
            return report.deliver(*finish(path))
        inspection.emit(prepare(path, argv[2:], cwd) if command == "prepare" else next_units(path))
        return 0

    return inspection.guarded("probe", command, path, action)


if __name__ == "__main__":
    report.exit_process(main(sys.argv[1:]))
