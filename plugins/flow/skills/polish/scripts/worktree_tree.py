#!/usr/bin/env python3
"""Record the working tree as a git tree, leaving the real index and every ref alone.

usage: worktree_tree.py [PATH...]
  Run anywhere inside the repository. The tree holds every tracked file as it
  is in the working tree, deletions included, and the untracked files given as
  PATH. A PATH is relative to the repository's top level, as scope.py prints
  it, is taken literally, and is skipped when it no longer exists. Untracked
  files that are not given are left out.

Prints {"tree": ID}; `git diff ID1 ID2` compares two of them. The tree and its
blobs are unreachable objects, which git's garbage collection removes later.
On a git error, a PATH git ignores included, it prints a message to stderr,
prints no JSON and exits 1. On an unknown option or an empty PATH it exits 2.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

# A hook could act on the temporary index, and a split index would write a
# shared index file into the repository.
CONFIG = ("-c", "core.hooksPath=" + os.devnull, "-c", "core.splitIndex=false")


class TreeError(Exception):
    pass


def git(cwd, *args, env=None):
    result = subprocess.run(["git", *CONFIG, *args], cwd=cwd, env=env, capture_output=True,
                            check=False)
    if result.returncode != 0:
        raise TreeError(result.stderr.decode("utf-8", "replace").strip()
                        or "git %s failed" % args[0])
    return os.fsdecode(result.stdout).rstrip("\n")


def worktree_tree(cwd, paths):
    root = git(cwd, "rev-parse", "--show-toplevel")
    index = os.path.join(root, git(root, "rev-parse", "--git-path", "index"))
    present = [":(top,literal)" + path for path in paths
               if os.path.lexists(os.path.join(root, path))]
    with tempfile.TemporaryDirectory(prefix="worktree-tree.") as tmp:
        copy = os.path.join(tmp, "index")
        if os.path.exists(index):
            # copy2 keeps the modification time. With a newer one, git takes a
            # file edited in the second the index was written for unchanged.
            shutil.copy2(index, copy)
        env = dict(os.environ, GIT_INDEX_FILE=copy)
        git(root, "add", "-u", env=env)
        if present:
            git(root, "add", "--", *present, env=env)
        return git(root, "write-tree", env=env)


def main(argv):
    paths = argv[1:]
    if any(not path or path.startswith("-") for path in paths):
        sys.stderr.write("usage: worktree_tree.py [PATH...]\n")
        return 2
    try:
        tree = worktree_tree(".", paths)
    except (TreeError, OSError) as e:
        sys.stderr.write("worktree_tree.py: %s\n" % e)
        return 1
    print(json.dumps({"tree": tree}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
