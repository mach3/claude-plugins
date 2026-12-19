#!/usr/bin/env python3
"""Check the worktree the session is in before /worktree:exit leaves it.

Run inside a linked worktree. Git runs only in the current worktree.

usage:
  worktree_check.py
      Print one JSON object:
        worktree     absolute path of this worktree
        branch       the branch checked out here (short name)
        dirty        `git status --porcelain` lines, untracked files included
                     whatever status.showUntrackedFiles says
        submodules   `git submodule status --recursive` lines of initialised submodules

Exits 1 with a message outside a git repository, in the main worktree, or on a
detached HEAD.
"""
import json
import os
import subprocess
import sys


class ExitError(Exception):
    pass


def try_git(cwd, *args):
    """(succeeded, stdout, stderr) of a git command, without raising."""
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=False)
    return (r.returncode == 0, r.stdout.decode("utf-8", "surrogateescape"),
            r.stderr.decode("utf-8", "surrogateescape").strip())


def git(cwd, *args):
    ok, out, err = try_git(cwd, *args)
    if not ok:
        raise ExitError("git %s failed: %s" % (" ".join(args), err))
    return out


def worktrees(cwd):
    """The entries of `git worktree list --porcelain -z`, main worktree first, as dicts."""
    entries, current = [], {}
    for field in git(cwd, "worktree", "list", "--porcelain", "-z").split("\0"):
        if not field:
            if current:
                entries.append(current)
            current = {}
            continue
        key, _, value = field.partition(" ")
        current[key] = value
    return entries


def linked_entry(entries, path):
    """The entry of the linked worktree at realpath `path`; raises for the main or an unlisted one."""
    for i, entry in enumerate(entries):
        if os.path.realpath(entry["worktree"]) == path:
            if i == 0:
                raise ExitError("%s is the main worktree, not a linked one" % path)
            return entry
    raise ExitError("%s is not in git worktree list" % path)


def toplevel(cwd):
    """The realpath of cwd's worktree, or None outside one (no repository, or a bare one)."""
    ok, out, _ = try_git(cwd, "rev-parse", "--show-toplevel")
    return os.path.realpath(out.strip()) if ok and out.strip() else None


def lines(text):
    return [line for line in text.split("\n") if line]


def dirty(worktree):
    # Without --untracked-files=all, status.showUntrackedFiles=no hides new files, and
    # `git worktree remove` (which reads the same config) would delete them.
    return lines(git(worktree, "status", "--porcelain", "--untracked-files=all",
                     "--ignore-submodules=none"))


def submodules(worktree):
    found = [line for line in lines(git(worktree, "submodule", "status", "--recursive"))
             if not line.startswith("-")]
    # `git worktree remove` refuses while the worktree's modules directory exists, and
    # `git submodule deinit` leaves it behind.
    modules = os.path.join(worktree, git(worktree, "rev-parse", "--git-path", "modules").strip())
    if not found and os.path.isdir(modules):
        found.append("%s (git directory of a deinitialised submodule)" % modules)
    return found


def check(cwd):
    here = toplevel(cwd)
    if here is None:
        raise ExitError("not inside a git worktree")
    branch = linked_entry(worktrees(here), here).get("branch", "")
    if not branch.startswith("refs/heads/"):
        raise ExitError("%s has a detached HEAD; check out a branch first" % here)
    return {
        "worktree": here,
        "branch": branch[len("refs/heads/"):],
        "dirty": dirty(here),
        "submodules": submodules(here),
    }


def main(argv):
    if argv:
        sys.stderr.write("usage: worktree_check.py\n")
        return 2
    try:
        out = check(os.getcwd())
    except ExitError as e:
        sys.stderr.write("worktree_check.py: %s\n" % e)
        return 1
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
