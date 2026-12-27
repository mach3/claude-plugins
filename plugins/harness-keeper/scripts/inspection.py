#!/usr/bin/env python3
"""The deterministic phases of /harness-keeper:inspect.

usage:
  inspection.py prepare DIR
      Run lint's checks on the project layer of the current directory's git toplevel (or of
      the current directory outside git), split the inferential checks into units, and write
      a new run directory DIR/inspect-<random> holding the state and one prompt per unit.
      Prints {"run", "units": [{"unit", "prompt", "result"}]}.
  inspection.py check RUN
      Validate each unit's reply (RUN/<unit>.result.json) and print
      {"units": [{"unit", "status": "ok" | "problems" | "missing", "problems"}]}.
  inspection.py finish RUN
      Merge lint's findings, the valid replies and the C13 judgments, write one report under
      .claude/harness-keeper/reports/ and print {"json", "markdown", "counts", "dropped",
      "failed_units", "changed_files"}.

Exit codes: prepare and check exit 0, or 2 when they could not run. finish exits 0 when the
report shows no error finding, 1 when it shows one, and 2 when no report was written.

The judges read the project; this script writes only inside the run directory and the
report. The only external program is git, for read-only calls.
"""
import sys

# The plugin's hook allows `python3 <script>` only, so -B cannot be passed; without this,
# importing the checks writes __pycache__ into the installed plugin.
sys.dont_write_bytecode = True

import collections  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import tempfile  # noqa: E402
import traceback  # noqa: E402

import report  # noqa: E402
from lint import build_draft, fail, project_root  # noqa: E402
from lint_checks.harness import Harness, git, inside  # noqa: E402

CHECKS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "inspect_checks.md")
PROMPT_SECTIONS = ("Rules", "Recheck", "Reply")
PROPERTIES = {"unit": ("file", "cross", "code", "candidates"),
              "severity": report.ENUMS["severity"], "ablate": ("always", "judge"),
              "needs": ("git",)}
BATCH_CHARS = 60000
MAX_FILE_UNITS = 8
MIN_QUOTE_CHARS = 8
MAX_CODE_FILE = 1 << 20
HISTORY_COMMITS = 20
STATE = "state.json"
MERGE_PR = re.compile(r"^Merge pull request #(\d+)\b")
SUBJECT_PR = re.compile(r"\(#(\d+)\)\s*$")


class UsageError(Exception):
    pass


class Unreadable(Exception):
    """A reply that holds no findings to judge."""


def sha256(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def lf(text):
    return text.replace("\r\n", "\n")


def git_lines(root, *args):
    result = git(root, "-c", "core.quotePath=false", *args)
    if result is None or result.returncode != 0:
        return None
    return os.fsdecode(result.stdout).splitlines()


def split_files(sizes):
    """sizes: {path: characters}. Returns lists of paths, one list per unit."""
    if not sizes:
        return []
    total = sum(sizes.values())
    count = max(1, min(MAX_FILE_UNITS, len(sizes), math.ceil(total / BATCH_CHARS)))
    bins = [[0, []] for _ in range(count)]
    for path in sorted(sizes, key=lambda p: (-sizes[p], p)):
        lightest = min(bins, key=lambda b: b[0])
        lightest[0] += sizes[path]
        lightest[1].append(path)
    return [sorted(files) for _, files in bins]


def check_sections(path=CHECKS_FILE):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    sections, name = {}, None
    for line in text.splitlines():
        m = re.match(r"^## (\S+)", line)
        if m:
            name = m.group(1)
            if name in sections:
                raise ValueError("%s: %s has two sections" % (path, name))
            sections[name] = []
        elif name:
            sections[name].append(line)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


Check = collections.namedtuple("Check", "unit severity definition ablate needs overlaps",
                               defaults=(None, None, ()))


def _refuse_lost_heading(name, text):
    if re.search(r"^(%s|overlaps): " % "|".join(PROPERTIES), text, re.MULTILINE):
        raise ValueError("%s: holds another check's property line; that check's heading is "
                         "missing or mistyped" % name)


def _parse_check(name, text):
    if not report.CHECK.match(name):
        raise ValueError("%s: the heading is not a check ID" % name)
    line, _, definition = text.partition("\n")
    definition = definition.strip()
    properties = {}
    for pair in line.split("; "):
        key, _, value = pair.partition(": ")
        if key in properties:
            raise ValueError("%s: %s is given twice" % (name, key))
        if key == "overlaps":
            value = tuple(value.split(", "))
            known = all(map(report.CHECK.match, value))
        elif key in PROPERTIES:
            known = value in PROPERTIES[key]
        else:
            raise ValueError("%s: %r is not a property" % (name, key))
        if not known:
            raise ValueError("%s: %r is not a value of %s" % (name, value, key))
        properties[key] = value
    for key in ("unit", "severity"):
        if key not in properties:
            raise ValueError("%s: has no %s" % (name, key))
    if not definition:
        raise ValueError("%s: has no definition" % name)
    _refuse_lost_heading(name, definition)
    return Check(definition=definition, **properties)


def load_checks(path=CHECKS_FILE):
    sections = check_sections(path)
    for name in PROMPT_SECTIONS:
        text = sections.pop(name, "")
        if not text:
            raise ValueError("%s: the section is missing or empty" % name)
        _refuse_lost_heading(name, text)
    return {name: _parse_check(name, text) for name, text in sections.items()}


CHECKS = load_checks()


def needs_git(unit):
    return any(CHECKS[c].needs == "git" for c in unit["checks"])


def checks_of(unit, in_git=True):
    return [name for name, c in CHECKS.items()
            if c.unit == unit and (in_git or c.needs != "git")]


def histories(root, rels):
    out = {rel: [] for rel in rels}
    if not rels:
        return out
    lines = git_lines(root, "log", "--no-renames", "--format=%H%x1f%cI%x1f%s",
                       "--name-only", "--", *rels)
    commit = None
    for line in lines or []:
        parts = line.split("\x1f", 2)
        if len(parts) == 3:
            commit = dict(zip(("commit", "date", "subject"), parts))
        elif commit and line in out and len(out[line]) < HISTORY_COMMITS:
            out[line].append(commit)
    return out


def instructions(root, sections, rules, checks):
    lines = ["Project root: `%s`. Paths below are relative to it; read them with the Read tool "
             "at the root joined with the path." % root, "",
             sections[rules], "", "## Checks", ""]
    for check in checks:
        lines += ["### %s" % check, "", CHECKS[check].definition, ""]
    return lines


def history_section(rels, history):
    lines = ["## Git history", "", "The last %d commits touching each file, newest first."
             % HISTORY_COMMITS, ""]
    for rel in rels:
        lines.append("### `%s`" % rel)
        lines += ["- %s %s %s" % (c["commit"][:12], c["date"], c["subject"])
                  for c in history.get(rel, [])] or ["- (no commits)"]
        lines.append("")
    return lines


def _prompt(state, unit, sections):
    lines = ["# harness-keeper inspect: %s" % unit["unit"], ""] + instructions(
        state["root"], sections, "Rules", unit["checks"])
    if unit["kind"] == "cross":
        lines += ["### C13 candidates", "", CHECKS["C13"].definition, ""]
    lines += ["## Files", ""]
    lines += ["- `%s` (%d characters)" % (rel, state["sizes"].get(rel, 0)) for rel in unit["files"]]
    lines.append("")
    files = set(unit["files"])
    lint = [f for f in state["lint"]["findings"]
            if unit["kind"] != "file" or any(loc["file"] in files for loc in f["locations"])]
    lines += ["## Already reported by lint", "",
              "Do not report these again under another check.", ""]
    for f in lint:
        where = ", ".join("%s:%s" % (loc["file"], loc["line"]) if loc["line"] else loc["file"]
                          for loc in f["locations"])
        lines.append("- %s %s: %s" % (f["check"], where, f["title"]))
    if not lint:
        lines.append("None.")
    lines.append("")
    if needs_git(unit):
        lines += history_section(unit["files"], state["history"])
    if unit["kind"] == "cross":
        lines += ["## C13 candidates", ""]
        for c in state["candidates"]:
            lines.append("### %s" % c["id"])
            lines += ["- `%s:%s`" % (loc["file"], loc["line"]) for loc in c["locations"]]
            lines.append("")
        if not state["candidates"]:
            lines += ["None.", ""]
    lines += ["## Reply", "", sections["Reply"], ""]
    if unit["kind"] != "cross":
        lines += ["This unit judges no C13 candidate: leave `judgments` out.", ""]
    return "\n".join(lines)


def _size(harness, rel):
    if rel in harness.text:
        return len(harness.text[rel])
    try:
        return os.path.getsize(harness.abs(rel))
    except OSError:
        return 0


def prepare(parent, cwd=None):
    try:
        root, in_git = project_root(cwd)
        harness = Harness(root, in_git)
    except ValueError as e:
        raise UsageError("%s; inspect checks a project layer only" % e)
    except OSError as e:
        raise UsageError("cannot read the project layer: %s" % e)
    draft = build_draft(harness)
    sections = check_sections()
    md = harness.md_files()
    sizes = {rel: _size(harness, rel) for rel in harness.files}
    units = [{"kind": "file", "checks": checks_of("file", in_git), "files": files}
             for files in split_files({rel: sizes[rel] for rel in md})]
    candidates = [dict(f, id=report.finding_id(f)) for f in draft["findings"]
                  if f["check"] == "C13"]
    if md:
        units.append({"kind": "cross", "checks": checks_of("cross", in_git), "files": md})
    if harness.files:
        units.append({"kind": "code", "checks": checks_of("code", in_git),
                      "files": list(harness.files)})
    os.makedirs(parent, exist_ok=True)
    run = tempfile.mkdtemp(prefix="inspect-", dir=parent)
    for n, unit in enumerate(units, 1):
        unit["unit"] = "unit-%d" % n
    state = {
        "root": root, "in_git": in_git, "lint": draft, "candidates": candidates,
        "hashes": {rel: sha256(harness.abs(rel)) for rel in harness.files},
        "sizes": sizes, "units": units,
        "history": histories(root, sorted({rel for u in units if needs_git(u)
                                           for rel in u["files"]})),
    }
    out = []
    for unit in units:
        prompt = os.path.join(run, unit["unit"] + ".prompt.md")
        with open(prompt, "w", encoding="utf-8") as f:
            f.write(_prompt(state, unit, sections))
        out.append({"unit": unit["unit"], "prompt": prompt,
                    "result": os.path.join(run, unit["unit"] + ".result.json")})
    with open(os.path.join(run, STATE), "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    return {"run": run, "units": out}


def load_state(run):
    try:
        with open(os.path.join(run, STATE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        raise UsageError("%s is not a run directory made by prepare: %s" % (run, e))


class Files:
    """The current text of the files a unit may quote, read once per phase."""

    def __init__(self, root, in_git, scope):
        self.root = root
        self.in_git = in_git
        self.scope = set(scope)
        self._text = {}
        self._tracked = None

    def tracked(self):
        if self._tracked is None:
            lines = git_lines(self.root, "ls-files", "--cached") if self.in_git else None
            self._tracked = set(lines or [])
        return self._tracked

    def allowed(self, rel, kind):
        if rel in self.scope:
            return True
        if kind != "code":
            return False
        if self.in_git:
            return rel in self.tracked()
        return not any(part.startswith(".") for part in rel.split("/"))

    def text(self, rel):
        if rel not in self._text:
            path = os.path.join(self.root, *rel.split("/"))
            value = None
            if inside(os.path.realpath(path), self.root) and os.path.isfile(path) \
                    and os.path.getsize(path) <= MAX_CODE_FILE:
                try:
                    with open(path, encoding="utf-8", newline="") as f:
                        value = lf(f.read())
                except (OSError, UnicodeDecodeError):
                    value = None
            self._text[rel] = value
        return self._text[rel]


def quote_problems(where, loc, kind, files):
    if not isinstance(loc, dict):
        return ["%s: must be an object" % where]
    rel, quote = loc.get("file"), loc.get("quote")
    problems = report.check_file(where + ".file", rel)
    if not isinstance(quote, str):
        problems.append("%s.quote: must be a string" % where)
    if problems:
        return problems
    rel = report.normalize_file(rel)
    if not files.allowed(rel, kind):
        return ["%s.file: %s is not a file this unit may quote" % (where, rel)]
    text = files.text(rel)
    if text is None:
        return ["%s.file: %s cannot be read as UTF-8 text up to 1 MiB" % (where, rel)]
    if len("".join(quote.split())) < MIN_QUOTE_CHARS:
        return ["%s.quote: quote at least %d non-space characters of the lines the finding "
                "rests on" % (where, MIN_QUOTE_CHARS)]
    if lf(quote) not in text:
        return ["%s.quote: does not occur verbatim in %s; copy the lines exactly" % (where, rel)]
    return []


def reply_suggestion(s):
    if not isinstance(s, dict):
        return s
    return {"action": s.get("action"), "detail": s.get("detail"),
            "reduction_rejected": s.get("reduction_rejected")}


def _build(item, check, kind_of_unit, files, where):
    problems = []
    locations = item.get("locations")
    if not isinstance(locations, list) or not locations:
        problems.append("%s.locations: must be a non-empty list" % where)
        locations = []
    for j, loc in enumerate(locations):
        problems += quote_problems("%s.locations[%d]" % (where, j), loc, kind_of_unit, files)
    if problems:
        return None, problems
    spec = CHECKS[check]
    ablate = spec.ablate == "always" or (spec.ablate == "judge" and item.get("ablate") is True)
    finding = {
        "check": check, "source": "inspect", "severity": spec.severity,
        "kind": "ablate_candidate" if ablate else "defect", "status": "open",
        "title": item.get("title"),
        "locations": [{"file": report.normalize_file(loc["file"]), "line": None,
                       "quote": lf(loc["quote"])} for loc in locations],
        "evidence": item.get("evidence"), "suggestion": reply_suggestion(item.get("suggestion")),
        "origin": None, "derived_from": None,
    }
    problems = report.check_finding(where, finding)
    return (None, problems) if problems else (finding, [])


def _validate(state, unit, reply, files):
    where_unit = unit["unit"]
    if not isinstance(reply, dict):
        raise Unreadable("%s: the reply must be a JSON object" % where_unit)
    problems, findings, judgments = [], [], []
    items = reply.get("findings", [])
    if not isinstance(items, list):
        raise Unreadable("%s.findings: must be a list" % where_unit)
    for i, item in enumerate(items):
        where = "%s.findings[%d]" % (where_unit, i)
        if not isinstance(item, dict):
            problems.append("%s: must be an object" % where)
            continue
        check = item.get("check")
        if check not in unit["checks"]:
            problems.append("%s.check: %r is not one of this unit's checks (%s)"
                            % (where, check, ", ".join(unit["checks"])))
            continue
        finding, found = _build(item, check, unit["kind"], files, where)
        problems += found
        if finding:
            findings.append(finding)
    raw = reply.get("judgments", [])
    if unit["kind"] != "cross":
        if raw:
            problems.append("%s.judgments: only the cross-file unit judges C13 candidates"
                            % where_unit)
        return problems, findings, judgments
    if not isinstance(raw, list):
        return problems + ["%s.judgments: must be a list" % where_unit], findings, judgments
    candidate_files = {c["id"]: {loc["file"] for loc in c["locations"]}
                       for c in state["candidates"]}
    candidates = set(candidate_files)
    judged = set()
    for i, item in enumerate(raw):
        where = "%s.judgments[%d]" % (where_unit, i)
        candidate = item.get("candidate") if isinstance(item, dict) else None
        if not isinstance(candidate, str) or candidate not in candidates:
            problems.append("%s.candidate: must name one of the C13 candidates" % where)
            continue
        if candidate in judged:
            problems.append("%s.candidate: %s is judged twice; keep one judgment"
                            % (where, candidate))
            continue
        judged.add(candidate)
        verdict = item.get("verdict")
        if verdict not in ("confirmed", "rejected") or not report.is_text(item.get("reason")):
            problems.append("%s: needs verdict confirmed or rejected and a reason" % where)
            continue
        judgment = {"candidate": item["candidate"], "verdict": verdict, "finding": None}
        if verdict == "confirmed":
            finding, found = _build(item, "C13", "cross", files, where)
            if finding and len(finding["locations"]) < 2:
                found = ["%s.locations: a confirmed C13 quotes at least two paragraphs" % where]
            elif finding and not {loc["file"] for loc in finding["locations"]} <= \
                    candidate_files[candidate]:
                found = ["%s.locations: quote the candidate's own files (%s)"
                         % (where, ", ".join(sorted(candidate_files[candidate])))]
            if found:
                problems += found
                continue
            finding.update(status="confirmed", derived_from=item["candidate"])
            judgment["finding"] = finding
        judgments.append(judgment)
    return problems, findings, judgments


def review(run):
    """Check every unit; returns (state, files, results) where results maps a unit name to
    {status, problems, findings, judgments, dropped}."""
    state = load_state(run)
    files = Files(state["root"], state["in_git"], state["hashes"])
    results, seen = {}, {}
    for f in state["lint"]["findings"]:
        seen[report.finding_id(f)] = "lint"
    for unit in state["units"]:
        path = os.path.join(run, unit["unit"] + ".result.json")
        result = {"status": "ok", "problems": [], "findings": [], "judgments": [],
                  "dropped": 0}
        results[unit["unit"]] = result
        try:
            with open(path, encoding="utf-8") as fh:
                reply = json.load(fh)
            problems, findings, judgments = _validate(state, unit, reply, files)
        except FileNotFoundError:
            result.update(status="missing")
            continue
        except (OSError, ValueError) as e:
            result.update(status="problems",
                          problems=["%s: the reply is not JSON: %s" % (unit["unit"], e)])
            continue
        except Unreadable as e:
            result.update(status="problems", problems=[str(e)])
            continue
        given = sum(len(v) for v in (reply.get("findings"), reply.get("judgments"))
                    if isinstance(v, list))

        def new(f):
            fid = report.finding_id(f)
            if fid == f["derived_from"]:
                return True
            if fid in seen:
                problems.append("%s: finding %r has the same ID %s as a finding from %s; quote "
                                "different lines or drop the repeat"
                                % (unit["unit"], f["title"], fid, seen[fid]))
                return False
            seen[fid] = unit["unit"]
            return True

        result["findings"] = [f for f in findings if new(f)]
        result["judgments"] = [j for j in judgments if not j["finding"] or new(j["finding"])]
        result["problems"] = problems
        result["dropped"] = given - len(result["findings"]) - len(result["judgments"])
        if problems:
            result["status"] = "problems"
    return state, files, results


def check(run):
    _, _, results = review(run)
    return {"units": [{"unit": name, "status": r["status"], "problems": r["problems"]}
                      for name, r in results.items()]}


def line_of(text, quote):
    if text.count(quote) != 1:
        return None
    return text[:text.index(quote)].count("\n") + 1


def trace_origin(files, loc):
    rel = loc["file"]
    if not files.in_git or rel not in files.tracked():
        return None
    text = files.text(rel) or ""
    candidates = [line.strip() for line in loc["quote"].splitlines() if line.strip()]
    if not candidates:
        return None
    first = next((c for c in candidates if text.count(c) == 1), candidates[0])
    lines = git_lines(files.root, "log", "--reverse", "--format=%H%x1f%cI%x1f%s",
                      "-S", first, "--", rel)
    if not lines or lines[0].count("\x1f") != 2:
        return None
    commit, date, subject = lines[0].split("\x1f", 2)
    pr = None
    for merge in git_lines(files.root, "log", "--merges", "--ancestry-path", "--reverse",
                           "--format=%H %s", "%s..HEAD" % commit) or []:
        sha, _, merge_subject = merge.partition(" ")
        m = MERGE_PR.match(merge_subject)
        if m and _brought_in(files.root, commit, sha):
            pr = int(m.group(1))
            break
    if pr is None:
        m = SUBJECT_PR.search(subject)
        pr = int(m.group(1)) if m else None
    return {"commit": commit, "date": date, "pr": pr}


def _brought_in(root, commit, merge):
    result = git(root, "merge-base", "--is-ancestor", commit, merge + "^1")
    return result is not None and result.returncode == 1


def _overlaps(finding, lint_places):
    others = CHECKS[finding["check"]].overlaps
    return any((check, loc["file"], loc["line"]) in lint_places
               for loc in finding["locations"] if loc["line"] is not None for check in others)


def _coverage(state, results):
    failed = [u for u in state["units"] if results[u["unit"]]["status"] != "ok"]
    out = list(state["lint"]["coverage"])
    for check in checks_of("file") + checks_of("cross") + checks_of("code"):
        units = [u for u in state["units"] if check in u["checks"]]
        unread = sorted({rel for u in failed if check in u["checks"] for rel in u["files"]})
        if CHECKS[check].needs == "git" and not state["in_git"]:
            out.append({"check": check, "status": "skipped", "reason": "not in git"})
        elif not units:
            out.append({"check": check, "status": "skipped", "reason": "no files"})
        elif unread:
            out.append({"check": check, "status": "skipped",
                        "reason": "not read: %s" % ", ".join(unread)})
        else:
            out.append({"check": check, "status": "ran"})
    return out, [u["unit"] for u in failed]


def changed_files(root, hashes):
    return sorted(rel for rel, digest in hashes.items()
                  if sha256(os.path.join(root, *rel.split("/"))) != digest)


def merge(run):
    """Returns (state, files, draft, extras): the inspect draft, and the extras dropped,
    failed_units and changed_files."""
    state, files, results = review(run)
    dropped = sum(r["dropped"] for r in results.values())
    changed = changed_files(state["root"], state["hashes"])
    lint_findings = [dict(f) for f in state["lint"]["findings"]]
    lint_places = {(f["check"], loc["file"], loc["line"])
                   for f in lint_findings for loc in f["locations"]}
    verdicts, inspected = {}, []
    for result in results.values():
        inspected += result["findings"]
        for j in result["judgments"]:
            verdicts[j["candidate"]] = j["verdict"]
            if j["finding"]:
                inspected.append(j["finding"])
    kept, files_read = [], set()
    for f in inspected:
        for loc in f["locations"]:
            loc["line"] = line_of(files.text(loc["file"]), loc["quote"])
            if loc["file"] not in state["hashes"]:
                files_read.add(loc["file"])
        if _overlaps(f, lint_places):
            dropped += 1
            continue
        f["origin"] = trace_origin(files, f["locations"][0])
        kept.append(report.redact_finding(f))
    in_place = {f["derived_from"] for f in kept if f["derived_from"] == report.finding_id(f)}
    for f in lint_findings:
        if f["check"] == "C13" and verdicts.get(report.finding_id(f)) == "rejected":
            f["status"] = "rejected"
    lint_findings = [f for f in lint_findings if report.finding_id(f) not in in_place]
    coverage, failed = _coverage(state, results)
    scope = dict(state["lint"]["scope"], changed_during_run=changed, files_read=sorted(files_read))
    draft = {"producer": "inspect", "scope": scope, "coverage": coverage,
             "findings": lint_findings + kept}
    return state, files, draft, {"dropped": dropped, "failed_units": failed,
                                 "changed_files": changed}


def finish(run):
    state, _, draft, extras = merge(run)
    written = report.write_report(draft, cwd=state["root"])
    out = {"json": written["json"], "markdown": written["markdown"],
           "counts": report.counts(written["findings"]), **extras}
    return out, written, state["root"]


def emit(value):
    if sys.stdout is None:
        raise OSError("stdout is closed")
    print(json.dumps(value, ensure_ascii=False), flush=True)


def main(argv, cwd=None):
    if len(argv) != 2 or argv[0] not in ("prepare", "check", "finish"):
        return fail("usage: inspection.py prepare DIR | check RUN | finish RUN")
    command, path = argv

    def action():
        if command == "prepare":
            emit(prepare(path, cwd))
            return 0
        if command == "check":
            emit(check(path))
            return 0
        return report.deliver(*finish(path))

    return guarded("inspect", command, path, action)


def guarded(producer, command, path, action):
    """Run action for command on the absolute path and return its exit status; each failure
    is reported on stderr and gives 2."""
    if not os.path.isabs(path):
        return fail("%s needs an absolute path, got %r" % (command, path))
    try:
        return action()
    except UsageError as e:
        return fail(str(e))
    except report.InvalidDraft as e:
        for problem in e.problems:
            print(problem, file=sys.stderr)
        return fail("%s built an invalid report; nothing was written" % producer)
    except Exception as e:
        traceback.print_exc(file=sys.stderr)
        return fail("%s stopped: %s: %s" % (command, type(e).__name__, e))


if __name__ == "__main__":
    report.exit_process(main(sys.argv[1:]))
