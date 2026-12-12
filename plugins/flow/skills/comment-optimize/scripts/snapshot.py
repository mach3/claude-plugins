#!/usr/bin/env python3
"""Keep the original of every file a run edits, and write the run's own changes as a patch.

usage:
  snapshot.py init [--root DIR]
      Create a snapshot directory under $TMPDIR. The root defaults to the git
      top level, or the current directory outside git. Prints JSON:
      {"snapshot": DIR, "root": ROOT}.
  snapshot.py save SNAPSHOT FILE...
      Before the first edit of each FILE (absolute, or relative to the root),
      keep a copy of it; a FILE that does not exist yet is recorded as created.
      Saving a file a second time does nothing. Refuses a FILE outside the root.
  snapshot.py patch SNAPSHOT
      Write SNAPSHOT/changes.patch from the root, one `diff -u` block per saved
      file that changed, and print JSON: {"patch": PATH, "reverse": COMMAND,
      "created": [files created and still present]}. COMMAND undoes the patch,
      created files included.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile

META = "snapshot.json"
ORIGINALS = "originals"
PATCH = "changes.patch"


class SnapshotError(Exception):
    pass


def real(path):
    head, tail = os.path.split(os.path.abspath(path))
    return os.path.join(os.path.realpath(head), tail)


def default_root():
    result = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                            capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else os.getcwd()


def load(snapshot):
    try:
        with open(os.path.join(snapshot, META), encoding="utf-8") as f:
            return json.load(f)
    except OSError:
        raise SnapshotError("%s is not a snapshot made by `snapshot.py init`" % snapshot)


def store(snapshot, meta):
    tmp = os.path.join(snapshot, META + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(snapshot, META))


def relative(root, path):
    full = real(path if os.path.isabs(path) else os.path.join(root, path))
    rel = os.path.relpath(full, root)
    if rel == os.curdir or rel.split(os.sep)[0] == os.pardir:
        raise SnapshotError("%s is outside the root %s" % (path, root))
    return rel


def init(root=None):
    root = os.path.realpath(root or default_root())
    snapshot = tempfile.mkdtemp(prefix="comment-optimize.")
    os.mkdir(os.path.join(snapshot, ORIGINALS))
    store(snapshot, {"root": root, "created": []})
    return {"snapshot": snapshot, "root": root}


def save(snapshot, paths):
    meta = load(snapshot)
    root = meta["root"]
    rels = [relative(root, p) for p in paths]
    for rel in rels:
        original = os.path.join(snapshot, ORIGINALS, rel)
        if rel in meta["created"] or os.path.lexists(original):
            continue
        current = os.path.join(root, rel)
        if os.path.lexists(current):
            os.makedirs(os.path.dirname(original), exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=snapshot)
            os.close(fd)
            os.remove(tmp)
            shutil.copy2(current, tmp, follow_symlinks=False)
            os.replace(tmp, original)
        else:
            meta["created"].append(rel)
    store(snapshot, meta)


def diff(old, new, old_label, new_label):
    result = subprocess.run(["diff", "-u", "--label", old_label, "--label", new_label, old, new],
                            capture_output=True, check=False)
    if result.returncode > 1:
        raise SnapshotError(result.stderr.decode("utf-8", "replace").strip())
    return result.stdout


def label(side, rel):
    """patch reads a header's file name up to a tab, so a name with a space needs one after it."""
    return "%s/%s\t" % (side, rel)


def saved_originals(snapshot):
    base = os.path.join(snapshot, ORIGINALS)
    for directory, _, names in os.walk(base):
        for name in names:
            yield os.path.relpath(os.path.join(directory, name), base)


def patch(snapshot):
    meta = load(snapshot)
    root = meta["root"]
    blocks = []
    for rel in sorted(saved_originals(snapshot)):
        current = os.path.join(root, rel)
        exists = os.path.lexists(current)
        blocks.append(diff(os.path.join(snapshot, ORIGINALS, rel),
                           current if exists else os.devnull,
                           label("a", rel), label("b", rel) if exists else "/dev/null"))
    created = [rel for rel in sorted(meta["created"]) if os.path.lexists(os.path.join(root, rel))]
    for rel in created:
        blocks.append(diff(os.devnull, os.path.join(root, rel), "/dev/null", label("b", rel)))
    path = os.path.join(snapshot, PATCH)
    with open(path, "wb") as f:
        f.write(b"".join(blocks))
    return {
        "patch": path,
        "reverse": "patch -R -p1 -d %s < %s" % (shlex.quote(root), shlex.quote(path)),
        "created": created,
    }


USAGE = "usage: snapshot.py init [--root DIR] | save SNAPSHOT FILE... | patch SNAPSHOT\n"


def main(argv):
    args = argv[1:]
    try:
        if args[:1] == ["init"] and len(args) in (1, 3) and args[1:2] in ([], ["--root"]):
            print(json.dumps(init(args[2] if len(args) == 3 else None), ensure_ascii=False))
        elif args[:1] == ["save"] and len(args) >= 3:
            save(args[1], args[2:])
        elif args[:1] == ["patch"] and len(args) == 2:
            print(json.dumps(patch(args[1]), ensure_ascii=False))
        else:
            sys.stderr.write(USAGE)
            return 2
    except SnapshotError as e:
        sys.stderr.write("snapshot.py: %s\n" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
