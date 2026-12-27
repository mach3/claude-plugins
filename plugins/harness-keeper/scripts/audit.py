#!/usr/bin/env python3
"""The deterministic phases of /harness-keeper:audit, after inspection.py prepare and check.

usage:
  audit.py merge RUN [PROBE_RUN]
      Merge lint's and inspect's findings of the run directory RUN with those of the run
      directory PROBE_RUN that probe.py prepare made, look up the open GitHub issues that
      already carry findings, and write RUN/audit.json and RUN/findings.md (the findings that
      can be filed, to be grouped into RUN/groups.json). Prints {"findings", "fileable",
      "mode", "reason", "target"}.
  audit.py finish RUN
      Repair RUN/groups.json against the fileable findings, write one report under
      .claude/harness-keeper/reports/ and the issue drafts in <report stem>.issues/ beside it,
      and print the result.

Exit codes: merge exits 0, or 2 when it could not run. finish exits 0 when the report shows
no error finding, 1 when it shows one, and 2 when no report was written.

Filing modes: github (origin is on github.com and gh looked up its open issues), files (no
GitHub remote: Markdown drafts only), disabled (gh could not be used, or the drafts could not
be written: no drafts). Besides git, the only program started is gh, for read-only calls.
"""
import sys

# The plugin's hook allows `python3 <script>` only, so -B cannot be passed; without this,
# importing the checks writes __pycache__ into the installed plugin.
sys.dont_write_bytecode = True

import html  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402

import inspection  # noqa: E402
import probe  # noqa: E402
import report  # noqa: E402
from lint import fail  # noqa: E402
from lint_checks.harness import LOCAL_FILES, git, load_json  # noqa: E402

NOT_PROBED = "probe did not run"
ABLATE_REASON = "ablate is not available in this version"
TRUSTED = ("OWNER", "MEMBER", "COLLABORATOR")
BODY_MAX = 65536
AUDIT = "audit.json"
GROUPS = "groups.json"
FINDINGS = "findings.md"
NOT_GROUPED = "Not grouped"
BLOCK = re.compile(r"<details>\r?\n<summary>harness-keeper findings</summary>\r?\n\r?\n"
                   r"```json\r?\n([^\r\n]*)\r?\n```\r?\n\r?\n</details>")
GITHUB_ORIGIN = re.compile(r"^(?:https://(?:[^@/]+@)?github\.com/|(?:ssh://)?git@github\.com[:/])"
                           r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
FINDING_ID = re.compile(r"^[A-Z]+[0-9]+-[0-9a-f]{8}$")
JSON_ESCAPES = {"<": "\\u003c", ">": "\\u003e", "&": "\\u0026", "`": "\\u0060"}


class GhError(Exception):
    pass


def gh(*args):
    env = dict(os.environ, GH_HOST="github.com", GH_PROMPT_DISABLED="1")
    try:
        result = subprocess.run(["gh", *args], capture_output=True, env=env)
    except FileNotFoundError:
        raise GhError("gh is not installed")
    except OSError as e:
        raise GhError("gh cannot run: %s" % e)
    stderr = result.stderr.decode("utf-8", "replace").strip()
    if result.returncode != 0:
        raise GhError("gh %s failed: %s" % (args[0], stderr.splitlines()[0] if stderr
                                             else "exit %d" % result.returncode))
    return result.stdout.decode("utf-8", "replace")


def json_values(text):
    """gh api --paginate prints one JSON value per page."""
    decoder, values, i = json.JSONDecoder(), [], 0
    while True:
        while i < len(text) and text[i].isspace():
            i += 1
        if i == len(text):
            return values
        value, i = decoder.raw_decode(text, i)
        values.append(value)


def origin_repo(root, in_git):
    if not in_git:
        return "files", "not in a git repository", None
    result = git(root, "remote", "get-url", "origin")
    if result is None or result.returncode != 0:
        return "files", "no origin remote", None
    m = GITHUB_ORIGIN.match(os.fsdecode(result.stdout).strip())
    if not m:
        return "files", "origin is not on github.com", None
    return "github", None, "%s/%s" % m.groups()


def open_issues(repo):
    """Only trusted authors count: anyone else could paste a block to hide findings."""
    try:
        pages = json_values(gh("api", "--paginate",
                               "repos/%s/issues?state=open&per_page=100" % repo))
    except ValueError:
        raise GhError("gh api printed output that is not JSON")
    issues = []
    for page in pages:
        if not isinstance(page, list):
            raise GhError("gh api printed something other than a list of issues")
        for item in page:
            if (isinstance(item, dict) and "pull_request" not in item
                    and item.get("author_association") in TRUSTED
                    and isinstance(item.get("number"), int)):
                body = item.get("body")
                issues.append((item.get("number"), body if isinstance(body, str) else ""))
    return issues


def block_findings(text):
    data = json.loads(text)
    items = data.get("findings") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("no findings list")
    return [f for f in items if isinstance(f, dict) and isinstance(f.get("id"), str)
            and FINDING_ID.match(f["id"]) and isinstance(f.get("check"), str)
            and isinstance(f.get("locations"), list) and f["locations"]
            and all(isinstance(loc, dict) and isinstance(loc.get("file"), str)
                    for loc in f["locations"])]


def last_block(body):
    """The JSON text of the body's findings block, or None. Only the last block counts: audit
    puts its block at the end, and an earlier one may be a finding's quote of a harness file
    that holds such a block."""
    blocks = BLOCK.findall(body)
    return blocks[-1] if blocks else None


def lookup(findings, issues):
    by_id, by_place, unreadable = {}, {}, set()
    for number, body in issues:
        block = last_block(body)
        if block is None:
            continue
        try:
            items = block_findings(block)
        except ValueError:
            unreadable.add(number)
            continue
        for item in items:
            by_id.setdefault(item["id"], set()).add(number)
            by_place.setdefault((item["check"], report.finding_files(item)), set()).add(number)
    carried = {f["id"]: sorted(by_id[f["id"]]) for f in findings if f["id"] in by_id}
    similar = {}
    for f in findings:
        numbers = by_place.get((f["check"], report.finding_files(f)), set())
        if f["id"] not in carried and numbers:
            similar[f["id"]] = sorted(numbers)
    return carried, similar, sorted(unreadable)


def fileable(findings, carried, tracked, in_git):
    out = []
    for f in report.shown_defects(findings):
        files = set(report.finding_files(f))
        if f["id"] in carried:
            continue
        if (in_git and not files <= tracked) or (not in_git and files & set(LOCAL_FILES)):
            continue
        out.append(f["id"])
    return out


def _add_probe(draft, extras, root, probe_run):
    if probe_run is None:
        draft["coverage"] = draft["coverage"] + [
            {"check": check, "status": "skipped", "reason": NOT_PROBED} for check in probe.CHECKS]
        extras["unprobed"] = []
        return
    state, probed, more = probe.draft(probe_run)
    if state["root"] != root:
        raise inspection.UsageError("%s is a run on %s, not on %s"
                                    % (probe_run, state["root"], root))
    changed = sorted(set(extras["changed_files"]) | set(more["changed_files"]))
    draft["findings"] = draft["findings"] + probed["findings"]
    draft["coverage"] = draft["coverage"] + probed["coverage"]
    draft["scope"] = dict(draft["scope"], changed_during_run=changed,
                          probe=probed["scope"]["probe"])
    extras.update(dropped=extras["dropped"] + more["dropped"], changed_files=changed,
                  unprobed=more["unprobed"])


def merge(run, probe_run=None):
    state, files, draft, extras = inspection.merge(run)
    draft["producer"] = "audit"
    draft["scope"] = dict(draft["scope"], unavailable={"ablate": ABLATE_REASON})
    _add_probe(draft, extras, state["root"], probe_run)
    problems, findings, _ = report.prepare(draft)
    if problems:
        raise report.InvalidDraft(problems)
    mode, reason, repo = origin_repo(state["root"], state["in_git"])
    target, issues = None, []
    if mode == "github":
        try:
            visibility = gh("api", "repos/%s" % repo, "--jq", ".visibility").strip()
            issues = open_issues(repo)
            target = {"repo": repo, "visibility": visibility}
        except GhError as e:
            mode, reason = "disabled", str(e)
    carried, similar, unreadable = lookup(findings, issues)
    ids = fileable(findings, carried, files.tracked(), state["in_git"])
    by_id = {f["id"]: f for f in findings}
    audit = {"root": state["root"], "draft": draft, "extras": extras, "mode": mode,
             "reason": reason, "target": target, "carried": carried, "similar": similar,
             "unreadable": unreadable, "fileable": {fid: by_id[fid]["title"] for fid in ids}}
    with open(os.path.join(run, AUDIT), "w", encoding="utf-8") as f:
        json.dump(audit, f, ensure_ascii=False)
    lines = ["# Findings to group", ""]
    for fid in ids:
        report.render_finding(lines, by_id[fid])
    if not ids:
        lines += ["None.", ""]
    path = os.path.join(run, FINDINGS)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return {"findings": path, "fileable": len(ids), "mode": mode, "reason": reason,
            "target": target}


def _group_title(value):
    return report.one_line(value)[:report.GROUP_TITLE_MAX].strip()


def repair(raw, fileable_titles):
    held, groups, repairs = set(), [], []
    items = raw.get("groups") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        if fileable_titles:
            repairs.append("%s is missing or not {\"groups\": [...]}: each finding got a group "
                           "of its own" % GROUPS)
        items = []
    for i, g in enumerate(items):
        where = "groups[%d]" % i
        if not isinstance(g, dict):
            repairs.append("%s: not an object, dropped" % where)
            continue
        kept = []
        for fid in g.get("findings") if isinstance(g.get("findings"), list) else []:
            if not isinstance(fid, str) or fid not in fileable_titles:
                repairs.append("%s: dropped %s, not a finding to file"
                               % (where, json.dumps(fid, ensure_ascii=False)))
            elif fid in held:
                repairs.append("%s: dropped %s, already in an earlier group" % (where, fid))
            else:
                kept.append(fid)
                held.add(fid)
        if not kept:
            repairs.append("%s: no finding to file, dropped" % where)
            continue
        title = _group_title(g.get("title"))
        if not title:
            repairs.append("%s: no title given, the first finding's title is used" % where)
        elif title != g.get("title"):
            repairs.append("%s: title made one line of at most %d characters"
                           % (where, report.GROUP_TITLE_MAX))
        reason = g.get("reason")
        if not report.is_text(reason):
            repairs.append("%s: no reason given" % where)
            reason = NOT_GROUPED
        groups.append({"title": title or _group_title(fileable_titles[kept[0]]), "reason": reason,
                       "findings": kept})
    for fid, title in fileable_titles.items():
        if fid not in held:
            if items:
                repairs.append("%s was in no group: it got a group of its own" % fid)
            groups.append({"title": _group_title(title), "reason": NOT_GROUPED,
                           "findings": [fid]})
    return groups, repairs


LINKING = re.compile(r"(?<![\w/.-])@(?=\w)|#(?=[0-9])|\bGH(?=-[0-9])|\bgithub(?=\.com)",
                     re.IGNORECASE)
BACKTICKS = re.compile(r"`+")


def _code_spans(text):
    """Follows CommonMark: a backslash escapes only a run's first backtick, and only the next run
    of the same length closes a span; GitHub finds mentions in text an unclosed run leaves outside."""
    spans, pos = [], 0
    while True:
        run = BACKTICKS.search(text, pos)
        if run is None:
            return spans
        start = slash = run.start()
        while slash > pos and text[slash - 1] == "\\":
            slash -= 1
        if (start - slash) % 2:
            start += 1
        size = run.end() - start
        close = next((c for c in BACKTICKS.finditer(text, run.end())
                      if c.end() - c.start() == size), None) if size else None
        if close is None:
            pos = run.end()
        else:
            spans.append((start, close.end()))
            pos = close.end()


def _unlinked(text):
    """GitHub decodes entities before it finds mentions and references, so "&#64;" still
    notifies, and a github.com issue URL adds a cross-reference; a zero-width space after
    "@", "#", "GH" and "github" stops both (checked with GitHub's markdown API)."""
    return LINKING.sub(lambda m: m.group(0) + "\u200b", text)


def _text(value):
    """Code spans are kept as they are, since GitHub neither decodes entities nor finds
    mentions inside them."""
    text, out, pos = " ".join(str(value).split()), [], 0
    for start, end in _code_spans(text):
        out += [_unlinked(html.escape(text[pos:start], quote=False)), text[start:end]]
        pos = end
    out.append(_unlinked(html.escape(text[pos:], quote=False)))
    return "".join(out)


def _fence(text):
    runs = BACKTICKS.findall(text)
    return "`" * max(3, max((len(r) for r in runs), default=0) + 1)


def _finding_lines(f):
    lines = ["### %s: %s" % (f["id"], _text(f["title"])), "",
             "- Check: %s (%s)" % (f["check"], f["severity"])]
    for loc in f["locations"]:
        where = loc["file"] if loc.get("line") is None else "%s:%d" % (loc["file"], loc["line"])
        lines += ["- Location: %s" % _text(where), ""]
        if loc["quote"]:
            fence = _fence(loc["quote"])
            lines += [fence, loc["quote"], fence, ""]
    return lines + report.finding_details(f, _text) + [""]


def issue_block(envelope, findings):
    data = json.dumps(dict(envelope, findings=findings), ensure_ascii=True, separators=(",", ":"))
    for char, escape in JSON_ESCAPES.items():
        data = data.replace(char, escape)
    return ("<details>\n<summary>harness-keeper findings</summary>\n\n```json\n%s\n```\n\n"
            "</details>\n" % data)


def issue_body(reason, findings, envelope):
    lines = [_text(reason), ""]
    for f in findings:
        lines += _finding_lines(f)
    return "\n".join(lines) + "\n" + issue_block(envelope, findings)


def parts(group, by_id, envelope):
    out, too_long, current = [], [], []
    for fid in group["findings"]:
        f = by_id[fid]
        if len(issue_body(group["reason"], current + [f], envelope)) <= BODY_MAX:
            current.append(f)
        elif len(issue_body(group["reason"], [f], envelope)) > BODY_MAX:
            too_long.append(fid)
        else:
            out.append(current)
            current = [f]
    if current:
        out.append(current)
    titled = []
    for k, chunk in enumerate(out, 1):
        suffix = " (%d/%d)" % (k, len(out)) if len(out) > 1 else ""
        title = _unlinked(group["title"])
        title = title[:report.GROUP_TITLE_MAX - len(suffix)] + suffix
        titled.append((title, issue_body(group["reason"], chunk, envelope), chunk))
    return titled, too_long


def issues_dir(json_path):
    return os.path.splitext(json_path)[0] + ".issues"


def write_drafts(written_report, json_path, mode, similar):
    by_id = {f["id"]: f for f in written_report["findings"]}
    envelope = {key: written_report[key]
                for key in ("schema_version", "producer", "generated_at", "plugin_commit")}
    envelope["repo"] = {key: written_report["repo"][key] for key in ("head", "dirty")}
    final = issues_dir(json_path)
    tmp = tempfile.mkdtemp(prefix=".tmp-", dir=os.path.dirname(json_path))
    drafts, too_long = [], []
    try:
        for group in written_report["groups"]:
            chunks, long_ids = parts(group, by_id, envelope)
            too_long += long_ids
            for title, body, chunk in chunks:
                n = len(drafts) + 1
                with open(os.path.join(tmp, "%d.md" % n), "w", encoding="utf-8") as f:
                    f.write("# %s\n\n%s" % (title, body))
                payload = None
                if mode == "github":
                    payload = os.path.join(final, "%d.json" % n)
                    with open(os.path.join(tmp, "%d.json" % n), "w", encoding="utf-8") as f:
                        json.dump({"title": title, "body": body}, f, ensure_ascii=False)
                ids = [c["id"] for c in chunk]
                drafts.append({
                    "md": os.path.join(final, "%d.md" % n), "payload": payload,
                    "title": title, "findings": ids,
                    "similar": {fid: similar[fid] for fid in ids if fid in similar}})
        os.rename(tmp, final)
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return drafts, too_long


def finish(run):
    audit = load_json(os.path.join(run, AUDIT))
    if audit is None:
        raise inspection.UsageError("%s is not a run directory merged by audit.py merge" % run)
    groups, repairs = repair(load_json(os.path.join(run, GROUPS)), audit["fileable"])
    draft = dict(audit["draft"], groups=groups, scope=dict(
        audit["draft"]["scope"], filing={k: audit[k] for k in
                                         ("mode", "reason", "target", "carried", "unreadable")}))
    written = report.write_report(draft, cwd=audit["root"])
    drafts, too_long, mode, reason = [], [], audit["mode"], audit["reason"]
    if mode != "disabled":
        try:
            drafts, too_long = write_drafts(load_json(written["json"]), written["json"], mode,
                                            audit["similar"])
        except OSError as e:
            mode, reason = "disabled", "cannot write the drafts: %s" % e
    out = {"json": written["json"], "markdown": written["markdown"],
           "counts": report.counts(written["findings"]), **audit["extras"],
           "repairs": repairs, "mode": mode, "reason": reason, "target": audit["target"],
           "drafts": drafts, "too_long": too_long, "carried": audit["carried"],
           "unreadable": audit["unreadable"]}
    return out, written, audit["root"]


def main(argv):
    if not (len(argv) == 2 and argv[0] in ("merge", "finish")
            or len(argv) == 3 and argv[0] == "merge"):
        return fail("usage: audit.py merge RUN [PROBE_RUN] | finish RUN")
    command, path = argv[:2]
    probe_run = argv[2] if len(argv) == 3 else None
    if probe_run is not None and not os.path.isabs(probe_run):
        return fail("merge needs absolute paths, got %r" % probe_run)

    def action():
        if command == "merge":
            inspection.emit(merge(path, probe_run))
            return 0
        out, written, root = finish(path)
        return report.deliver(out, written, root, also=[issues_dir(written["json"])])

    return inspection.guarded("audit", command, path, action)


if __name__ == "__main__":
    report.exit_process(main(sys.argv[1:]))
