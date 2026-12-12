#!/usr/bin/env python3
"""Find the base of the current task and the lines it changed.

usage: scope.py [--base REV]
  Run inside the repository. Without --base, the base is HEAD on the default
  branch, and the merge-base of HEAD with origin/<default> on any other branch.

Prints one JSON object:
  root            absolute path of the repository's top level
  default_branch  the branch origin/HEAD points to, or null
  head            the current branch, or null when HEAD is detached
  base            full commit id of the base
  base_source     "given", "head" or "merge-base"
  files           changes between the base and the working tree, staged ones
                  included, one object each: path, status (git's letter),
                  old_path (renames and copies), binary, and hunks, the changed
                  lines on the new side as [start, count]
  untracked       untracked files that are not ignored
  warnings        reasons the merge-base may not be the task's base:
                  "detached", "upstream_not_default" (an upstream other
                  than origin/<default> or the branch's own origin/<head>)
Paths are relative to root. On an error it prints a message to stderr, prints
no JSON, and exits 1: outside a git repository, when --base REV is not a commit,
without --base when origin/HEAD is not set, and when the merge-base cannot be
computed.
"""
import json
import os
import re
import subprocess
import sys

# "Binary files ... differ" is matched as text, so git must not translate it.
GIT_ENV = dict(os.environ, LC_ALL="C")
HUNK = re.compile(rb"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


class ScopeError(Exception):
    pass


def decode(raw):
    return raw.decode("utf-8", "replace")


def git(root, *args):
    result = subprocess.run(["git", *args], cwd=root, env=GIT_ENV, capture_output=True,
                            check=False)
    if result.returncode != 0:
        raise ScopeError(decode(result.stderr).strip() or "git %s failed" % args[0])
    return result.stdout


def git_text(root, *args):
    return decode(git(root, *args)).strip()


def git_ok(root, *args):
    try:
        return git_text(root, *args)
    except ScopeError:
        return None


def literal(path):
    return ":(literal)" + path


def parse_name_status(raw):
    fields = raw.split(b"\0")
    entries = []
    i = 0
    while i < len(fields) and fields[i]:
        status = decode(fields[i])
        if status[0] in "RC":
            entries.append((status[0], decode(fields[i + 2]), decode(fields[i + 1])))
            i += 3
        else:
            entries.append((status[0], decode(fields[i + 1]), None))
            i += 2
    return entries


def parse_hunks(raw):
    hunks = []
    for line in raw.splitlines():
        m = HUNK.match(line)
        if m:
            count = int(m.group(2)) if m.group(2) is not None else 1
            if count:
                hunks.append([int(m.group(1)), count])
    return hunks


def is_binary(raw):
    return any(line.startswith(b"Binary files ") for line in raw.splitlines())


def file_entry(root, base, status, path, old_path):
    entry = {"path": path, "status": status, "binary": False, "hunks": []}
    if old_path is not None:
        entry["old_path"] = old_path
    if status != "D":
        paths = [literal(path)] + ([literal(old_path)] if old_path is not None else [])
        diff = git(root, "diff", "-U0", "--no-color", "--no-ext-diff", "--no-textconv", "-M",
                   base, "--", *paths)
        binary = is_binary(diff)
        entry.update(binary=binary, hunks=[] if binary else parse_hunks(diff))
    return entry


def resolve_base(root, given, head, default):
    if given is not None:
        return git_text(root, "rev-parse", "--verify", given + "^{commit}"), "given"
    if default is None:
        raise ScopeError("origin/HEAD is not set, so the default branch is unknown; "
                         "pass --base or run `git remote set-head origin --auto`")
    if head == default:
        return git_text(root, "rev-parse", "HEAD"), "head"
    try:
        return git_text(root, "merge-base", "HEAD", "origin/" + default), "merge-base"
    except ScopeError as e:
        raise ScopeError("no merge-base of HEAD and origin/%s: %s" % (default, e))


def warnings_for(root, head, default):
    warnings = []
    if head is None:
        warnings.append("detached")
    else:
        upstream = git_ok(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name",
                          head + "@{upstream}")
        if upstream not in (None, "origin/" + default, "origin/" + head):
            warnings.append("upstream_not_default")
    return warnings


def default_branch(root):
    """The branch origin/HEAD points to, or None."""
    origin_head = git_ok(root, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD")
    return origin_head[len("refs/remotes/origin/"):] if origin_head else None


def scope(cwd, given=None):
    root = git_ok(cwd, "rev-parse", "--show-toplevel")
    if root is None:
        raise ScopeError("not inside a git repository")
    head = git_ok(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    default = default_branch(root)

    base, source = resolve_base(root, given, head, default)
    changes = parse_name_status(git(root, "diff", "-z", "--name-status", "-M", base))
    untracked = [decode(p) for p in
                 git(root, "ls-files", "-z", "--others", "--exclude-standard").split(b"\0") if p]
    return {
        "root": root,
        "default_branch": default,
        "head": head,
        "base": base,
        "base_source": source,
        "files": [file_entry(root, base, *c) for c in changes],
        "untracked": untracked,
        "warnings": warnings_for(root, head, default) if source == "merge-base" else [],
    }


def main(argv):
    args = argv[1:]
    given = None
    if args[:1] == ["--base"] and len(args) == 2:
        given = args[1]
    elif args:
        sys.stderr.write("usage: scope.py [--base REV]\n")
        return 2
    try:
        result = scope(".", given)
    except ScopeError as e:
        sys.stderr.write("scope.py: %s\n" % e)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
