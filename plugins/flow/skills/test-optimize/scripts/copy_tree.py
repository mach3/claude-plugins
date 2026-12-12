#!/usr/bin/env python3
"""Make and check the disposable copy of a working tree that test-optimize mutates.

The copy holds every regular file and symlink of the working tree except `.git`
and any `node_modules` directory; git-ignored files are kept, symlinks stay links,
and sockets and pipes are left out.

usage:
  copy_tree.py create SRC PARENT
      Make a new run directory under PARENT, copy SRC into RUN/copy, and print
      JSON: {"run", "copy", "ledger", "matrix"} paths. Refuses a PARENT inside SRC.
  copy_tree.py sync SRC COPY [REL...]
      Copy each REL from SRC into COPY, or delete it from COPY when SRC no longer
      has it. Without REL, copies every file of SRC again.
  copy_tree.py verify SRC COPY
      Compare COPY with SRC and print JSON: {"ok", "missing", "differ", "extra"}.
      Exits 1 when a file is missing from COPY or differs from SRC. Files only in
      COPY, and differing untracked files that git ignores in SRC (caches, build
      output), are listed as extra without failing.
sync and verify refuse a COPY that `create` did not make.
"""
import filecmp
import json
import os
import shutil
import subprocess
import sys
import tempfile

SKIP_DIRS = {".git", "node_modules"}
MARKER = ".flow-test-optimize-run"


class CopyError(Exception):
    pass


def inside(path, directory):
    rel = os.path.relpath(path, directory)
    return rel == os.curdir or rel.split(os.sep)[0] != os.pardir


def files_of(root):
    found = []
    for directory, dirnames, filenames in os.walk(root):
        kept = []
        for name in dirnames:
            if name in SKIP_DIRS:
                continue
            if os.path.islink(os.path.join(directory, name)):
                filenames.append(name)
            else:
                kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            path = os.path.join(directory, name)
            if name != ".git" and (os.path.islink(path) or os.path.isfile(path)):
                found.append(os.path.relpath(path, root))
    return sorted(found)


def copy_one(src, dest, rel):
    source, target = os.path.join(src, rel), os.path.join(dest, rel)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    if os.path.lexists(target) and (os.path.islink(target) or not os.path.isdir(target)):
        os.remove(target)
    if os.path.islink(source):
        os.symlink(os.readlink(source), target)
    else:
        shutil.copy2(source, target)


def checked_copy(copy):
    copy = os.path.realpath(copy)
    if os.path.basename(copy) != "copy" or not os.path.exists(
            os.path.join(os.path.dirname(copy), MARKER)):
        raise CopyError("%s is not a copy made by `copy_tree.py create`" % copy)
    return copy


def relative(root, rel):
    full = os.path.normpath(os.path.join(root, rel))
    if full == root or not inside(full, root):
        raise CopyError("%s is outside %s" % (rel, root))
    return os.path.relpath(full, root)


def create(src, parent):
    src, parent = os.path.realpath(src), os.path.realpath(parent)
    if inside(parent, src):
        raise CopyError("the run directory must not be inside %s" % src)
    os.makedirs(parent, exist_ok=True)
    run = tempfile.mkdtemp(prefix="test-optimize.", dir=parent)
    copy = os.path.join(run, "copy")
    os.mkdir(copy)
    for rel in files_of(src):
        copy_one(src, copy, rel)
    open(os.path.join(run, MARKER), "w").close()
    return {"run": run, "copy": copy,
            "ledger": os.path.join(run, "ledger.jsonl"),
            "matrix": os.path.join(run, "matrix.md")}


def sync(src, copy, rels):
    src, copy = os.path.realpath(src), checked_copy(copy)
    for rel in [relative(src, r) for r in rels] or files_of(src):
        if not inside(os.path.realpath(os.path.dirname(os.path.join(copy, rel))), copy):
            raise CopyError("%s goes through a symlink out of the copy" % rel)
        if os.path.lexists(os.path.join(src, rel)):
            copy_one(src, copy, rel)
        elif os.path.lexists(os.path.join(copy, rel)):
            os.remove(os.path.join(copy, rel))


def same(a, b):
    """Files copied by copy2 keep their mtime, so only files touched since are read in full."""
    if os.path.islink(a) or os.path.islink(b):
        return os.path.islink(a) and os.path.islink(b) and os.readlink(a) == os.readlink(b)
    return filecmp.cmp(a, b, shallow=True)


def ignored(src, rels):
    if not rels:
        return set()
    result = subprocess.run(["git", "-C", src, "check-ignore", "-z", "--stdin"],
                            input=b"".join(r.encode() + b"\0" for r in rels),
                            capture_output=True, check=False)
    if result.returncode not in (0, 1):
        return set()
    return {p.decode() for p in result.stdout.split(b"\0") if p}


def verify(src, copy):
    src, copy = os.path.realpath(src), checked_copy(copy)
    src_files = files_of(src)
    missing, changed = [], []
    for r in src_files:
        if not os.path.lexists(os.path.join(copy, r)):
            missing.append(r)
        elif not same(os.path.join(src, r), os.path.join(copy, r)):
            changed.append(r)
    skipped = ignored(src, changed)
    known = set(src_files)
    extra = sorted([r for r in files_of(copy) if r not in known] + list(skipped))
    differ = [r for r in changed if r not in skipped]
    return {"ok": not missing and not differ, "missing": missing, "differ": differ,
            "extra": extra}


USAGE = "usage: copy_tree.py create SRC PARENT | sync SRC COPY [REL...] | verify SRC COPY\n"


def main(argv):
    args = argv[1:]
    try:
        if args[:1] == ["create"] and len(args) == 3:
            print(json.dumps(create(args[1], args[2]), ensure_ascii=False))
        elif args[:1] == ["sync"] and len(args) >= 3:
            sync(args[1], args[2], args[3:])
        elif args[:1] == ["verify"] and len(args) == 3:
            result = verify(args[1], args[2])
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["ok"] else 1
        else:
            sys.stderr.write(USAGE)
            return 2
    except CopyError as e:
        sys.stderr.write("copy_tree.py: %s\n" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
