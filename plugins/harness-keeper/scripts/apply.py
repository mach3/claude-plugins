#!/usr/bin/env python3
"""The deterministic phases of /harness-keeper:apply. This script never changes the harness;
the skill does, after the user approved its plan.

usage:
  apply.py prepare DIR SOURCE
      Read findings from SOURCE and compare them with the project layer of the current
      directory's git toplevel (or of the current directory outside git). SOURCE is `latest`
      (the newest report), the path of a report's .json, or the number or URL of an issue
      audit filed in the repository origin points to. Writes a new run directory
      DIR/apply-<random> and prints {"run", "source", "findings", "applicable", "guarded",
      "counts"}; guarded names the files nobody but the user may read or edit.
  apply.py plan RUN
      Check RUN/plan.json, the fixes the model planned, and copy the files git cannot restore
      to RUN/backup/, or to RUN/backup-<n>/ the nth time a plan is accepted. Prints
      {"problems", "files": [{"path", "exists", "flags"}], "backups"}.
  apply.py verify RUN N...
      After the edits for the approved fixes N (numbered from 1), judge their findings again.
      Prints {"findings": [{"id", "fix", "status", "reason"}], "new", "uncovered",
      "outside_plan", "broken", "judges"}; broken names the files of the approved fixes that
      do not parse now, except those that already did not at prepare. Each of judges, {"agent",
      "prompt", "result"}, is an agent that still has to answer; run the same command again once
      every reply is at its result path, until judges is empty.

Exit codes: 0, or 2 when the command could not run, with the cause on stderr. Problems in
plan.json and findings that remain are results, not failures.

plan and verify can be run again on the same run directory. Besides git, the only program
started is gh, for one read-only call.
"""
import sys

# The plugin's hook allows `python3 <script>` only, so -B cannot be passed; without this,
# importing the checks writes __pycache__ into the installed plugin.
sys.dont_write_bytecode = True

import collections  # noqa: E402
import copy  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402

import audit  # noqa: E402
import inspection  # noqa: E402
import probe  # noqa: E402
import report  # noqa: E402
from inspection import UsageError  # noqa: E402
from lint import build_draft, fail, project_root  # noqa: E402
from lint_checks import REGISTRY  # noqa: E402
from lint_checks.harness import (AGENT, COMMAND, EXCLUDED_DIRS, POSITION_CHECKS,  # noqa: E402
                                 READ_AS_TEXT, SETTINGS, SKILL, Harness, Skip, git, inside,
                                 is_harness, load_json, ls_files, without_positions)
from lint_checks.mcp import SECRET_FILES, m1_server_active, unchecked_for_secrets  # noqa: E402
from report import write_whole  # noqa: E402

STATUSES = ("holds", "changed", "stale", "unchecked", "manual", "unjudged", "ablate", "invalid")
APPLICABLE = ("holds", "changed")
KEY_CHECKS = POSITION_CHECKS + ("M3",)
HELD_SECRET = "held a literal secret when this was found; run audit again for its other problems"
CHECKS_BY_SOURCE = {"lint": frozenset(name for name, _ in REGISTRY),
                    "inspect": frozenset(inspection.CHECKS), "probe": frozenset(probe.CHECKS)}
# File systems may ignore case, so .claude/Settings.json can be opened as settings.json.
GRANTING = [re.compile(p, re.IGNORECASE) for p in
            ["^%s$" % re.escape(rel) for rel in (".mcp.json",) + SETTINGS]
            + [r"(^|/)package\.json$"] + [p.pattern for p in (SKILL, COMMAND, AGENT)]]
ISSUE_NUMBER = re.compile(r"^[0-9]+$")
ISSUE_URL = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/issues/([0-9]+)/?$")
PLAN = "plan.json"
BASELINE = "baseline.json"
BACKUP = "backup"
BACKUP_DIR = re.compile(r"^backup(?:-([0-9]+))?$")
FINDINGS = "findings.md"
NOT_GROUPED = "Not grouped"
REREADS = "rereads.json"
INSPECTOR = "harness-keeper:inspector"


def _write_json(path, value):
    write_whole(path, json.dumps(value, ensure_ascii=False))


def _read_json(path, what):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError, RecursionError) as e:
        raise UsageError("cannot read %s: %s" % (what, e))


def _harness(root, in_git):
    try:
        return Harness(root, in_git)
    except OSError as e:
        raise UsageError("cannot read the project layer: %s" % e)


def _lint(harness, only=None):
    draft = build_draft(harness, only)
    problems, findings, _ = report.prepare(draft)
    if problems:
        raise report.InvalidDraft(problems)
    return findings, {c["check"]: c for c in draft["coverage"]}


def _envelope(data, what):
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        raise UsageError("%s holds no findings list" % what)
    if data.get("schema_version") != report.SCHEMA_VERSION:
        raise UsageError("%s has schema_version %r; this version reads %d"
                         % (what, data.get("schema_version"), report.SCHEMA_VERSION))
    return data


def _source(kind, data, **known):
    out = dict.fromkeys(("kind", "path", "url", "title", "state", "producer", "generated_at"))
    out.update({k: data[k] for k in ("producer", "generated_at") if isinstance(data.get(k), str)},
               kind=kind, **known)
    return out


def _groups(data):
    groups = data.get("groups")
    out = []
    for g in groups if isinstance(groups, list) else []:
        if isinstance(g, dict) and isinstance(g.get("findings"), list):
            out.append({"title": report.one_line(g.get("title")),
                        "reason": report.one_line(g.get("reason")),
                        "findings": [fid for fid in g["findings"] if isinstance(fid, str)]})
    return out


def _load_report(path, cwd):
    path = os.path.abspath(os.path.join(cwd or os.getcwd(), path))
    data = _envelope(_read_json(path, "the report"), path)
    return _source("report", data, path=path), data["findings"], _groups(data)


def _load_issue(source, root, in_git):
    mode, reason, repo = audit.origin_repo(root, in_git)
    if mode != "github":
        raise UsageError("an issue can only come from the GitHub repository origin points to: %s"
                         % reason)
    number = source
    url = ISSUE_URL.match(source)
    if url:
        if url.group(1).lower() != repo.lower():
            raise UsageError("the issue is in %s, but origin points to %s" % (url.group(1), repo))
        number = url.group(2)
    try:
        issue = json.loads(audit.gh("api", "repos/%s/issues/%s" % (repo, number)))
    except audit.GhError as e:
        raise UsageError("cannot read issue %s: %s" % (number, e))
    except ValueError:
        raise UsageError("gh api printed output that is not JSON")
    if not isinstance(issue, dict):
        raise UsageError("gh api printed something other than an issue")
    where = "issue %s" % number
    if "pull_request" in issue:
        raise UsageError("%s is a pull request" % where)
    # GitHub redirects the number of a transferred issue to the repository it is in now.
    now_in = ISSUE_URL.match(str(issue.get("html_url")))
    if not now_in or now_in.group(1).lower() != repo.lower():
        raise UsageError("%s is now at %s, not in %s; if the repository was renamed, update origin"
                         % (where, issue.get("html_url"), repo))
    if issue.get("author_association") not in audit.TRUSTED:
        raise UsageError("%s was not opened by an owner, member or collaborator of %s"
                         % (where, repo))
    body = issue.get("body")
    block = audit.last_block(body) if isinstance(body, str) else None
    if block is None:
        raise UsageError("%s has no harness-keeper findings block" % where)
    try:
        data = json.loads(block)
    except (ValueError, RecursionError) as e:
        raise UsageError("the findings block of %s is not JSON: %s" % (where, e))
    data = _envelope(data, "the findings block of %s" % where)
    title = report.one_line(issue.get("title")) or where
    ids = [f["id"] for f in data["findings"]
           if isinstance(f, dict) and isinstance(f.get("id"), str)]
    described = _source("issue", data, url=issue.get("html_url"), title=title,
                        state=issue.get("state"))
    return described, data["findings"], [{"title": title, "reason": "", "findings": ids}]


def load_source(source, root, in_git, cwd=None):
    """(source, raw findings, groups); the raw findings are not validated."""
    if source == "latest":
        found = report.latest_report(cwd)
        if found is None:
            raise UsageError("no report under %s" % report.REPORTS_DIR)
        return _load_report(found["json"], cwd)
    if ISSUE_NUMBER.match(source) or ISSUE_URL.match(source):
        return _load_issue(source, root, in_git)
    if "://" in source:
        raise UsageError("%s is not the URL of a github.com issue" % source)
    return _load_report(source, cwd)


def _untrusted(raw, where, harness, files):
    problems = report.check_finding(where, raw)
    if problems:
        return problems
    if raw.get("id") != report.finding_id(raw):
        return ["%s.id: does not match the finding" % where]
    check, source = raw["check"], raw["source"]
    if check not in CHECKS_BY_SOURCE.get(source, ()):
        return ["%s: %s does not report %s" % (where, source, check)]
    kind = "code" if source == "inspect" and inspection.CHECKS[check].unit == "code" else "file"
    for rel in report.finding_files(raw):
        if os.path.lexists(harness.abs(rel)) and not files.allowed(rel, kind):
            return ["%s: %s is not a file %s may report on" % (where, rel, check)]
        if source == "probe" and not SKILL.search(rel):
            return ["%s: %s is not a skill" % (where, rel)]
    if source == "probe" and len(report.finding_files(raw)) != 1:
        return ["%s: a probe finding is about one skill" % where]
    if source != "lint" and any(len("".join(loc["quote"].split())) < inspection.MIN_QUOTE_CHARS
                                for loc in raw["locations"]):
        return ["%s: a quote is too short to find its place" % where]
    return []


def guarded_files(harness, fresh, coverage):
    """{file: reason} of the files apply must not read or edit, because they hold a literal
    secret or M3 could not tell."""
    out = unchecked_for_secrets(harness)
    if coverage["M3"]["status"] != "ran":
        out.update((rel, "was not checked for secrets (M3 did not run)") for rel in SECRET_FILES
                   if harness.exists(rel))
    out.update((rel, "holds a literal secret") for f in fresh if f["check"] == "M3"
               for rel in report.finding_files(f))
    for rel, reason in list(out.items()):
        real = os.path.realpath(harness.abs(rel))
        names = [harness.rel(real)] if inside(real, harness.root) else []
        for name in names + harness.files:
            if _same_file(harness, name, rel):
                out.setdefault(name, reason)
    return out


def _same_file(harness, a, b):
    """A symlink gives a file a second name, and so does a file system that ignores case."""
    a, b = os.path.realpath(harness.abs(a)), os.path.realpath(harness.abs(b))
    return a == b or (os.path.exists(a) and os.path.exists(b) and os.path.samefile(a, b))


def _guards(harness, guarded, rels):
    return [g for g in guarded if any(_same_file(harness, g, rel) for rel in rels)]


def _quotes_gone(finding, files):
    """Stored quotes are redacted, so the file is compared redacted too."""
    out = []
    for loc in finding["locations"]:
        text = files.text(report.normalize_file(loc["file"]))
        if text is None or report.redact(loc["quote"]) not in report.redact(text):
            out.append(loc)
    return out


def _classify(f, harness, files, guarded, fresh, coverage):
    check, rels = f["check"], report.finding_files(f)
    ran = coverage.get(check, {}).get("status") == "ran"
    if f["kind"] == "ablate_candidate" or (
            f["source"] == "inspect" and inspection.CHECKS[check].ablate == "always"):
        return "ablate", "reading alone cannot show that it is safe to remove", []
    if check == "C13" and f["source"] == "lint":
        return "unjudged", "a similarity candidate inspect has not judged", []
    guards = _guards(harness, guarded, rels)
    if guards:
        reason = "; ".join("%s %s" % (g, guarded[g]) for g in guards)
        if check == "M3" and f["id"] in fresh:
            reason += " in %s" % fresh[f["id"]]["locations"][0]["quote"]
        return "manual", reason, []
    if check in ("M3", "P5"):
        reason = ("a literal secret" if check == "M3" else
                  "the file has to be untracked with git rm --cached and ignored")
        if ran and f["id"] not in fresh:
            reason += "; lint no longer reports it, so it may be done already"
        return "manual", reason, []
    if f["source"] == "lint":
        if not ran:
            return "unchecked", "the check did not run: %s" % coverage[check].get("reason"), []
        if f["id"] in fresh:
            return "holds", "", []
        return "stale", "lint no longer reports it", []
    missing = [rel for rel in rels if not harness.exists(rel)]
    if missing:
        return "stale", "%s no longer exists" % ", ".join(missing), []
    gone = _quotes_gone(f, files)
    if len(gone) == len(f["locations"]):
        return "stale", "its quotes are no longer in the files", []
    if gone:
        return "changed", "some of its quotes are no longer in the files", gone
    return "holds", "", []


def _brief(f, harness, guarded):
    """On a guarded file the evidence, suggestion and quote can repeat the secret, except the
    quote of KEY_CHECKS, which is a key."""
    hidden = f["check"] not in KEY_CHECKS and _guards(harness, guarded, report.finding_files(f))
    return {"id": f["id"], "check": f["check"], "title": f["title"],
            "locations": [{"file": loc["file"], "quote": None if hidden else loc["quote"]}
                          for loc in f["locations"]]}


def _moved(shown, known, fresh):
    current = {f["id"] for f in fresh}
    left = _by_place([f for f in fresh if f["id"] not in known])
    out = {}
    for place, items in _by_place([f for f in shown if f["source"] == "lint"
                                   and f["id"] not in current]).items():
        out.update((f["id"], dict(now, id=f["id"])) for f, now in zip(items, left[place]))
    return out


def _without_values(problems):
    """A problem reads "place: what is wrong", and what is wrong can quote the finding."""
    places = dict.fromkeys(p.split(": ", 1)[0] for p in problems)
    return "%s: not valid (the value is left out, as it may be a secret)" % ", ".join(places)


def classify(raw_findings, harness, fresh, coverage, guarded, complete):
    """One record per finding that is shown or cannot be used. finding is set only when it can be
    applied, and gone holds the locations whose quote is no longer there. A judge's own words
    can hold the secret of a file that is guarded, or that was when they were written (the
    source has an M3 finding on it), so they are left out, and the record is private. An invalid
    finding is private when there is any such file, since nobody checked what it is about, or
    when it may be an M3 finding itself. complete says that raw_findings has all lint found, as
    a report does and an issue may not."""
    files = inspection.Files(harness.root, harness.in_git, harness.files)
    records, valid, invalid = [], {}, []
    for i, raw in enumerate(raw_findings):
        where = "findings[%d]" % i
        problems = _untrusted(raw, where, harness, files)
        if not problems:
            valid.setdefault(raw["id"], report.redact_finding(copy.deepcopy(raw)))
            continue
        invalid.append((where, raw, problems))
    held = {rel: HELD_SECRET for f in valid.values() if f["check"] == "M3"
            for rel in report.finding_files(f)}
    for where, raw, problems in invalid:
        fid = raw.get("id") if isinstance(raw, dict) else None
        known = isinstance(fid, str) and audit.FINDING_ID.match(fid)
        check = raw.get("check") if isinstance(raw, dict) else None
        may_be_secret = check == "M3" or not any(
            check in list(checks) for checks in CHECKS_BY_SOURCE.values())
        private = may_be_secret or bool(held or guarded)
        records.append({"id": fid if known else where, "check": None, "source": None, "files": [],
                        "title": None, "status": "invalid",
                        "reason": _without_values(problems) if private else "; ".join(problems),
                        "finding": None, "gone": [], "private": private})
    shown = report.shown(list(valid.values()))
    fresh_by_id, moved = {f["id"]: f for f in fresh}, _moved(shown, valid, fresh)
    if complete:
        fresh_by_id.update(moved)
    for f in shown:
        closed = guarded if f["source"] == "lint" else dict(held, **guarded)
        status, reason, gone = _classify(f, harness, files, closed, fresh_by_id, coverage)
        if status == "stale" and f["id"] in moved:
            reason = ("lint reports another entry of the same list, which may be this one moved; "
                      "run audit again")
        if status == "holds" and f["source"] == "lint":
            f = fresh_by_id[f["id"]]
        rels = report.finding_files(f)
        private = f["source"] != "lint" and bool(_guards(harness, closed, rels))
        records.append({"id": f["id"], "check": f["check"], "source": f["source"], "files": rels,
                        "title": None if private else f["title"], "status": status,
                        "reason": reason, "finding": f if status in APPLICABLE else None,
                        "gone": gone, "private": private})
    return records


def _render(records, groups):
    by_id = {r["id"]: r for r in records if r["status"] in APPLICABLE}
    lines, left, sections = ["# Findings to fix", ""], dict(by_id), []
    private = {r["id"] for r in records if r["private"]}
    unidentified = any(r["private"] and r["status"] == "invalid" for r in records)
    for g in groups:
        items = [left.pop(fid) for fid in dict.fromkeys(g["findings"]) if fid in left]
        # Its title and reason were written from all its findings, a private one included.
        hidden = unidentified or private & set(g["findings"])
        sections.append((NOT_GROUPED, "", items) if hidden else
                        (g["title"], g["reason"], items))
    sections.append((NOT_GROUPED, "", list(left.values())))
    for title, reason, items in sections:
        if not items:
            continue
        lines += ["## %s" % title, ""]
        if reason:
            lines += [reason, ""]
        for r in items:
            report.render_finding(lines, r["finding"])
            if r["gone"]:
                lines += ["No longer in the file:", ""]
                for loc in r["gone"]:
                    report.render_location(lines, dict(loc, line=None))
                lines.append("")
    if not by_id:
        lines += ["None.", ""]
    lines += ["# Not applied", ""]
    for status in STATUSES:
        items = [r for r in records if r["status"] == status and status not in APPLICABLE]
        if items:
            lines += ["## %s" % status, ""]
            for r in items:
                parts = (report.one_line(r["title"]), ", ".join(r["files"]),
                         report.one_line(r["reason"]))
                lines.append("- %s: %s" % (r["id"], " | ".join(p for p in parts if p)))
            lines.append("")
    return "\n".join(lines)


def _unparsed(harness):
    out = {rel: parsed.state for rel, parsed in harness.json.items() if parsed.state != "ok"}
    out.update((rel, "error") for rel in harness.undecodable)
    return out


def _broken(harness, planned, before):
    """A file that did not parse at prepare is the user's own problem, whatever name it had."""
    rank = {"trailing": 1, "error": 2}
    now = _unparsed(harness)

    def worst(states, rel):
        return max((rank[s] for name, s in states.items() if _same_file(harness, name, rel)),
                   default=0)

    return sorted(rel for rel in planned if worst(now, rel) > worst(before, rel))


def prepare(parent, source, cwd=None):
    try:
        root, in_git = project_root(cwd)
    except ValueError as e:
        raise UsageError("%s; apply changes a project layer only" % e)
    described, raw, groups = load_source(source, root, in_git, cwd)
    harness = _harness(root, in_git)
    fresh, coverage = _lint(harness)
    guarded = guarded_files(harness, fresh, coverage)
    records = classify(raw, harness, fresh, coverage, guarded,
                       complete=described["kind"] != "issue")
    if described["kind"] == "issue" and any(r["private"] for r in records):
        described["title"] = None
    os.makedirs(parent, exist_ok=True)
    run = tempfile.mkdtemp(prefix="apply-", dir=parent)
    _write_json(os.path.join(run, inspection.STATE), {
        "root": root, "in_git": in_git, "source": described, "records": records,
        "lint": [_brief(f, harness, guarded) for f in fresh], "coverage": coverage,
        "guarded": guarded, "unparsed": _unparsed(harness)})
    path = os.path.join(run, FINDINGS)
    write_whole(path, _render(records, groups))
    return {"run": run, "source": described, "findings": path,
            "applicable": [r["id"] for r in records if r["status"] in APPLICABLE],
            "guarded": guarded,
            "counts": {s: sum(1 for r in records if r["status"] == s) for s in STATUSES}}


def _texts(value):
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _parse_plan(data):
    if not isinstance(data, dict):
        return [], [], ["%s: must be a JSON object" % PLAN]
    fixes, dropped, problems = [], [], []
    for key in ("fixes", "dropped"):
        if not isinstance(data.get(key, []), list):
            return [], [], ["%s: must be a list" % key]
    for i, fix in enumerate(data.get("fixes", []), 1):
        where = "fix %d" % i
        if not isinstance(fix, dict):
            problems.append("%s: must be an object" % where)
            continue
        fix = dict({"files": [], "delete": []}, **fix)
        found = []
        if not report.is_text(fix.get("title")):
            found.append("%s.title: must be a non-empty string" % where)
        if fix.get("action") not in report.ENUMS["action"]:
            found.append("%s.action: must be one of %s"
                         % (where, ", ".join(report.ENUMS["action"])))
        found += ["%s.%s: must be a list of strings" % (where, key)
                  for key in ("findings", "files", "delete") if not _texts(fix.get(key))]
        if not found and not fix["findings"]:
            found.append("%s.findings: names no finding" % where)
        if not found and not fix["files"] + fix["delete"]:
            found.append("%s: names no file to change" % where)
        if found:
            problems += found
            continue
        fixes.append({"number": i, "findings": fix["findings"],
                      "files": [report.normalize_file(p) for p in fix["files"]],
                      "delete": [report.normalize_file(p) for p in fix["delete"]]})
    for i, item in enumerate(data.get("dropped", [])):
        if isinstance(item, dict) and isinstance(item.get("finding"), str) \
                and report.is_text(item.get("reason")):
            dropped.append(item["finding"])
        else:
            problems.append("dropped[%d]: needs a finding and a reason" % i)
    return fixes, dropped, problems


def _assignment_problems(fixes, dropped, applicable):
    places = {}
    for fix in fixes:
        for fid in fix["findings"]:
            places.setdefault(fid, []).append("fix %d" % fix["number"])
    for fid in dropped:
        places.setdefault(fid, []).append("dropped")
    problems = ["%s: %s is not an applicable finding" % (names[0], fid)
                for fid, names in places.items() if fid not in applicable]
    problems += ["%s: is in %s; keep one" % (fid, " and ".join(names))
                 for fid, names in places.items() if len(names) > 1]
    return problems + ["%s: is in no fix and not in dropped" % fid
                       for fid in applicable if fid not in places]


def _real(harness, rel):
    return os.path.relpath(os.path.realpath(harness.abs(rel)), harness.root).replace(os.sep, "/")


def _symlink(root, rel):
    path = root
    for part in rel.split("/"):
        path = os.path.join(path, part)
        if os.path.islink(path):
            return True
    return False


def _linked_from(harness, rel):
    real = os.path.realpath(harness.abs(rel))
    return any(name != rel and os.path.realpath(harness.abs(name)) == real
               for name in harness.files)


def _may_create(rel):
    """File systems may ignore case, so .claude/Worktrees is the excluded directory too."""
    parts = rel.split("/")
    return parts[0] == ".claude" and len(parts) > 1 and parts[1].lower() not in EXCLUDED_DIRS


def _path_problem(rel, harness, guarded, baseline, deleting):
    problems = report.check_file("path", rel)
    if problems or os.path.normpath(rel).replace(os.sep, "/") != rel:
        return "is not a plain path relative to the project root"
    if _symlink(harness.root, rel):
        return "goes through a symlink; name the real file (%s)" % _real(harness, rel)
    for guard in _guards(harness, guarded, [rel]):
        return "must be changed by the user: %s %s" % (guard, guarded[guard])
    if rel in harness.files:
        return None
    exists = os.path.lexists(harness.abs(rel))
    if deleting:
        if not exists and rel in baseline.get("hashes", {}):
            return None
        return "is not a harness file, so it cannot be deleted"
    if exists and _linked_from(harness, rel):
        return None
    if exists and rel not in baseline.get("created", []):
        return "is not a harness file"
    return None if _may_create(rel) else "is outside the harness; new files go under .claude/"


def _is_committed(root, rel):
    """Compares contents, since git status says nothing about a file marked skip-worktree or
    assume-unchanged."""
    here = git(root, "hash-object", "--", rel)
    head = git(root, "rev-parse", "--verify", "--quiet", "HEAD:" + rel)
    return (here is not None and head is not None and here.returncode == head.returncode == 0
            and here.stdout.strip() == head.stdout.strip())


def _grants(rel):
    if any(p.search(rel) for p in GRANTING):
        return True
    return ".claude" in rel.split("/")[:-1] and not rel.endswith(READ_AS_TEXT)


def _dangling_links(harness):
    return [rel for rel in harness.candidates()
            if is_harness(rel, harness.in_git) and report.is_utf8(rel) and not harness.exists(rel)
            and os.path.islink(harness.abs(rel))]


def _unlisted_links(harness):
    """harness.files holds no symlink to a directory, such as .claude/skills, or to a file that
    does not exist yet."""
    out = _dangling_links(harness)
    for base, names, _ in os.walk(harness.abs(".claude")):
        if harness.rel(base) == ".claude":
            names[:] = [n for n in names if n not in EXCLUDED_DIRS]
        out += [harness.rel(os.path.join(base, n)) for n in names
                if os.path.islink(os.path.join(base, n))]
    if harness.in_git:
        out += [rel for rel in ls_files(harness.root, "--cached", "--others", "--exclude-standard")
                if ".claude" in rel.split("/")[1:] and os.path.islink(harness.abs(rel))
                and os.path.isdir(harness.abs(rel))]
    return out


def _names(harness, rel, links):
    """rel and the names symlinks in the harness give it, through its directory too: a plan has
    to name the real file, which can look harmless."""
    path, out = os.path.realpath(harness.abs(rel)), {rel}
    for name in set(harness.files) | set(SECRET_FILES) | set(links):
        target = os.path.realpath(harness.abs(name))
        if _same_file(harness, name, rel):
            out.add(name)
        elif path.startswith(target + os.sep):
            out.add(name + path[len(target):].replace(os.sep, "/"))
    return out


def _flags(harness, rel, tracked, links):
    flags = []
    if os.path.lexists(harness.abs(rel)):
        if not harness.in_git:
            flags.append("no_git")
        elif rel not in tracked:
            flags.append("untracked")
        elif not _is_committed(harness.root, rel):
            flags.append("uncommitted")
        if not is_harness(rel, harness.in_git):
            flags.append("shared_document")
    # CLAUDE.md can import a script that a hook runs.
    if ("shared_document" in flags and not rel.endswith(READ_AS_TEXT)
            or any(_grants(name) for name in _names(harness, rel, links))):
        flags.append("grants")
    return flags


def _backups(run):
    names = filter(None, map(BACKUP_DIR.match, os.listdir(run)))
    found = [(int(m.group(1) or 1), m.group(0)) for m in names]
    return [os.path.join(run, name) for _, name in sorted(found)]


def _back_up(run, harness, rel, number):
    """Never replaces a copy: when plan runs again, the file can hold newer text of the user's or
    an edit apply made, and nothing here can tell which."""
    source, parts = harness.abs(rel), rel.split("/")
    copies = [os.path.join(d, *parts) for d in _backups(run)]
    if inspection.sha256(source) in [inspection.sha256(c) for c in copies if os.path.exists(c)]:
        return
    while True:
        target = os.path.join(run, BACKUP if number == 1 else "%s-%d" % (BACKUP, number), *parts)
        if not os.path.lexists(target):
            break
        number += 1
    os.makedirs(os.path.dirname(target), exist_ok=True)
    os.replace(shutil.copy2(source, os.path.join(run, ".backup.tmp")), target)


def _watched(harness):
    """git does not list ignored SECRET_FILES. A file that is only imported may be a new import,
    not a new file, and the baseline cannot hold a name that is not UTF-8."""
    out = {rel for rel in harness.files if is_harness(rel, harness.in_git)}
    out.update(rel for rel in SECRET_FILES if harness.exists(rel))
    out.update(_dangling_links(harness))
    if harness.in_git:
        out.update(rel for rel in ls_files(harness.root, "--modified", "--others",
                                           "--exclude-standard")
                   if report.is_utf8(rel))
    return out


def _link_target(harness, rel):
    """None when rel is no symlink. The target's name may not be UTF-8, which JSON cannot hold."""
    if not _symlink(harness.root, rel):
        return None
    return _real(harness, rel).encode("utf-8", "backslashreplace").decode("utf-8")


def _first_state(harness):
    names = _watched(harness) | set(harness.files)
    targets = {rel: _link_target(harness, rel) for rel in names}
    return {"hashes": {rel: inspection.sha256(harness.abs(rel)) for rel in names},
            "links": {rel: target for rel, target in targets.items() if target is not None}}


def _outside_plan(harness, baseline, edited, planned):
    before, links = baseline["hashes"], baseline["links"]

    def changed(rel):
        if rel not in before or _link_target(harness, rel) != links.get(rel):
            return True
        if rel in links and any(_same_file(harness, rel, e) for e in edited):
            return False
        return inspection.sha256(harness.abs(rel)) != before[rel]

    return sorted(rel for rel in (set(before) | _watched(harness)) - planned if changed(rel))


def plan(run):
    state = inspection.load_state(run)
    baseline = load_json(os.path.join(run, BASELINE)) or {}
    fixes, dropped, problems = _parse_plan(_read_json(os.path.join(run, PLAN), PLAN))
    applicable = [r["id"] for r in state["records"] if r["status"] in APPLICABLE]
    if not problems:
        problems = _assignment_problems(fixes, dropped, applicable)
    harness = _harness(state["root"], state["in_git"])
    guarded = dict(state["guarded"], **guarded_files(harness, *_lint(harness, {"M3"})))
    paths = {}
    for fix in fixes:
        for key in ("files", "delete"):
            for rel in fix[key]:
                problem = _path_problem(rel, harness, guarded, baseline, key == "delete")
                if problem:
                    problems.append("fix %d: %s %s" % (fix["number"], rel, problem))
                else:
                    paths[rel] = None
        problems += ["fix %d: %s is in both files and delete" % (fix["number"], rel)
                     for rel in fix["files"] if rel in fix["delete"]]
    tracked = ls_files(harness.root, "--cached") if harness.in_git else set()
    links = _unlisted_links(harness)
    files = [{"path": rel, "exists": os.path.lexists(harness.abs(rel)),
              "flags": _flags(harness, rel, tracked, links)} for rel in paths]
    if not problems:
        accepted = baseline.get("accepted", 0) + 1
        for item in files:
            if item["exists"] and set(item["flags"]) & {"untracked", "uncommitted", "no_git"}:
                _back_up(run, harness, item["path"], accepted)
        created = {item["path"] for item in files if not item["exists"]}
        _write_json(os.path.join(run, BASELINE), dict(
            baseline or _first_state(harness), fixes=fixes, accepted=accepted,
            created=sorted(created | set(baseline.get("created", [])))))
    return {"problems": problems, "files": files, "backups": _backups(run)}


def _place(f):
    loc = f["locations"][0]
    return f["check"], loc["file"], without_positions(loc["quote"])


def _by_place(findings):
    out = collections.defaultdict(list)
    for f in findings:
        if f["check"] in POSITION_CHECKS:
            out[_place(f)].append(f)
    return out


def _judge_lint(records, before, after, coverage, harness):
    ids = {f["id"] for f in after}
    old, new = _by_place(before), _by_place(after)
    approved = collections.Counter(_place(r["finding"]) for r in records
                                   if r["check"] in POSITION_CHECKS)
    out = {}
    for r in records:
        check = r["check"]
        if check == "M1":
            out[r["id"]] = _judge_server(r["finding"], harness)
        elif coverage[check]["status"] != "ran":
            out[r["id"]] = "unchecked", "%s did not run: %s" % (check, coverage[check]["reason"])
        else:
            if check in POSITION_CHECKS:
                place = _place(r["finding"])
                gone = len(old[place]) - len(new[place]) >= approved[place]
            else:
                gone = r["id"] not in ids
            out[r["id"]] = (("gone", "lint no longer reports it") if gone else
                            ("remains", "lint still reports it"))
    return out


def _judge_server(finding, harness):
    try:
        active = m1_server_active(harness, finding)
    except Skip as e:
        return "unchecked", str(e)
    return (("remains", "the server is still configured and not disabled") if active else
            ("gone", "the server is no longer configured, or is disabled"))


def _appeared(before, after, coverage, harness, guarded):
    known = {f["id"] for f in before}
    found = [f for f in after if f["check"] not in POSITION_CHECKS + ("C13",)
             and f["id"] not in known]
    old = _by_place(before)
    for place, items in _by_place(after).items():
        extra = len(items) - len(old[place])
        if extra > 0:
            found += [f for f in items if f["id"] not in known][-extra:]
    split = {True: [], False: []}
    for f in found:
        split[coverage[f["check"]]["status"] == "ran"].append(_brief(f, harness, guarded))
    return split[True], split[False]


def _recheck_prompt(harness, records, files):
    sections = inspection.check_sections()
    lines = ["# harness-keeper recheck", ""] + inspection.instructions(
        harness.root, sections, "Recheck", sorted({r["check"] for r in records}))
    past = sorted({rel for r in records if inspection.CHECKS[r["check"]].needs == "git"
                   for rel in r["files"]})
    if past and harness.in_git:
        lines += inspection.history_section(past, inspection.histories(harness.root, past))
    lines += ["## Files", ""] + ["- `%s`" % rel for rel in files] + ["", "## Findings", ""]
    for r in records:
        f = r["finding"]
        lines += ["### %s" % r["id"], "", "- Check: %s" % r["check"],
                  "- Problem: %s" % report.one_line(f["title"]),
                  "- Evidence: %s" % report.one_line(f["evidence"])]
        for loc in f["locations"]:
            report.render_location(lines, dict(loc, line=None))
        lines.append("")
    return "\n".join(lines)


def _verdicts(path, records, judge):
    reply = load_json(path)
    items = reply.get("verdicts") if reply else None
    by_id = collections.defaultdict(list)
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and isinstance(item.get("finding"), str):
            by_id[item["finding"]].append(item)
    out = {}
    for r in records:
        given = by_id[r["id"]]
        if len(given) == 1 and given[0].get("verdict") in ("gone", "remains") \
                and report.is_text(given[0].get("reason")):
            out[r["id"]] = given[0]["verdict"], report.one_line(given[0]["reason"])
        else:
            out[r["id"]] = "unchecked", "the %s gave no usable verdict" % judge
    return out


def _judge_inspect(run, numbers, planned, records, harness, guarded):
    out, open_records = {}, []
    for r in records:
        guards = _guards(harness, guarded, r["files"])
        if guards:
            out[r["id"]] = "unchecked", "%s %s" % (guards[0], guarded[guards[0]])
        else:
            open_records.append(r)
    if not open_records:
        return out, []
    named = planned | {rel for r in open_records for rel in r["files"]}
    # A second round must not read the first round's reply.
    key = json.dumps([numbers, [(rel, inspection.sha256(harness.abs(rel)))
                                for rel in sorted(named)]])
    stem = os.path.join(run, "recheck-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:12])
    result = stem + ".result.json"
    if os.path.exists(result):
        out.update(_verdicts(result, open_records, "inspector"))
        return out, []
    files = [rel for rel in harness.files if not _guards(harness, guarded, [rel])]
    write_whole(stem + ".prompt.md", _recheck_prompt(harness, open_records, files))
    out.update((r["id"], ("pending", "an inspector has to judge it")) for r in open_records)
    return out, [{"agent": INSPECTOR, "prompt": stem + ".prompt.md", "result": result}]


def _reread(run, number, name):
    unit = probe.unit(run, "reread-%d-%s" % (number, name))
    return {"agent": probe.AGENT, "prompt": unit["prompt"], "result": unit["result"]}


def _absorb(run, state):
    waiting = []
    for ask in state["asks"]:
        units = [_reread(run, ask["number"], name) for name in ask["names"]]
        if not all(os.path.exists(u["result"]) for u in units):
            waiting.append(ask)
        elif "copies" in ask:
            texts = {sid: probe.skill_text(os.path.join(run, copy))
                     for sid, copy in ask["copies"].items()}
            given = [probe.check_answers(load_json(u["result"]), texts)[0] for u in units]
            for sid, key in ask["keys"].items():
                usable = all(sid in answers for answers in given)
                state["answers"][key] = [answers[sid] for answers in given] if usable else None
        else:
            found = _verdicts(units[0]["result"], [{"id": fid} for fid in ask["keys"]], "comparer")
            state["verdicts"].update((ask["keys"][fid], v) for fid, v in found.items())
    state["asks"] = waiting


def _ask_readers(run, state, records, harness, answer_keys):
    by_skill = collections.defaultdict(list)
    for r in records:
        by_skill[r["files"][0]].append(r)
    skills = sorted(by_skill)
    for i in range(0, len(skills), probe.BATCH_SKILLS):
        state["number"] += 1
        number, scenarios, paths = state["number"], [], {}
        ask = {"number": number, "keys": {}, "copies": {},
               "names": ["reader-%d" % n for n in range(1, report.READERS + 1)]}
        for n, rel in enumerate(skills[i:i + probe.BATCH_SKILLS], 1):
            key, copy = "skill-%d" % n, "skill-%d-%d.md" % (number, n)
            paths[key] = os.path.join(run, copy)
            digest = probe.snapshot(harness, rel, paths[key])
            for r in by_skill[rel]:
                sid = "scenario-%d" % (len(scenarios) + 1)
                scenarios.append({"id": sid, "skill": key,
                                  "situation": r["finding"]["probe"]["scenario"]})
                ask["copies"][sid] = copy
                ask["keys"][sid] = answer_keys[r["id"]] = "%s@%s" % (r["id"], digest)
        prompt = probe.reader_prompt(scenarios, paths)
        for name in ask["names"]:
            write_whole(_reread(run, number, name)["prompt"], prompt)
        state["asks"].append(ask)


def _ask_comparer(run, state, records, harness, others, answer_keys, verdict_keys):
    state["number"] += 1
    number, paths, items = state["number"], {}, []
    for r in records:
        rel, f = r["files"][0], r["finding"]
        if rel not in paths:
            paths[rel] = os.path.join(run, "skill-%d-%d.md" % (number, len(paths) + 1))
            probe.snapshot(harness, rel, paths[rel])
        items.append({"finding": r["id"], "skill": paths[rel], "problem": f["title"],
                      "quotes": [loc["quote"] for loc in f["locations"]],
                      "situation": f["probe"]["scenario"],
                      "answers": state["answers"][answer_keys[r["id"]]]})
    prompt = probe.judge_prompt(items, paths.values(), harness.root,
                                [rel for rel in others if rel not in paths])
    write_whole(_reread(run, number, "comparer")["prompt"], prompt)
    state["asks"].append({"number": number, "names": ["comparer"],
                          "keys": {r["id"]: verdict_keys[r["id"]] for r in records}})


def _judge_probe(run, records, harness, guarded):
    path = os.path.join(run, REREADS)
    state = load_json(path) or {"number": 0, "asks": [], "answers": {}, "verdicts": {}}
    _absorb(run, state)
    readable = [rel for rel in probe.markdown_files(harness)
                if not _guards(harness, guarded, [rel])]
    others = probe.settling_files(harness, readable)
    context = hashlib.sha256(json.dumps(
        [(rel, inspection.sha256(harness.abs(rel))) for rel in others]).encode("utf-8")).hexdigest()
    out, open_records, answer_keys, verdict_keys = {}, [], {}, {}
    for r in records:
        rel = r["files"][0]
        if not harness.exists(rel):
            out[r["id"]] = "unchecked", "%s no longer exists" % rel
        elif rel not in readable:
            guards = _guards(harness, guarded, [rel])
            out[r["id"]] = "unchecked", ("%s %s" % (guards[0], guarded[guards[0]]) if guards else
                                         "%s: %s" % (rel, probe.NOT_MARKDOWN))
        else:
            key = "%s@%s" % (r["id"], inspection.sha256(harness.abs(rel)))
            answer_keys[r["id"]], verdict_keys[r["id"]] = key, "%s@%s" % (key, context)
            open_records.append(r)
    asked = {key for ask in state["asks"] for key in ask["keys"].values()}
    unread, uncompared = [], []
    for r in open_records:
        key, verdict = answer_keys[r["id"]], state["verdicts"].get(verdict_keys[r["id"]])
        if verdict:
            status, reason = verdict
            count = probe.left_out(state["answers"][key])
            if status == "gone" and count:
                reason += " (%s left out)" % report.count_of(count, "assumption")
            out[r["id"]] = status, reason
            continue
        if key in state["answers"] and state["answers"][key] is None:
            out[r["id"]] = "unchecked", "the readers gave no usable answer"
            continue
        out[r["id"]] = "pending", "new readers have to judge it"
        (uncompared if key in state["answers"] else unread).append(r)
    new = [r for r in unread if answer_keys[r["id"]] not in asked]
    if new:
        _ask_readers(run, state, new, harness, answer_keys)
    fresh = [r for r in uncompared if verdict_keys[r["id"]] not in asked]
    if fresh and not unread:
        _ask_comparer(run, state, fresh, harness, others, answer_keys, verdict_keys)
    _write_json(path, state)
    wanted = {answer_keys[r["id"]] for r in unread} | {verdict_keys[r["id"]] for r in uncompared}
    units = [_reread(run, ask["number"], name) for ask in state["asks"]
             if wanted & set(ask["keys"].values()) for name in ask["names"]]
    return out, [u for u in units if not os.path.exists(u["result"])]


def verify(run, numbers):
    state = inspection.load_state(run)
    baseline = load_json(os.path.join(run, BASELINE))
    if baseline is None:
        raise UsageError("no plan was accepted in %s; run apply.py plan first" % run)
    by_number = {fix["number"]: fix for fix in baseline["fixes"]}
    numbers = sorted(set(numbers))
    unknown = [n for n in numbers if n not in by_number]
    if unknown:
        raise UsageError("the plan has no fix %s" % ", ".join(map(str, unknown)))
    fixes = [by_number[n] for n in numbers]
    records = {r["id"]: r for r in state["records"]}
    approved = [(fix["number"], records[fid]) for fix in fixes for fid in fix["findings"]]
    harness = _harness(state["root"], state["in_git"])
    after, coverage = _lint(harness)
    guarded = guarded_files(harness, after, coverage)
    verdicts = _judge_lint([r for _, r in approved if r["source"] == "lint"], state["lint"], after,
                           coverage, harness)
    edited = {rel for fix in fixes for rel in fix["files"]}
    planned = edited | {rel for fix in fixes for rel in fix["delete"]}
    inspected, inspectors = _judge_inspect(run, numbers, planned,
                                           [r for _, r in approved if r["source"] == "inspect"],
                                           harness, guarded)
    reread, rereaders = _judge_probe(run, [r for _, r in approved if r["source"] == "probe"],
                                     harness, guarded)
    verdicts.update(inspected)
    verdicts.update(reread)
    new, uncovered = _appeared(state["lint"], after, state["coverage"], harness, guarded)
    outside = _outside_plan(harness, baseline, edited, planned)
    # The harness leaves out a new file that git ignores.
    for rel in edited:
        if harness.exists(rel):
            harness.add(rel)
    return {"findings": [{"id": r["id"], "fix": n, "status": verdicts[r["id"]][0],
                          "reason": verdicts[r["id"]][1]} for n, r in approved],
            "new": new, "uncovered": uncovered, "outside_plan": outside,
            "broken": _broken(harness, planned, state["unparsed"]),
            "judges": inspectors + rereaders}


def main(argv, cwd=None):
    command, rest = argv[0] if argv else None, argv[1:]
    actions = {
        "prepare": (len(rest) == 2, lambda: prepare(rest[0], rest[1], cwd)),
        "plan": (len(rest) == 1, lambda: plan(rest[0])),
        "verify": (len(rest) > 1 and all(ISSUE_NUMBER.match(n) for n in rest[1:]),
                   lambda: verify(rest[0], [int(n) for n in rest[1:]])),
    }
    well_formed, compute = actions.get(command, (False, None))
    if not well_formed:
        return fail("usage: apply.py prepare DIR SOURCE | plan RUN | verify RUN N...")

    def action():
        inspection.emit(compute())
        return 0

    return inspection.guarded("apply", command, rest[0], action)


if __name__ == "__main__":
    report.exit_process(main(sys.argv[1:]))
