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
      to RUN/backup/. Prints {"problems", "files": [{"path", "exists", "flags"}], "backup"}.
  apply.py verify RUN N...
      After the edits for the approved fixes N (numbered from 1), judge their findings again.
      Prints {"findings": [{"id", "fix", "status", "reason"}], "new", "uncovered",
      "outside_plan", "judge"}. While judge is not null, an inspector still has to answer the
      prompt it names; run the same command again once its reply is at the result path.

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
import report  # noqa: E402
from inspection import UsageError  # noqa: E402
from lint import build_draft, fail, project_root  # noqa: E402
from lint_checks import REGISTRY  # noqa: E402
from lint_checks.harness import (AGENT, COMMAND, EXCLUDED_DIRS, POSITION_CHECKS,  # noqa: E402
                                 SETTINGS, SKILL, Harness, Skip, git, inside, is_harness,
                                 load_json, ls_files, without_positions)
from lint_checks.mcp import SECRET_FILES, m1_server_active, unchecked_for_secrets  # noqa: E402

STATUSES = ("holds", "changed", "stale", "unchecked", "manual", "unjudged", "ablate", "invalid")
APPLICABLE = ("holds", "changed")
HELD_SECRET = "held a literal secret when this was found; run audit again for its other problems"
LINT_CHECKS = frozenset(name for name, _ in REGISTRY)
# File systems may ignore case, so .claude/Settings.json can be opened as settings.json.
GRANTING = [re.compile(p, re.IGNORECASE) for p in
            ["^%s$" % re.escape(rel) for rel in (".mcp.json",) + SETTINGS]
            + [p.pattern for p in (SKILL, COMMAND, AGENT)]]
ISSUE_NUMBER = re.compile(r"^[0-9]+$")
ISSUE_URL = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/issues/([0-9]+)/?$")
PLAN = "plan.json"
BASELINE = "baseline.json"
BACKUP = "backup"
FINDINGS = "findings.md"
NOT_GROUPED = "Not grouped"


def _write(path, text):
    """Whole or not at all, so that an interrupted run never leaves half a file for the next."""
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def _write_json(path, value):
    _write(path, json.dumps(value, ensure_ascii=False))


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
    if not ((source == "lint" and check in LINT_CHECKS)
            or (source == "inspect" and check in inspection.SEVERITY)):
        return ["%s: %s does not report %s" % (where, source, check)]
    kind = "code" if check in inspection.CODE_CHECKS else "file"
    for rel in report.finding_files(raw):
        if os.path.lexists(harness.abs(rel)) and not files.allowed(rel, kind):
            return ["%s: %s is not a file %s may report on" % (where, rel, check)]
    if source == "inspect" and any(len("".join(loc["quote"].split())) < inspection.MIN_QUOTE_CHARS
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
    if f["kind"] == "ablate_candidate" or check in inspection.ABLATE:
        return "ablate", "reading alone cannot show that it is safe to remove", []
    if check == "C13" and f["source"] == "lint":
        return "unjudged", "a similarity candidate inspect has not judged", []
    guards = _guards(harness, guarded, rels)
    if guards:
        return "manual", "; ".join("%s %s" % (g, guarded[g]) for g in guards), []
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
    """What may be stored or printed of a lint finding on any file. On a guarded file the
    evidence, suggestion and quote can repeat the secret; only POSITION_CHECKS quote a key."""
    hidden = f["check"] not in POSITION_CHECKS and _guards(harness, guarded,
                                                           report.finding_files(f))
    return {"id": f["id"], "check": f["check"], "title": f["title"],
            "locations": [{"file": loc["file"], "quote": None if hidden else loc["quote"]}
                          for loc in f["locations"]]}


def classify(raw_findings, harness, fresh, coverage, guarded):
    """One record per finding that is shown or cannot be used. finding is set only when it can be
    applied, and gone holds the locations whose quote is no longer there. inspect's own words
    can hold the secret of a file that is guarded, or that was when they were written (the
    source has an M3 finding on it), so they are left out."""
    files = inspection.Files(harness.root, harness.in_git, harness.files)
    fresh_by_id = {f["id"]: f for f in fresh}
    records, valid = [], {}
    for i, raw in enumerate(raw_findings):
        where = "findings[%d]" % i
        problems = _untrusted(raw, where, harness, files)
        if not problems:
            valid.setdefault(raw["id"], report.redact_finding(copy.deepcopy(raw)))
            continue
        fid = raw.get("id") if isinstance(raw, dict) else None
        known = isinstance(fid, str) and audit.FINDING_ID.match(fid)
        records.append({"id": fid if known else where, "check": None, "source": None, "files": [],
                        "title": None, "status": "invalid", "reason": "; ".join(problems),
                        "finding": None, "gone": []})
    held = {rel: HELD_SECRET for f in valid.values() if f["check"] == "M3"
            for rel in report.finding_files(f)}
    for f in report.shown(list(valid.values())):
        closed = guarded if f["source"] == "lint" else dict(held, **guarded)
        status, reason, gone = _classify(f, harness, files, closed, fresh_by_id, coverage)
        if status == "holds" and f["source"] == "lint":
            f = fresh_by_id[f["id"]]
        rels = report.finding_files(f)
        private = f["source"] != "lint" and _guards(harness, closed, rels)
        records.append({"id": f["id"], "check": f["check"], "source": f["source"], "files": rels,
                        "title": None if private else f["title"], "status": status,
                        "reason": reason, "finding": f if status in APPLICABLE else None,
                        "gone": gone})
    return records


def _private(records):
    return {r["id"] for r in records if r["title"] is None}


def _render(records, groups):
    by_id = {r["id"]: r for r in records if r["status"] in APPLICABLE}
    lines, left, sections = ["# Findings to fix", ""], dict(by_id), []
    for g in groups:
        items = [left.pop(fid) for fid in dict.fromkeys(g["findings"]) if fid in left]
        # Its title and reason were written from all its findings, a private one included.
        private_words = _private(records) & set(g["findings"])
        sections.append((NOT_GROUPED, "", items) if private_words else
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


def prepare(parent, source, cwd=None):
    try:
        root, in_git = project_root(cwd)
    except ValueError as e:
        raise UsageError("%s; apply changes a project layer only" % e)
    described, raw, groups = load_source(source, root, in_git, cwd)
    harness = _harness(root, in_git)
    fresh, coverage = _lint(harness)
    guarded = guarded_files(harness, fresh, coverage)
    records = classify(raw, harness, fresh, coverage, guarded)
    if described["kind"] == "issue" and _private(records):
        described["title"] = None
    os.makedirs(parent, exist_ok=True)
    run = tempfile.mkdtemp(prefix="apply-", dir=parent)
    _write_json(os.path.join(run, inspection.STATE), {
        "root": root, "in_git": in_git, "source": described, "records": records,
        "lint": [_brief(f, harness, guarded) for f in fresh], "coverage": coverage,
        "guarded": guarded})
    path = os.path.join(run, FINDINGS)
    _write(path, _render(records, groups))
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


def _symlink(root, rel):
    path = root
    for part in rel.split("/"):
        path = os.path.join(path, part)
        if os.path.islink(path):
            return True
    return False


def _may_create(rel):
    """File systems may ignore case, so .claude/Worktrees is the excluded directory too."""
    parts = rel.split("/")
    return parts[0] == ".claude" and len(parts) > 1 and parts[1].lower() not in EXCLUDED_DIRS


def _path_problem(rel, harness, guarded, baseline, deleting):
    problems = report.check_file("path", rel)
    if problems or os.path.normpath(rel).replace(os.sep, "/") != rel:
        return "is not a plain path relative to the project root"
    if _symlink(harness.root, rel):
        real = os.path.relpath(os.path.realpath(harness.abs(rel)), harness.root)
        return "goes through a symlink; name the real file (%s)" % real.replace(os.sep, "/")
    for guard in _guards(harness, guarded, [rel]):
        return "must be changed by the user: %s %s" % (guard, guarded[guard])
    if rel in harness.files:
        return None
    exists = os.path.lexists(harness.abs(rel))
    if deleting:
        if not exists and rel in baseline.get("hashes", {}):
            return None
        return "is not a harness file, so it cannot be deleted"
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
    return ".claude" in rel.split("/")[:-1] and not rel.endswith((".md", ".json"))


def _linked_directories(harness):
    """harness.files holds no symlink to a directory, such as .claude/skills."""
    out = []
    for base, names, _ in os.walk(harness.abs(".claude")):
        names[:] = [n for n in names if n not in EXCLUDED_DIRS]
        out += [harness.rel(os.path.join(base, n)) for n in names
                if os.path.islink(os.path.join(base, n))]
    return out


def _names(harness, rel):
    """rel and the names symlinks in the harness give it, through its directory too: a plan has
    to name the real file, which can look harmless."""
    path, out = os.path.realpath(harness.abs(rel)), {rel}
    for name in set(harness.files) | set(SECRET_FILES) | set(_linked_directories(harness)):
        target = os.path.realpath(harness.abs(name))
        if _same_file(harness, name, rel):
            out.add(name)
        elif path.startswith(target + os.sep):
            out.add(name + path[len(target):].replace(os.sep, "/"))
    return out


def _flags(harness, rel, tracked):
    flags = []
    if os.path.lexists(harness.abs(rel)):
        if not harness.in_git:
            flags.append("no_git")
        elif rel not in tracked:
            flags.append("untracked")
        elif not _is_committed(harness.root, rel):
            flags.append("uncommitted")
        if rel in harness.files and not is_harness(rel, harness.in_git):
            flags.append("shared_document")
    if any(_grants(name) for name in _names(harness, rel)):
        flags.append("grants")
    return flags


def _back_up(run, harness, rel):
    target = os.path.join(run, BACKUP, *rel.split("/"))
    if os.path.lexists(target):
        return
    os.makedirs(os.path.dirname(target), exist_ok=True)
    os.replace(shutil.copy2(harness.abs(rel), os.path.join(run, ".backup.tmp")), target)


def _watched(harness):
    """The files in which a change since plan can show: the harness itself, and in git whatever
    differs from the index. SECRET_FILES are named because git does not list them when they are
    ignored. A file that is only imported is left out: it may be a new import, not a new file."""
    out = {rel for rel in harness.files if is_harness(rel, harness.in_git)}
    out.update(rel for rel in SECRET_FILES if harness.exists(rel))
    if harness.in_git:
        out.update(ls_files(harness.root, "--modified", "--others", "--exclude-standard"))
    return out


def _digests(harness):
    return {rel: inspection.sha256(harness.abs(rel))
            for rel in _watched(harness) | set(harness.files)}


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
    files = [{"path": rel, "exists": os.path.lexists(harness.abs(rel)),
              "flags": _flags(harness, rel, tracked)} for rel in paths]
    backup = os.path.join(run, BACKUP)
    if not problems:
        for item in files:
            if item["exists"] and set(item["flags"]) & {"untracked", "uncommitted", "no_git"}:
                _back_up(run, harness, item["path"])
        created = {item["path"] for item in files if not item["exists"]}
        _write_json(os.path.join(run, BASELINE), {
            "hashes": baseline["hashes"] if baseline else _digests(harness),
            "created": sorted(created | set(baseline.get("created", []))), "fixes": fixes})
    return {"problems": problems, "files": files,
            "backup": backup if os.path.isdir(backup) else None}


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


def _recheck_prompt(root, records, files):
    sections = inspection.check_sections()
    lines = ["# harness-keeper recheck", "",
             "Project root: `%s`. Paths below are relative to it; read them with the Read tool "
             "at the root joined with the path." % root, "",
             sections["Recheck"], "", "## Checks", ""]
    for check in sorted({r["check"] for r in records}):
        lines += ["### %s" % check, "", sections[check], ""]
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


def _verdicts(path, records):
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
            out[r["id"]] = "unchecked", "the inspector gave no usable verdict"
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
        return out, None
    named = planned | {rel for r in open_records for rel in r["files"]}
    # A second round must not read the first round's reply.
    key = json.dumps([numbers, [(rel, inspection.sha256(harness.abs(rel)))
                                for rel in sorted(named)]])
    stem = os.path.join(run, "recheck-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:12])
    result = stem + ".result.json"
    if os.path.exists(result):
        out.update(_verdicts(result, open_records))
        return out, None
    files = [rel for rel in harness.files if not _guards(harness, guarded, [rel])]
    _write(stem + ".prompt.md", _recheck_prompt(harness.root, open_records, files))
    out.update((r["id"], ("pending", "an inspector has to judge it")) for r in open_records)
    return out, {"prompt": stem + ".prompt.md", "result": result}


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
    planned = {rel for fix in fixes for rel in fix["files"] + fix["delete"]}
    inspected, judge = _judge_inspect(run, numbers, planned,
                                      [r for _, r in approved if r["source"] == "inspect"],
                                      harness, guarded)
    verdicts.update(inspected)
    new, uncovered = _appeared(state["lint"], after, state["coverage"], harness, guarded)
    before = baseline["hashes"]
    outside = sorted(rel for rel in (set(before) | _watched(harness)) - planned
                     if rel not in before or inspection.sha256(harness.abs(rel)) != before[rel])
    return {"findings": [{"id": r["id"], "fix": n, "status": verdicts[r["id"]][0],
                          "reason": verdicts[r["id"]][1]} for n, r in approved],
            "new": new, "uncovered": uncovered, "outside_plan": outside, "judge": judge}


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
