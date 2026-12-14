#!/usr/bin/env python3
"""Find the source checkout's files that the current worktree ignores, and copy them.

Run inside a linked worktree. Git runs only in the current worktree: the source
checkout is read as plain files, and `git check-ignore` in the worktree decides
what is ignored, so a copied file stays ignored here.

usage:
  worktree_files.py scan [--source PATH]
      Print one JSON object:
        source, worktree    absolute paths
        candidates          [{path, size, status, sha256, newer, summary, flags}]
                            status: new | same | differs | blocked
                            newer: "source" | "worktree" | "same" for differs, else null
                            summary: masked difference for differs, else null;
                              {kind: "large"} when either side is over 1 MiB
                            flags: {points_to_source, shared_resource} key names for
                            a file named like .env or *.env that parses, else null
        skipped             [{path, reason}]
        not_ignored_here    {paths (at most 50), count}: untracked source files the
                            worktree does not ignore and does not have
  worktree_files.py copy [--source PATH] PATH...
      Create the given `new` files; `same` ones are left alone.
  worktree_files.py copy [--source PATH] --overwrite PATH --expect SHA256
      Replace one `differs` file, after backing up the worktree's copy into
      <git-dir>/worktree-setup/backup/<UTC timestamp>/. The new contents are staged
      in <git-dir>/worktree-setup/tmp/, never in the working tree.
  copy prints {copied, unchanged, backups: [{path, backup}], errors: [{path, error}]}
  and exits 0 even with errors. It refuses the whole call, writing nothing and
  exiting 1, when a path is not a current candidate exactly as scan prints it, is
  blocked, is differs without --overwrite (or new with it), or the source no
  longer matches --expect. --overwrite on a same path reports it unchanged.

The source is the repository's main worktree, or --source: another worktree of
the same repository. Exits 1 with a message outside a git repository, in the
source itself, when the main worktree is bare and --source is missing, or when
--source is not a worktree of this repository; exits 2 on a usage error.
Values and lines of the files are never printed.
"""
import argparse
import datetime
import difflib
import errno
import filecmp
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata

SKIP_DIRS = frozenset({
    "node_modules", "bower_components", ".venv", "venv", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".tox", ".nox", "dist", "build", "out", "target", "coverage",
    ".nyc_output", ".next", ".nuxt", ".svelte-kit", ".output", ".turbo", ".parcel-cache",
    ".cache", ".gradle", ".terraform", ".wrangler", "vendor", "Pods", "DerivedData",
    ".dart_tool", ".direnv", ".angular", ".expo", ".pnpm-store",
})
MAX_DIR_FILES = 200
NOT_IGNORED_SHOWN = 50
TEMP_PREFIX = ".worktree-setup-tmp-"
STALE_TEMP_SECONDS = 3600
SUMMARY_LIMIT = 1024 * 1024
CHUNK = 1024 * 1024
KEY_LINE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_.]*)\s*=(.*)$")
COMMENT_AFTER_QUOTE = re.compile(r"\s*(?:\s#.*)?$")
SHARED_SEGMENTS = frozenset({"PORT", "DATABASE", "DB"})


class SetupError(Exception):
    pass


def nfc(path):
    return unicodedata.normalize("NFC", path)


def git(cwd, *args, data=None):
    return subprocess.run(["git", *args], cwd=cwd, input=data, capture_output=True, check=False)


def git_out(cwd, *args):
    r = git(cwd, *args)
    return r.stdout.decode("utf-8", "surrogateescape").strip() if r.returncode == 0 else None


class Context:

    def __init__(self, source_arg):
        root = git_out(os.getcwd(), "rev-parse", "--show-toplevel")
        if root is None:
            raise SetupError("not inside a git repository")
        self.worktree = os.path.realpath(root)
        self.source, self.source_names = self._source(source_arg)
        r = git(self.worktree, "ls-files", "-z")
        if r.returncode != 0:
            raise SetupError("git ls-files failed: %s" % r.stderr.decode().strip())
        self.tracked = {nfc(p.decode("utf-8", "surrogateescape"))
                        for p in r.stdout.split(b"\0") if p}

    def _source(self, source_arg):
        r = git(self.worktree, "worktree", "list", "--porcelain", "-z")
        if r.returncode != 0:
            raise SetupError("git worktree list failed: %s" % r.stderr.decode().strip())
        entries, current = [], {}
        for field in r.stdout.decode("utf-8", "surrogateescape").split("\0"):
            if not field:
                if current:
                    entries.append(current)
                current = {}
                continue
            key, _, value = field.partition(" ")
            current[key] = value
        if current:
            entries.append(current)
        checkouts = [e["worktree"] for e in entries if "bare" not in e]
        others = [p for p in checkouts if os.path.realpath(p) != self.worktree]
        if source_arg is not None:
            wanted = os.path.realpath(source_arg)
            match = [p for p in checkouts if os.path.realpath(p) == wanted]
            if not match:
                raise SetupError("--source %s is not a worktree of this repository; choose one of: %s"
                                 % (source_arg, ", ".join(others) or "(none)"))
            chosen = match[0]
        elif "bare" in entries[0]:
            raise SetupError("the main worktree is bare; pass --source with one of: %s"
                             % (", ".join(others) or "(none)"))
        else:
            chosen = entries[0]["worktree"]
        source = os.path.realpath(chosen)
        if source == self.worktree:
            raise SetupError("this is the source checkout itself; run inside another worktree")
        return source, {source, chosen}

    def ignored(self, paths):
        if not paths:
            return {}
        result = self._check_ignore(paths)
        if result is not None:
            return result
        found = {}
        for p in paths:
            one = self._check_ignore([p])
            found[p] = None if one is None else one[p]
        return found

    def _check_ignore(self, paths):
        r = git(self.worktree, "check-ignore", "--stdin", "-z", "-v", "-n",
                data=b"".join(p.encode("utf-8", "surrogateescape") + b"\0" for p in paths))
        if r.returncode not in (0, 1):
            return None
        fields = r.stdout.split(b"\0")
        records = [fields[i:i + 4] for i in range(0, len(fields) - 3, 4)]
        if len(records) != len(paths):
            return None
        return {p: bool(rec[2]) and not rec[2].startswith(b"!")
                for p, rec in zip(paths, records)}


def excluded_reason(path):
    name = os.path.basename(path)
    if os.path.lexists(os.path.join(path, ".git")):
        return "nested repository or worktree"
    if name in SKIP_DIRS:
        return "dependency, build or cache directory"
    try:
        with open(os.path.join(path, ".gitignore"), encoding="utf-8", errors="replace") as f:
            rules = [line.strip() for line in f if line.strip() and not line.startswith("#")]
    except OSError:
        return None
    return "ignores itself" if rules == ["*"] else None


def expand(ctx, rel_dir):
    files, skipped = [], []
    base = os.path.join(ctx.source, rel_dir)

    def unreadable(e):
        skipped.append({"path": os.path.relpath(e.filename, ctx.source) + "/",
                        "reason": "unreadable: %s" % (e.strerror or e)})

    for directory, dirnames, filenames in os.walk(base, onerror=unreadable):
        kept = []
        for name in sorted(dirnames):
            full = os.path.join(directory, name)
            rel = os.path.relpath(full, ctx.source)
            if not is_real_dir(full):
                filenames.append(name)
                continue
            if name == ".git":
                continue
            reason = excluded_reason(full)
            if reason:
                skipped.append({"path": rel + "/", "reason": reason})
            else:
                kept.append(name)
        dirnames[:] = kept
        for name in sorted(filenames):
            rel = os.path.relpath(os.path.join(directory, name), ctx.source)
            if nfc(rel) in ctx.tracked:
                continue
            files.append(rel)
            if len(files) > MAX_DIR_FILES:
                return files, skipped, True
    return files, skipped, False


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def as_text(data):
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def is_dotenv_name(path):
    name = os.path.basename(path)
    return name.startswith(".env") or name.endswith(".env")


def closes(text, quote):
    for i, ch in enumerate(text):
        if ch == quote and (i == 0 or text[i - 1] != "\\") and COMMENT_AFTER_QUOTE.match(text[i + 1:]):
            return True
    return False


def parse_dotenv(text):
    lines = [line.rstrip("\r") for line in text.split("\n")]
    values, i = {}, 0
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        if not line or line.startswith("#"):
            continue
        m = KEY_LINE.match(line)
        if not m:
            return None
        key, value = m.group(1), m.group(2)
        opened = value.lstrip()[:1]
        if opened in ("'", '"') and not closes(value.lstrip()[1:], opened):
            parts = [value]
            while True:
                if i >= len(lines):
                    return None
                parts.append(lines[i])
                i += 1
                if closes(parts[-1], opened):
                    break
            value = "\n".join(parts)
        values[key] = value
    return values


def summary(source, dest, source_text, source_values):
    if max(os.path.getsize(source), os.path.getsize(dest)) > SUMMARY_LIMIT:
        return {"kind": "large"}
    dst = as_text(read_bytes(dest))
    if source_text is None or dst is None:
        return {"kind": "binary"}
    old = parse_dotenv(dst) if source_values is not None else None
    if old is not None:
        return {"kind": "dotenv",
                "added_keys": sorted(set(source_values) - set(old)),
                "removed_keys": sorted(set(old) - set(source_values)),
                "changed_keys": sorted(k for k in set(source_values) & set(old)
                                       if source_values[k] != old[k])}
    added = removed = 0
    matcher = difflib.SequenceMatcher(None, dst.splitlines(), source_text.splitlines(),
                                      autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            removed += i2 - i1
            added += j2 - j1
    return {"kind": "text", "added_lines": added, "removed_lines": removed}


def flags(ctx, values):
    return {
        "points_to_source": sorted(k for k, v in values.items()
                                   if any(name in v for name in ctx.source_names)),
        "shared_resource": sorted(k for k in values
                                  if k.upper() == "COMPOSE_PROJECT_NAME"
                                  or SHARED_SEGMENTS & set(k.upper().split("_"))),
    }


def worktree_obstacle(ctx, rel_dir):
    # git check-ignore refuses any path beyond a symlink, so these are found first.
    current = ctx.worktree
    for part in [p for p in rel_dir.split("/") if p]:
        current = os.path.join(current, part)
        if not os.path.lexists(current):
            return None
        if not is_real_dir(current):
            return os.path.relpath(current, ctx.worktree)
    return None


def is_real_dir(path):
    return stat.S_ISDIR(os.lstat(path).st_mode)


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def candidate(ctx, path):
    src = os.path.join(ctx.source, path)
    dest = os.path.join(ctx.worktree, path)
    size = os.stat(src).st_size
    data = read_bytes(src) if size <= SUMMARY_LIMIT else None
    text = as_text(data) if data is not None else None
    values = parse_dotenv(text) if text is not None and is_dotenv_name(path) else None
    entry = {"path": path, "size": size, "status": "new",
             "sha256": hashlib.sha256(data).hexdigest() if data is not None else file_sha256(src),
             "newer": None, "summary": None,
             "flags": flags(ctx, values) if values is not None else None}
    if worktree_obstacle(ctx, os.path.dirname(path)):
        entry["status"] = "blocked"
    elif os.path.lexists(dest):
        if not stat.S_ISREG(os.lstat(dest).st_mode):
            entry["status"] = "blocked"
        elif filecmp.cmp(src, dest, shallow=False):
            entry["status"] = "same"
        else:
            entry["status"] = "differs"
            entry["summary"] = summary(src, dest, text, values)
            a, b = os.stat(src).st_mtime, os.stat(dest).st_mtime
            entry["newer"] = "source" if a > b else "worktree" if b > a else "same"
    return entry


def skip_reason(ctx, path):
    full = os.path.join(ctx.source, path)
    mode = os.lstat(full).st_mode
    if stat.S_ISLNK(mode):
        return "symlink to %s" % os.readlink(full)
    if not stat.S_ISREG(mode):
        return "not a regular file"
    return None


def scan(ctx):
    candidates, skipped, not_ignored = [], [], []

    def add_file(path):
        try:
            reason = skip_reason(ctx, path)
            entry = None if reason else candidate(ctx, path)
        except OSError as e:
            reason = "unreadable: %s" % (e.strerror or e)
        if reason:
            skipped.append({"path": path, "reason": reason})
        else:
            candidates.append(entry)

    level = [""]
    while level:
        queries, excluded = [], {}
        for rel_dir in level:
            try:
                with os.scandir(os.path.join(ctx.source, rel_dir)) as it:
                    entries = sorted(it, key=lambda e: e.name)
            except OSError as e:
                if not rel_dir:
                    raise SetupError("cannot read the source checkout %s: %s"
                                     % (ctx.source, e.strerror or e))
                skipped.append({"path": rel_dir + "/", "reason": "unreadable: %s" % (e.strerror or e)})
                continue
            for entry in entries:
                if entry.name == ".git":
                    continue
                rel = os.path.join(rel_dir, entry.name)
                if entry.is_dir(follow_symlinks=False):
                    here = os.path.join(ctx.worktree, rel)
                    if os.path.lexists(here) and not is_real_dir(here):
                        skipped.append({"path": rel + "/", "reason":
                                        "%s is a symlink or a file in the worktree" % rel})
                        continue
                    reason = excluded_reason(entry.path)
                    if reason:
                        excluded[rel + "/"] = reason
                    queries.append(rel + "/")
                elif nfc(rel) not in ctx.tracked:
                    queries.append(rel)
        answers = ctx.ignored(queries)
        level = []
        for query in queries:
            answer = answers[query]
            if answer is None:
                skipped.append({"path": query, "reason": "check-ignore failed"})
            elif query in excluded:
                if answer:
                    skipped.append({"path": query, "reason": excluded[query]})
            elif query.endswith("/"):
                if not answer:
                    level.append(query[:-1])
                    continue
                files, inner, overflow = expand(ctx, query[:-1])
                if overflow:
                    skipped.append({"path": query, "reason": "more than %d files" % MAX_DIR_FILES})
                    continue
                skipped.extend(inner)
                for path in files:
                    add_file(path)
            elif answer:
                add_file(query)
            elif not os.path.lexists(os.path.join(ctx.worktree, query)):
                not_ignored.append(query)
    not_ignored.sort()
    return {
        "source": ctx.source,
        "worktree": ctx.worktree,
        "candidates": sorted(candidates, key=lambda c: c["path"]),
        "skipped": sorted(skipped, key=lambda s: s["path"]),
        "not_ignored_here": {"paths": not_ignored[:NOT_IGNORED_SHOWN], "count": len(not_ignored)},
    }


def check_candidate(ctx, path):
    if os.path.isabs(path) or os.path.normpath(path) != path or ".." in path.split("/"):
        raise SetupError("%s is not a normalized relative path" % path)
    parts = path.split("/")
    ancestors = ["/".join(parts[:i]) for i in range(1, len(parts))]
    for rel in ancestors:
        full = os.path.join(ctx.source, rel)
        if os.path.basename(full) == ".git" or not os.path.lexists(full) or not is_real_dir(full):
            raise SetupError("%s: %s is not a directory in the source" % (path, rel))
        reason = excluded_reason(full)
        if reason:
            raise SetupError("%s: %s is skipped (%s)" % (path, rel, reason))
    obstacle = worktree_obstacle(ctx, os.path.dirname(path))
    if obstacle:
        raise SetupError("%s: %s is a symlink or a file in the worktree" % (path, obstacle))
    if not os.path.lexists(os.path.join(ctx.source, path)):
        raise SetupError("%s does not exist in the source" % path)
    reason = skip_reason(ctx, path)
    if reason:
        raise SetupError("%s is skipped (%s)" % (path, reason))
    if nfc(path) in ctx.tracked:
        raise SetupError("%s is tracked in this worktree" % path)
    queries = [a + "/" for a in ancestors] + [path]
    answers = ctx.ignored(queries)
    if any(answers[q] is None for q in queries):
        raise SetupError("%s: check-ignore failed" % path)
    top = next((q for q in queries if answers[q]), None)
    if top is None:
        raise SetupError("%s is not ignored in this worktree" % path)
    if top.endswith("/") and expand(ctx, top[:-1])[2]:
        raise SetupError("%s: %s holds more than %d files" % (path, top, MAX_DIR_FILES))
    try:
        return candidate(ctx, path)
    except OSError as e:
        raise SetupError("%s cannot be read: %s" % (path, e.strerror or e))


def write_verified(fd, target, src, sha256):
    h = hashlib.sha256()
    with os.fdopen(fd, "wb") as out, open(src, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
            out.write(chunk)
    shutil.copymode(src, target)
    return h.hexdigest() == sha256


CHANGED_WHILE_COPYING = "changed in the source while copying; scan again"


def write_new(ctx, path, sha256, result):
    src = os.path.join(ctx.source, path)
    dest = os.path.join(ctx.worktree, path)
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        result["errors"].append({"path": path, "error": "appeared in the worktree before copying"})
        return
    except OSError as e:
        result["errors"].append({"path": path, "error": str(e)})
        return
    try:
        matches = write_verified(fd, dest, src, sha256)
    except BaseException as e:
        os.unlink(dest)
        if not isinstance(e, OSError):
            raise
        result["errors"].append({"path": path, "error": str(e)})
        return
    if not matches:
        os.unlink(dest)
        result["errors"].append({"path": path, "error": CHANGED_WHILE_COPYING})
        return
    result["copied"].append(path)


def remove_stale_temps(directory):
    cutoff = time.time() - STALE_TEMP_SECONDS
    for entry in os.scandir(directory):
        if entry.name.startswith(TEMP_PREFIX) and entry.stat(follow_symlinks=False).st_mtime < cutoff:
            os.unlink(entry.path)


def overwrite(ctx, path, sha256, result):
    src = os.path.join(ctx.source, path)
    dest = os.path.join(ctx.worktree, path)
    git_dir = git_out(ctx.worktree, "rev-parse", "--absolute-git-dir")
    if git_dir is None:
        result["errors"].append({"path": path, "error": "backup failed: cannot find the "
                                 "worktree's git directory"})
        return
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup = os.path.join(git_dir, "worktree-setup", "backup", stamp, path)
    try:
        os.makedirs(os.path.dirname(backup), exist_ok=True)
        shutil.copy2(dest, backup)
    except OSError as e:
        result["errors"].append({"path": path, "error": "backup to %s failed: %s" % (backup, e)})
        return
    result["backups"].append({"path": path, "backup": backup})
    # The temp file holds the new contents, often secrets. Outside the working tree, a
    # run killed before the rename cannot leave it where `git add .` would pick it up.
    temp_dir = os.path.join(git_dir, "worktree-setup", "tmp")
    tmp = None
    try:
        os.makedirs(temp_dir, exist_ok=True)
        remove_stale_temps(temp_dir)
        fd, tmp = tempfile.mkstemp(prefix=TEMP_PREFIX, dir=temp_dir)
        if not write_verified(fd, tmp, src, sha256):
            result["errors"].append({"path": path, "error": CHANGED_WHILE_COPYING})
            return
        try:
            os.replace(tmp, dest)
        except OSError as e:
            if e.errno != errno.EXDEV:
                raise
            shutil.copyfile(tmp, dest)
            shutil.copymode(tmp, dest)
    except OSError as e:
        result["errors"].append({"path": path, "error": str(e)})
        return
    finally:
        if tmp and os.path.lexists(tmp):
            os.unlink(tmp)
    result["copied"].append(path)


def copy(ctx, paths, overwrite_path, expect):
    result = {"copied": [], "unchanged": [], "backups": [], "errors": []}
    if overwrite_path is not None:
        entry = check_candidate(ctx, overwrite_path)
        if entry["status"] == "same":
            result["unchanged"].append(overwrite_path)
            return result
        if entry["status"] != "differs":
            raise SetupError("%s is %s, not differs" % (overwrite_path, entry["status"]))
        if entry["sha256"] != expect:
            raise SetupError("%s changed in the source since it was shown" % overwrite_path)
        overwrite(ctx, overwrite_path, expect, result)
        return result
    entries = [check_candidate(ctx, p) for p in paths]
    for entry in entries:
        if entry["status"] in ("differs", "blocked"):
            raise SetupError("%s is %s; nothing was copied" % (entry["path"], entry["status"]))
    for entry in entries:
        if entry["status"] == "same":
            result["unchanged"].append(entry["path"])
        else:
            write_new(ctx, entry["path"], entry["sha256"], result)
    return result


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="worktree_files.py")
    sub = parser.add_subparsers(dest="command", required=True)
    p_scan = sub.add_parser("scan")
    p_scan.add_argument("--source")
    p_copy = sub.add_parser("copy")
    p_copy.add_argument("--source")
    p_copy.add_argument("--overwrite")
    p_copy.add_argument("--expect")
    p_copy.add_argument("paths", nargs="*")
    args = parser.parse_args(argv)
    if args.command == "copy":
        if args.overwrite is not None and (args.paths or not args.expect):
            parser.error("--overwrite takes one PATH and needs --expect, with no other paths")
        if args.overwrite is None and (args.expect or not args.paths):
            parser.error("copy needs at least one PATH; --expect goes with --overwrite")
    return args


def main(argv):
    args = parse_args(argv)
    try:
        ctx = Context(args.source)
        if args.command == "scan":
            out = scan(ctx)
        else:
            out = copy(ctx, args.paths, args.overwrite, args.expect)
    except SetupError as e:
        sys.stderr.write("worktree_files.py: %s\n" % e)
        return 1
    text = json.dumps(out, ensure_ascii=False)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        text = json.dumps(out)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
