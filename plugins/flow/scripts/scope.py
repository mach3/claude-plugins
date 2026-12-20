#!/usr/bin/env python3
"""Find the base of the current task and the lines it changed.

usage: scope.py [--base REV [--head REV]]
  Run inside the repository. Without --base, the base is HEAD on the default
  branch, and the merge-base of HEAD with origin/<default> on any other branch.
  With --head, the changes are those between the base and that commit instead
  of the working tree.

Prints one JSON object:
  root            absolute path of the repository's top level
  default_branch  origin's default branch as default_branch() finds it; null
                  when --base is given
  head            the current branch, or null when HEAD is detached
  head_commit     full commit id of --head, or null without it
  base            full commit id of the base
  base_source     "given", "head" or "merge-base"
  files           changes between the base and the working tree, staged ones
                  included (or --head), one object each: path, status (git's letter),
                  old_path (renames and copies), binary, and hunks, the changed
                  lines on the new side as [start, count]
  untracked       untracked files that are not ignored; [] with --head
  warnings        reasons the merge-base may not be the task's base:
                  "detached", "upstream_not_default" (an upstream other
                  than origin/<default> or the branch's own origin/<head>)
  kinds           for every path in files (a rename under its new path) and
                  in untracked: {"added": [...], "deleted": [...]}, the sorted
                  kinds of its added and deleted lines, each one of "comment"
                  (a comment or blank line), "code", "test", "doc" or
                  "config". A path whose lines are not read (a deletion, a
                  binary file, a pure rename or mode change, an unreadable,
                  empty or over 1 MiB untracked file) gets its file's kind instead, under
                  "deleted" for a deletion, otherwise under "added" (and,
                  for a rename, its old path's kind under "deleted").
Paths are relative to root. On an error it prints a message to stderr, prints
no JSON, and exits 1: outside a git repository, when --base or --head REV is
not a commit, without --base when neither origin nor origin/HEAD names the
default branch, when origin/<default> has not been fetched, and when the
merge-base cannot be computed.
"""
import json
import os
import re
import stat
import subprocess
import sys
from fnmatch import fnmatchcase

# "Binary files ... differ" is matched as text, so git must not translate it.
GIT_ENV = dict(os.environ, LC_ALL="C")
HUNK = re.compile(rb"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")

COMMENT, CODE, TEST, DOC, CONFIG = "comment", "code", "test", "doc", "config"
# Larger untracked files are not read: every scope.py caller pays for the read.
MAX_READ_BYTES = 1024 * 1024
# ls-remote can hang on an unresponsive origin; time out rather than stall the skill.
LS_REMOTE_TIMEOUT_SECONDS = 20

# Every rule leans toward "code": a code line read as comment, test, doc or
# config makes /flow:polish skip a step that had something to check.
TEST_DIRS = {"test", "tests", "__tests__", "__mocks__"}
TEST_NAMES = ("test_*.py", "*_test.py", "*_test.go", "*_spec.rb", "conftest.py", "*.test.*",
              "*.spec.*", "*Test.java", "*Tests.swift")
DOC_EXTS = {".md", ".markdown", ".rst", ".adoc"}
CONFIG_EXTS = {".json", ".jsonc", ".json5", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
               ".properties", ".lock"}
HASH_CONFIG_NAMES = (".gitignore", ".gitattributes", ".editorconfig", ".npmrc", ".dockerignore",
                     ".env")
CONFIG_NAMES = {*HASH_CONFIG_NAMES, ".nvmrc", ".prettierrc"}

# Not a plain prefix: `*p = x` (Go) and `* {` (CSS) are code.
STAR = "*"
HASH = ("#",)
C_STYLE = ("//", "/*", STAR)
MARKERS = {
    **dict.fromkeys((".py", ".sh", ".bash", ".zsh", ".rb", ".pl", ".r", ".yaml", ".yml", ".toml",
                     ".cfg", ".conf", ".properties"), HASH),
    ".ini": ("#", ";"),
    **dict.fromkeys((".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs", ".java", ".kt",
                     ".swift", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".jsonc"), C_STYLE),
    ".php": ("#",) + C_STYLE,
    **dict.fromkeys((".css", ".scss", ".less"), ("/*", "*/")),
    **dict.fromkeys((".html", ".xml", ".vue", ".svg"), ("<!--",)),
    ".sql": ("--",),
    # Before "--", or `--[[` would read as a `[` directive like Rust's `#[`.
    ".lua": ("--[[", "--"),
}
NAME_MARKERS = dict.fromkeys(("Makefile", "Dockerfile", *HASH_CONFIG_NAMES), HASH)
# Text after a closed block comment, as in `/** @type {X} */ const x = 1;`, is
# not a comment. "#" maps to "*/" only in LANG_BLOCK_ENDS: in Python or YAML,
# `# src/**/*.py` is a whole comment.
BLOCK_ENDS = {"/*": "*/", "*/": "*/", STAR: "*/", "//": "*/", "<!--": "-->"}
LANG_BLOCK_ENDS = {".php": {"#": "*/"}, ".sql": {"--": "*/"}, ".lua": {"--[[": "]]", "--": "]]"}}
BLOCK_OPENS = {"*/": "/*", "-->": "<!--", "]]": "--[["}
DIRECTIVE_ATTACHED = ("!", "[", "/")
DIRECTIVE_WORDS = ("go:", "+build", "@ts-", "eslint", "prettier-ignore", "biome-ignore", "istanbul ",
                   "c8 ", "type:", "noqa", "pragma", "pylint:", "mypy:", "pyright:", "ruff:", "fmt:",
                   "isort:", "-*-", "vim:", "webpackChunkName")


class ScopeError(Exception):
    pass


def decode(raw):
    return raw.decode("utf-8", "replace")


def git(root, *args, env=GIT_ENV, timeout=None):
    result = subprocess.run(["git", *args], cwd=root, env=env, capture_output=True,
                            timeout=timeout, check=False)
    if result.returncode != 0:
        raise ScopeError(decode(result.stderr).strip() or "git %s failed" % args[0])
    return result.stdout


def git_text(root, *args, **kwargs):
    return decode(git(root, *args, **kwargs)).strip()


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


def is_binary(raw):
    return any(line.startswith(b"Binary files ") for line in raw.splitlines())


def extension(name):
    return os.path.splitext(name.lower())[1]


def file_kind(path):
    parts = path.split("/")
    name = parts[-1]
    if (any(part in TEST_DIRS for part in parts[:-1])
            or any(fnmatchcase(name, pattern) for pattern in TEST_NAMES)):
        return TEST
    ext = extension(name)
    if ext in DOC_EXTS:
        return DOC
    if ext in CONFIG_EXTS or name in CONFIG_NAMES:
        return CONFIG
    return CODE


def after_marker(text, marker):
    if marker == STAR:
        if text.startswith("*/"):
            return text[2:]
        if text == "*" or text.startswith("* "):
            return text[1:]
        return None
    return text[len(marker):] if text.startswith(marker) else None


def is_directive(rest):
    # TypeScript reads `/** @ts-ignore */` as a directive: its regex skips leading "*".
    return (rest.startswith(DIRECTIVE_ATTACHED)
            or rest.strip().lstrip("*").lstrip().startswith(DIRECTIVE_WORDS))


def closed_comment_kind(text, end, kind, markers):
    if end is None:
        return COMMENT
    _, closed, tail = text.partition(end)
    if not closed:
        return COMMENT
    tail = tail.strip()
    opener = BLOCK_OPENS[end]
    while tail.startswith(opener):
        body, closed, rest = tail[len(opener):].partition(end)
        if is_directive(body):
            return CODE
        if not closed:
            break
        tail = rest.strip()
    for marker in markers:
        rest = after_marker(tail, marker)
        if rest is not None and is_directive(rest):
            return CODE
    return kind if tail else COMMENT


def line_kind(line, kind, markers, ends):
    text = line.strip()
    if not text:
        return COMMENT
    for marker in markers:
        rest = after_marker(text, marker)
        if rest is not None:
            if is_directive(rest):
                return CODE
            return closed_comment_kind(text, ends.get(marker), kind, markers)
    return kind


def line_kinds(path, lines):
    kind = file_kind(path)
    if kind == DOC:
        return {DOC} if lines else set()
    name = path.split("/")[-1]
    ext = extension(name)
    markers = NAME_MARKERS.get(name) or MARKERS.get(ext, ())
    ends = dict(BLOCK_ENDS, **LANG_BLOCK_ENDS.get(ext, {}))
    return {line_kind(line, kind, markers, ends) for line in lines}


def parse_diff(raw):
    hunks, added, deleted = [], [], []
    in_hunk = False
    for line in raw.split(b"\n"):
        m = HUNK.match(line)
        if line.startswith(b"diff --git "):
            in_hunk = False
        elif m:
            in_hunk = True
            count = int(m.group(2)) if m.group(2) is not None else 1
            if count:
                hunks.append([int(m.group(1)), count])
        elif in_hunk and line.startswith(b"+"):
            added.append(decode(line[1:]))
        elif in_hunk and line.startswith(b"-"):
            deleted.append(decode(line[1:]))
    return hunks, added, deleted


def file_entry(root, revs, status, path, old_path):
    entry = {"path": path, "status": status, "binary": False, "hunks": []}
    added, deleted = set(), set()
    if old_path is not None:
        entry["old_path"] = old_path
    if status == "D":
        deleted.add(file_kind(path))
    else:
        paths = [literal(path)] + ([literal(old_path)] if old_path is not None else [])
        diff = git(root, "diff", "-U0", "--no-color", "--no-ext-diff", "--no-textconv", "-M",
                   *revs, "--", *paths)
        binary = is_binary(diff)
        entry["binary"] = binary
        if not binary:
            entry["hunks"], plus, minus = parse_diff(diff)
            added = line_kinds(path, plus)
            deleted = line_kinds(old_path or path, minus)
        if not added and not deleted:
            added = {file_kind(path)}
            if old_path is not None:
                deleted = {file_kind(old_path)}
    return entry, added, deleted


def untracked_kinds(root, raw_path, path):
    # decode() replaces bytes that are not UTF-8, so a decoded name may not exist.
    full = os.path.join(os.fsencode(root), raw_path)
    try:
        info = os.lstat(full)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_READ_BYTES:
            return {file_kind(path)}
        with open(full, "rb") as f:
            content = f.read()
    except OSError:
        return {file_kind(path)}
    if not content or b"\0" in content:
        return {file_kind(path)}
    return line_kinds(path, [decode(line) for line in content.splitlines()])


def commit_id(root, rev):
    return git_text(root, "rev-parse", "--verify", rev + "^{commit}")


def resolve_base(root, given, head, default):
    if given is not None:
        return commit_id(root, given), "given"
    if default is None:
        raise ScopeError("the default branch is unknown: origin did not answer and origin/HEAD "
                         "is not set; pass --base")
    if head == default:
        return git_text(root, "rev-parse", "HEAD"), "head"
    try:
        return git_text(root, "merge-base", "HEAD", "origin/" + default), "merge-base"
    except ScopeError as e:
        if git_ok(root, "rev-parse", "--verify", "--quiet", "refs/remotes/origin/" + default) is None:
            raise ScopeError("origin/%s is not in the local repository; fetch it first" % default)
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


def symref_branch(ls_remote_output):
    for line in ls_remote_output.splitlines():
        target, _, name = line.partition("\t")
        if name == "HEAD" and target.startswith("ref: refs/heads/"):
            return target[len("ref: refs/heads/"):]
    return None


def default_branch(root):
    """origin's default branch as `git ls-remote` reports it; when origin gives none (error,
    timeout, no HEAD symref), the branch the local origin/HEAD points to; otherwise None."""
    try:
        name = symref_branch(git_text(root, "ls-remote", "--symref", "origin", "HEAD",
                                      env=dict(GIT_ENV, GIT_TERMINAL_PROMPT="0"),
                                      timeout=LS_REMOTE_TIMEOUT_SECONDS))
    except (ScopeError, subprocess.TimeoutExpired):
        name = None
    if name:
        return name
    origin_head = git_ok(root, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD")
    return origin_head[len("refs/remotes/origin/"):] if origin_head else None


def scope(cwd, given=None, given_head=None):
    root = git_ok(cwd, "rev-parse", "--show-toplevel")
    if root is None:
        raise ScopeError("not inside a git repository")
    head = git_ok(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    default = None if given is not None else default_branch(root)

    base, source = resolve_base(root, given, head, default)
    head_commit = None if given_head is None else commit_id(root, given_head)
    revs = [base] if head_commit is None else [base, head_commit]
    changes = parse_name_status(git(root, "diff", "-z", "--name-status", "-M", *revs))
    untracked = [] if head_commit is not None else [
        (raw, decode(raw)) for raw in
        git(root, "ls-files", "-z", "--others", "--exclude-standard").split(b"\0") if raw]
    entries = [file_entry(root, revs, *c) for c in changes]
    path_kinds = [(entry["path"], added, deleted) for entry, added, deleted in entries]
    path_kinds += [(path, untracked_kinds(root, raw, path), set()) for raw, path in untracked]
    kinds = {}
    for path, added, deleted in path_kinds:
        current = kinds.setdefault(path, (set(), set()))
        current[0].update(added)
        current[1].update(deleted)
    return {
        "root": root,
        "default_branch": default,
        "head": head,
        "head_commit": head_commit,
        "base": base,
        "base_source": source,
        "files": [entry for entry, _, _ in entries],
        "untracked": [path for _, path in untracked],
        "warnings": warnings_for(root, head, default) if source == "merge-base" else [],
        "kinds": {path: {"added": sorted(added), "deleted": sorted(deleted)}
                  for path, (added, deleted) in kinds.items()},
    }


def main(argv):
    args = argv[1:]
    given = given_head = None
    if args[:1] == ["--base"] and len(args) == 2:
        given = args[1]
    elif args[:1] == ["--base"] and args[2:3] == ["--head"] and len(args) == 4:
        given, given_head = args[1], args[3]
    elif args:
        sys.stderr.write("usage: scope.py [--base REV [--head REV]]\n")
        return 2
    try:
        result = scope(".", given, given_head)
    except ScopeError as e:
        sys.stderr.write("scope.py: %s\n" % e)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
