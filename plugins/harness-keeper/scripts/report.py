#!/usr/bin/env python3
"""Write and find harness-keeper reports: one JSON and Markdown pair per run.

usage:
  report.py write DRAFT
      Validate the draft JSON file, fill in the envelope and the finding IDs, and
      write <stem>.json and <stem>.md under .claude/harness-keeper/reports/ of the
      git toplevel (or of the current directory outside git). Prints
      {"json": <abs path>, "markdown": <abs path>, "id_count": <n>}. When the
      reports directory is not ignored by git, prints one line to stderr that
      suggests the .gitignore entry; .gitignore itself is never changed.
  report.py latest [--producer lint|inspect|probe|audit]
      Print {"json": <abs path>, "markdown": <abs path>} of the newest complete
      report, of the given producer when --producer is given.

Exit codes: 0 on success; 1 for an invalid draft (one problem per stderr line,
nothing written) or when latest finds no report; 2 for a usage error, a draft
that cannot be read or is not JSON, or a report that cannot be written.

A draft is {producer, scope, coverage, findings, groups?}. The writer redacts
tokens in the findings' text and the groups' title and reason, then adds
schema_version, generated_at, plugin_commit, repo and each finding's id; a
finding may carry id, which must then equal the computed one. A group is
{title, reason, findings: [ids]}: one line of title, and IDs of shown defects
that no other group holds. A finding from probe also carries probe: {scenario,
answers}, the situation and what each of the three readers would do in it.

Callers write the draft outside the working tree (a temp directory), since a
draft inside it makes repo.dirty true, and pass it as a literal absolute path
without ~ or $: the plugin's hook only allows commands without shell syntax.

A finding's ID is its check plus a fingerprint of the check and its locations'
files and normalized quotes; lines never count. A check that can report two
different problems in one file must give each a distinguishing quote: with the
same (or an empty) quote they get the same ID, and the draft is rejected unless
the two findings are otherwise identical, in which case they are merged.
"""
import argparse
import copy
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata

SCHEMA_VERSION = 1
DATA_DIR = ".claude/harness-keeper"
REPORTS_DIR = DATA_DIR + "/reports"
PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ENUMS = {
    "producer": ("lint", "inspect", "probe", "audit"),
    "source": ("lint", "inspect", "probe", "ablate"),
    "severity": ("error", "warning", "info"),
    "kind": ("defect", "ablate_candidate"),
    "status": ("open", "confirmed", "rejected"),
    "action": ("remove", "merge", "move", "scriptify", "rewrite", "fix_reference", "promote",
               "demote", "add"),
    "coverage": ("ran", "skipped", "not_available"),
}
CHECK = re.compile(r"^[A-Z]+[0-9]+$")
STEM = re.compile(r"^(\d{8}T\d{6}Z)(?:-([2-9]|[1-9][0-9]+))?$")
SHA12 = re.compile(r"^[0-9a-f]{12}$")
TOKEN = re.compile(r"(?<![A-Za-z0-9_])(?:ghp_|gho_|github_pat_|glpat-|sk-|xox[abposr]-|AKIA|AIza)"
                   r"[A-Za-z0-9_\-]{8,}")
GROUP_TITLE_MAX = 256
SCENARIO_MAX = 1000
READERS = 3


def redact(text):
    return TOKEN.sub("<redacted>", text)


def one_line(value):
    return " ".join(redact(value).split()) if isinstance(value, str) else ""


def _redacted(value):
    return redact(value) if isinstance(value, str) else value


def redact_finding(f):
    """Redact a finding's free text in place and return it; fields of the wrong type are left
    for validation to report."""
    if not isinstance(f, dict):
        return f
    for key in ("title", "evidence"):
        if key in f:
            f[key] = _redacted(f[key])
    s = f.get("suggestion")
    if isinstance(s, dict):
        for key in ("detail", "reduction_rejected"):
            if key in s:
                s[key] = _redacted(s[key])
    locations = f.get("locations")
    if isinstance(locations, list):
        for loc in locations:
            if isinstance(loc, dict) and "quote" in loc:
                loc["quote"] = _redacted(loc["quote"])
    probe = f.get("probe")
    if isinstance(probe, dict):
        if "scenario" in probe:
            probe["scenario"] = _redacted(probe["scenario"])
        if isinstance(probe.get("answers"), list):
            probe["answers"] = [_redacted(answer) for answer in probe["answers"]]
    return f


def _stem(base, n):
    return base if n == 1 else "%s-%d" % (base, n)


def _stem_order(stem):
    m = STEM.match(stem)
    return m and (m.group(1), int(m.group(2) or 1))


class InvalidDraft(Exception):
    def __init__(self, problems):
        super().__init__("\n".join(problems))
        self.problems = problems


def normalize_quote(quote):
    return " ".join(unicodedata.normalize("NFKC", quote).split())


def normalize_file(path):
    while path.startswith("./"):
        path = path[2:]
    return path


def finding_id(finding):
    """The ID write_report gives finding, whether or not its quotes are redacted yet."""
    pairs = sorted({(normalize_file(loc["file"]), normalize_quote(redact(loc["quote"])))
                    for loc in finding["locations"]})
    key = json.dumps([finding["check"], [list(p) for p in pairs]], ensure_ascii=False,
                     sort_keys=True, separators=(",", ":"))
    return "%s-%s" % (finding["check"], hashlib.sha256(key.encode("utf-8")).hexdigest()[:8])


def finding_files(finding):
    return tuple(sorted({normalize_file(loc["file"]) for loc in finding["locations"]}))


def validate(draft):
    return prepare(draft)[0]


def prepare(draft):
    """Redact a copy of draft and check it, as write_report does. Returns (problems, findings,
    redacted draft); findings are the merged, normalized findings with their IDs."""
    if not isinstance(draft, dict):
        return ["draft: must be a JSON object"], [], draft
    draft = copy.deepcopy(draft)
    if isinstance(draft.get("findings"), list):
        for f in draft["findings"]:
            redact_finding(f)
    if isinstance(draft.get("groups"), list):
        for g in draft["groups"]:
            if isinstance(g, dict):
                for key in ("title", "reason"):
                    if key in g:
                        g[key] = _redacted(g[key])
    problems, findings = _check(draft)
    return problems, findings, draft


def is_utf8(text):
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def is_text(value):
    """A JSON reply can hold half a surrogate pair, which no file written later can."""
    return isinstance(value, str) and value.strip() != "" and is_utf8(value)


TYPES = {
    "text": (is_text, "a non-empty string"),
    "str": (lambda v: isinstance(v, str) and is_utf8(v), "a string"),
    "str?": (lambda v: v is None or isinstance(v, str) and is_utf8(v), "a string or null"),
    "object": (lambda v: isinstance(v, dict), "an object"),
    "object?": (lambda v: v is None or isinstance(v, dict), "an object or null"),
    "int?": (lambda v: v is None or (isinstance(v, int) and not isinstance(v, bool)),
             "an integer or null"),
    "check": (lambda v: isinstance(v, str) and bool(CHECK.match(v)),
              "a check ID such as D1 or C13"),
}
FINDING_FIELDS = {"check": "check", "source": "source", "severity": "severity", "kind": "kind",
                  "status": "status", "title": "text", "locations": None, "evidence": "str",
                  "suggestion": "object", "origin": "object?", "derived_from": "str?"}
SUGGESTION_FIELDS = {"action": "action", "detail": "str", "reduction_rejected": "str?"}
LOCATION_FIELDS = {"line": "int?", "quote": "str"}
COVERAGE_FIELDS = {"check": "check", "status": "coverage"}


def _field(where, value, kind):
    if kind in ENUMS:
        if value not in ENUMS[kind]:
            return ["%s: %r is not one of %s" % (where, value, ", ".join(ENUMS[kind]))]
        return []
    test, expected = TYPES[kind]
    return [] if test(value) else ["%s: must be %s" % (where, expected)]


def _fields(where, obj, spec):
    return [p for key, kind in spec.items()
            for p in _field("%s.%s" % (where, key), obj.get(key), kind)]


def check_file(where, path):
    if not isinstance(path, str):
        return ["%s: must be a string" % where]
    rel = normalize_file(path)
    if not rel or rel.startswith("/") or "\\" in rel or ".." in rel.split("/"):
        return ["%s: %r must be a path relative to the repository root, with / separators "
                "and no .." % (where, path)]
    return []


def _check_location(where, loc):
    if not isinstance(loc, dict):
        return ["%s: must be an object" % where]
    return check_file(where + ".file", loc.get("file")) + _fields(where, loc, LOCATION_FIELDS)


def is_scenario(value):
    return is_text(value) and value.splitlines() == [value] and len(value) <= SCENARIO_MAX


def _check_probe(where, f):
    if f.get("source") != "probe":
        return ["%s.probe: only a finding from probe has it" % where] if "probe" in f else []
    probe = f.get("probe")
    if not isinstance(probe, dict):
        return ["%s.probe: a finding from probe needs its scenario and answers" % where]
    problems = []
    if not is_scenario(probe.get("scenario")):
        problems.append("%s.probe.scenario: must be one non-empty line of at most %d characters"
                        % (where, SCENARIO_MAX))
    answers = probe.get("answers")
    if not isinstance(answers, list) or len(answers) != READERS or not all(map(is_text, answers)):
        problems.append("%s.probe.answers: must be a list of %d non-empty strings"
                        % (where, READERS))
    return problems


def check_finding(where, f):
    if not isinstance(f, dict):
        return ["%s: must be an object" % where]
    problems = []
    missing = [k for k in FINDING_FIELDS if k not in f]
    if missing:
        problems.append("%s: missing %s" % (where, ", ".join(missing)))
    for key, kind in FINDING_FIELDS.items():
        if kind and key in f:
            problems += _field("%s.%s" % (where, key), f[key], kind)
    if "id" in f:
        problems += _field(where + ".id", f["id"], "str")
    if "locations" in f:
        locations = f["locations"]
        if not isinstance(locations, list) or not locations:
            problems.append("%s.locations: must be a non-empty list" % where)
        else:
            for j, loc in enumerate(locations):
                problems += _check_location("%s.locations[%d]" % (where, j), loc)
    s = f.get("suggestion")
    if isinstance(s, dict):
        problems += _fields(where + ".suggestion", s, SUGGESTION_FIELDS)
        if s.get("action") == "add" and not is_text(s.get("reduction_rejected")):
            problems.append("%s.suggestion.reduction_rejected: an add suggestion must say why "
                            "removing, merging, moving or rewriting does not work" % where)
    return problems + _check_probe(where, f)


def _check_coverage(coverage):
    if not isinstance(coverage, list):
        return ["coverage: must be a list"]
    problems = []
    for i, c in enumerate(coverage):
        where = "coverage[%d]" % i
        if not isinstance(c, dict):
            problems.append("%s: must be an object" % where)
            continue
        problems += _fields(where, c, COVERAGE_FIELDS)
        if c.get("status") in ("skipped", "not_available") and not is_text(c.get("reason")):
            problems.append("%s.reason: a %s check needs a reason" % (where, c["status"]))
    return problems


def _normalized(f):
    out = {"id": finding_id(f)}
    out.update((k, v) for k, v in f.items() if k != "id")
    out["locations"] = [dict(loc, file=normalize_file(loc["file"])) for loc in f["locations"]]
    return out


def _loc_key(loc):
    return (loc["file"], loc.get("line"), loc["quote"])


def _check(draft):
    if not isinstance(draft, dict):
        return ["draft: must be a JSON object"], []
    try:
        json.dumps(draft, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError as e:
        return ["draft: holds text that cannot be written as UTF-8 (%s)" % e.reason], []
    problems = _field("producer", draft.get("producer"), "producer")
    problems += _field("scope", draft.get("scope"), "object")
    problems += _check_coverage(draft.get("coverage"))
    groups = draft.get("groups", [])
    if not isinstance(groups, list):
        problems.append("groups: must be a list")
        groups = []
    raw = draft.get("findings")
    if not isinstance(raw, list):
        problems.append("findings: must be a list")
        return problems, []
    merged, first = [], {}
    for i, f in enumerate(raw):
        where = "findings[%d]" % i
        found = check_finding(where, f)
        if found:
            problems += found
            continue
        g = _normalized(f)
        if "id" in f and f["id"] != g["id"]:
            problems.append("%s.id: %r does not match the computed %r" % (where, f["id"], g["id"]))
            continue
        if g["id"] not in first:
            first[g["id"]] = (i, g)
            merged.append(g)
            continue
        j, kept = first[g["id"]]
        differ = sorted(k for k in set(kept) | set(g)
                        if k not in ("id", "locations") and kept.get(k) != g.get(k))
        if differ:
            problems.append("%s: has the same id %s as findings[%d] but differs in %s"
                            % (where, g["id"], j, ", ".join(differ)))
            continue
        seen = {_loc_key(loc) for loc in kept["locations"]}
        for loc in g["locations"]:
            if _loc_key(loc) not in seen:
                kept["locations"].append(loc)
                seen.add(_loc_key(loc))
    return problems + _check_groups(groups, merged), merged


def is_title(value):
    return is_text(value) and value.splitlines() == [value] and len(value) <= GROUP_TITLE_MAX


def _check_groups(groups, findings):
    groupable = {f["id"] for f in shown_defects(findings)}
    problems, holder = [], {}
    for i, g in enumerate(groups):
        where = "groups[%d]" % i
        if not isinstance(g, dict):
            problems.append("%s: must be an object" % where)
            continue
        if not is_title(g.get("title")):
            problems.append("%s.title: must be one non-empty line of at most %d characters"
                            % (where, GROUP_TITLE_MAX))
        if not is_text(g.get("reason")):
            problems.append("%s.reason: must be a non-empty string" % where)
        ids = g.get("findings")
        if not isinstance(ids, list) or not ids or not all(isinstance(x, str) for x in ids):
            problems.append("%s.findings: must be a non-empty list of finding IDs" % where)
            continue
        for fid in ids:
            if fid not in groupable:
                problems.append("%s.findings: %s is not a shown defect of this report"
                                % (where, fid))
            elif fid in holder:
                problems.append("%s.findings: %s is already in groups[%d]"
                                % (where, fid, holder[fid]))
            else:
                holder[fid] = i
    return problems


def git_env():
    """The environment for git calls: GIT_OPTIONAL_LOCKS=0 keeps git status from refreshing
    .git/index, so a run never holds index.lock while the user runs git."""
    return dict(os.environ, GIT_OPTIONAL_LOCKS="0")


def _git(cwd, *args):
    try:
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                              env=git_env())
    except OSError:
        return None


def _ok(result):
    return result is not None and result.returncode == 0


def reports_root(cwd=None):
    """Return (root, in_git): the git toplevel of cwd, or cwd itself outside git."""
    cwd = os.path.abspath(cwd or os.getcwd())
    top = _git(cwd, "rev-parse", "--show-toplevel")
    if _ok(top) and top.stdout.strip():
        return os.path.realpath(top.stdout.strip()), True
    return os.path.realpath(cwd), False


def _repo(root, in_git):
    if not in_git:
        return {"root": ".", "head": None, "dirty": None}
    head = _git(root, "rev-parse", "HEAD")
    status = _git(root, "status", "--porcelain", "--untracked-files=all", "--",
                  ".", ":(exclude)" + DATA_DIR)
    return {"root": ".",
            "head": head.stdout.strip() if _ok(head) else None,
            "dirty": bool(status.stdout.strip()) if _ok(status) else None}


def plugin_commit():
    name = os.path.basename(PLUGIN_ROOT)
    if SHA12.match(name):
        return name
    if _ok(_git(PLUGIN_ROOT, "ls-files", "--error-unmatch", ".claude-plugin/plugin.json")):
        head = _git(PLUGIN_ROOT, "rev-parse", "--short=12", "HEAD")
        if _ok(head):
            return head.stdout.strip()
    return None


def _place(directory, name, text):
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.link(tmp, os.path.join(directory, name))
    finally:
        os.unlink(tmp)


def write_whole(path, text):
    """Whole or not at all, so that an interrupted run never leaves half a file for the next."""
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def _now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def write_report(draft, cwd=None):
    problems, findings, draft = prepare(draft)
    if problems:
        raise InvalidDraft(problems)
    root, in_git = reports_root(cwd)
    now = _now()
    report = {
        "schema_version": SCHEMA_VERSION,
        "producer": draft["producer"],
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "plugin_commit": plugin_commit(),
        "repo": _repo(root, in_git),
        "scope": draft["scope"],
        "coverage": draft["coverage"],
        "findings": findings,
        "groups": draft.get("groups", []),
    }
    directory = os.path.join(root, REPORTS_DIR)
    os.makedirs(directory, exist_ok=True)
    markdown = render_markdown(report)
    base, n = now.strftime("%Y%m%dT%H%M%SZ"), 1
    while True:
        stem = _stem(base, n)
        try:
            _place(directory, stem + ".md", markdown)
            break
        except FileExistsError:
            n += 1
    _place(directory, stem + ".json", json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return {"json": os.path.join(directory, stem + ".json"),
            "markdown": os.path.join(directory, stem + ".md"),
            "id_count": len(findings), "findings": findings}


def latest_report(cwd=None, producer=None):
    directory = os.path.join(reports_root(cwd)[0], REPORTS_DIR)
    try:
        names = os.listdir(directory)
    except OSError:
        return None
    stems = []
    for name in names:
        stem, ext = os.path.splitext(name)
        order = ext == ".json" and _stem_order(stem)
        if order:
            stems.append((order, stem))
    for _, stem in sorted(stems, reverse=True):
        path = os.path.join(directory, stem + ".json")
        markdown = os.path.join(directory, stem + ".md")
        if not os.path.isfile(markdown):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                report = json.load(f)
        except (OSError, ValueError):
            continue
        if producer is None or (isinstance(report, dict) and report.get("producer") == producer):
            return {"json": path, "markdown": markdown}
    return None


def gitignore_suggestion(cwd=None):
    """The one line suggesting a .gitignore entry, or None when the reports are already
    ignored, cwd is outside git, or git fails."""
    root, in_git = reports_root(cwd)
    if not in_git:
        return None
    result = _git(root, "check-ignore", "-q", REPORTS_DIR + "/")
    if result is None or result.returncode != 1:
        return None
    return ("harness-keeper: %s/ is not ignored by git; add %s/ to .gitignore to keep "
            "reports out of commits" % (REPORTS_DIR, DATA_DIR))


def deliver(out, written, root, also=()):
    """Print out as the result on stdout, then the .gitignore suggestion on stderr, and return
    the exit status: 1 when out["counts"] shows an error finding, else 0. When stdout cannot
    take the result, remove the written pair and the directories in also, and re-raise: a
    caller that got no result must not find a report it was never told about."""
    try:
        if sys.stdout is None:
            raise OSError("stdout is closed")
        print(json.dumps(out, ensure_ascii=False), flush=True)
    except Exception:
        for path in (written["json"], written["markdown"]):
            os.remove(path)
        for path in also:
            shutil.rmtree(path, ignore_errors=True)
        raise
    suggestion = gitignore_suggestion(root)
    if suggestion:
        try:
            print(suggestion, file=sys.stderr)
        except OSError:
            pass
    return 1 if out["counts"]["error"] else 0


def exit_process(status):
    try:
        if sys.stdout is not None:
            sys.stdout.flush()
    except OSError:
        # The interpreter flushes stdout again at exit and turns a second failure into exit
        # status 120; pointing the descriptor at /dev/null lets status stand.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    sys.exit(status)


def _cell(text):
    return " ".join(str(text).split()).replace("|", "\\|")


def render_location(lines, loc):
    where = loc["file"] if loc.get("line") is None else "%s:%d" % (loc["file"], loc["line"])
    lines.append("- `%s`" % where)
    lines += ["  > %s" % quoted for quoted in loc["quote"].splitlines()]


def finding_details(f, escape):
    """The bullets a report and an issue draft share; escape makes a text safe where it goes."""
    s = f["suggestion"]
    lines = ["- Evidence: %s" % escape(f["evidence"])]
    if "probe" in f:
        lines.append("- Scenario: %s" % escape(f["probe"]["scenario"]))
        lines += ["- Reader %d: %s" % (n, escape(answer))
                  for n, answer in enumerate(f["probe"]["answers"], 1)]
    lines.append("- Suggestion (%s): %s" % (s["action"], escape(s["detail"])))
    if s.get("reduction_rejected"):
        lines.append("- Why not reduce: %s" % escape(s["reduction_rejected"]))
    return lines


def render_finding(lines, f):
    lines += ["#### %s: %s" % (f["id"], _cell(f["title"])), ""]
    for loc in f["locations"]:
        render_location(lines, loc)
    lines += finding_details(f, _cell)
    lines.append("")


def shown_defects(findings):
    return [f for f in shown(findings) if f["kind"] == "defect"]


def counts(findings):
    """Severity counts of the defects a report shows; findings carry their id."""
    visible = shown_defects(findings)
    return {s: sum(1 for f in visible if f["severity"] == s) for s in ENUMS["severity"]}


def shown(findings):
    """The findings a report shows: not rejected, and not replaced by a live finding that
    names them in derived_from. findings carry their id, as write_report returns them."""
    live = [f for f in findings if f["status"] != "rejected"]
    replaced = {f["derived_from"] for f in live
                if f.get("derived_from") and f["derived_from"] != f["id"]}
    return [f for f in live if f["id"] not in replaced]


def count_of(n, noun):
    return "%d %s%s" % (n, noun, "" if n == 1 else "s")


def _render_probe(lines, probe):
    lines += ["### Skills probed", ""]
    if not probe["probed"]:
        lines += ["None.", ""]
    for entry in probe["probed"]:
        scenarios = entry["scenarios"]
        judged = [s for s in scenarios if s["outcome"]]
        ids = list(dict.fromkeys(fid for s in scenarios for fid in s["findings"]))
        summary = (", ".join(ids) if ids else
                   "no ambiguity found in %s" % count_of(len(judged), "scenario"))
        if len(judged) < len(scenarios):
            summary += "; %d not judged" % (len(scenarios) - len(judged))
        left_out = sum(s["left_out"] for s in scenarios)
        if left_out:
            summary += "; %s left out" % count_of(left_out, "assumption")
        lines.append("- `%s`: %s" % (entry["skill"], summary))
        for s in scenarios:
            lines.append("  - %s, %s, tests: %s" % (s["check"], s["outcome"] or "not judged",
                                                    _cell(s["lines"])))
            lines += ["    - dismissed: %s (%s)" % (_cell(d["point"]), _cell(d["reason"]))
                      for d in s["dismissed"]]
    if probe["probed"]:
        lines.append("")
    if probe["unprobed"]:
        lines += ["### Skills not probed", ""]
        reasons = {}
        for entry in probe["unprobed"]:
            reasons.setdefault(entry["reason"], []).append("`%s`" % entry["skill"])
        lines += ["- %s: %s" % (_cell(reason), ", ".join(skills))
                  for reason, skills in reasons.items()]
        lines.append("")


def render_markdown(report):
    findings = report["findings"]
    rejected = [f for f in findings if f["status"] == "rejected"]
    visible = shown(findings)
    defects = [f for f in visible if f["kind"] == "defect"]
    ablate = [f for f in visible if f["kind"] == "ablate_candidate"]
    by_severity = [(s, [f for f in defects if f["severity"] == s]) for s in ENUMS["severity"]]
    repo = report["repo"]
    dirty = {True: "yes", False: "no", None: "unknown"}[repo["dirty"]]

    lines = ["# harness-keeper report", "",
             "- Generated: %s" % report["generated_at"],
             "- Producer: %s" % report["producer"],
             "- HEAD: %s" % (repo["head"] or "unknown"),
             "- Uncommitted changes: %s" % dirty, "",
             "## Summary", ""]
    lines += ["- %s: %d" % (s.capitalize(), len(items)) for s, items in by_severity]
    lines += ["- Ablate candidates: %d" % len(ablate), "- Rejected: %d" % len(rejected), "",
              "## Coverage", ""]
    coverage = report["coverage"]
    if not coverage:
        lines += ["None.", ""]
    else:
        ran = [c["check"] for c in coverage if c["status"] == "ran"]
        lines += ["Ran: %s" % (", ".join(ran) or "none"), ""]
        others = [c for c in coverage if c["status"] != "ran"]
        if others:
            lines += ["| Check | Status | Reason |", "|---|---|---|"]
            lines += ["| %s | %s | %s |" % (c["check"], c["status"], _cell(c["reason"]))
                      for c in others]
            lines.append("")
    scope = report.get("scope") or {}
    if "probe" in scope:
        _render_probe(lines, scope["probe"])
    unavailable = scope.get("unavailable")
    if isinstance(unavailable, dict) and unavailable:
        lines += ["Not available: %s (%s)" % (_cell(name), _cell(reason))
                  for name, reason in sorted(unavailable.items())]
        lines.append("")
    lines += ["## Findings", ""]
    if not defects:
        lines += ["None.", ""]
    for severity, items in by_severity:
        if items:
            lines += ["### %s" % severity.capitalize(), ""]
            for f in items:
                render_finding(lines, f)
    lines += ["## Ablate candidates", ""]
    if not ablate:
        lines += ["None.", ""]
    for f in ablate:
        render_finding(lines, f)
    lines += ["## Rejected", "", "%d candidates rejected." % len(rejected)]
    return "\n".join(lines) + "\n"


def main(argv):
    parser = argparse.ArgumentParser(prog="report.py")
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("write")
    write.add_argument("draft")
    latest = sub.add_parser("latest")
    latest.add_argument("--producer", choices=ENUMS["producer"])
    args = parser.parse_args(argv)

    if args.command == "latest":
        found = latest_report(producer=args.producer)
        if found is None:
            print("harness-keeper: no report under %s" % REPORTS_DIR, file=sys.stderr)
            return 1
        print(json.dumps(found))
        return 0

    try:
        with open(args.draft, encoding="utf-8") as f:
            draft = json.load(f)
    except (OSError, ValueError) as e:
        print("harness-keeper: cannot read the draft: %s" % e, file=sys.stderr)
        return 2
    try:
        written = write_report(draft)
    except InvalidDraft as e:
        for problem in e.problems:
            print(problem, file=sys.stderr)
        return 1
    except OSError as e:
        print("harness-keeper: cannot write the report: %s" % e, file=sys.stderr)
        return 2
    print(json.dumps({k: written[k] for k in ("json", "markdown", "id_count")}))
    suggestion = gitignore_suggestion()
    if suggestion:
        print(suggestion, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
