#!/usr/bin/env python3
"""Remove a linked worktree and its branch, for /worktree:exit after it has left the worktree.

Kept out of scripts/ so the plugin's hook does not allow it: every run asks for permission.

usage:
  worktree_remove.py PATH BRANCH
      Run in the directory the session returned to. Refuses, removing nothing and
      exiting 1 with a message naming what is left, when PATH is not a linked
      worktree in `git worktree list` with BRANCH checked out, when PATH is the
      current directory's own worktree, when PATH has uncommitted or untracked
      files, or when BRANCH has commits its reference lacks. The reference is
      what `git branch -d` checks: BRANCH's upstream when that ref exists,
      otherwise HEAD of the current directory.
      Otherwise runs `git worktree remove PATH`, then `git branch -d BRANCH` when
      that succeeded, and prints {worktree, branch, reference, errors}. Each error
      starts with the git command that failed. Exits 1 when errors is not empty.
      Never forces either command.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

from worktree_check import (  # noqa: E402
    ExitError, dirty, git, linked_entry, lines, toplevel, try_git, worktrees)


def reference(cwd, branch):
    upstream = git(cwd, "for-each-ref", "--format=%(upstream)", "refs/heads/%s" % branch).strip()
    if upstream and try_git(cwd, "rev-parse", "--verify", "--quiet", upstream)[0]:
        return upstream
    return "HEAD"


def remove(cwd, path, branch):
    worktree = os.path.realpath(path)
    if linked_entry(worktrees(cwd), worktree).get("branch") != "refs/heads/%s" % branch:
        raise ExitError("%s does not have branch %s checked out" % (worktree, branch))
    if toplevel(cwd) == worktree:
        raise ExitError("the current directory is inside %s; leave it first" % worktree)
    changes = dirty(worktree)
    if changes:
        raise ExitError("%s has uncommitted or untracked files:\n%s"
                        % (worktree, "\n".join(changes)))
    ref = reference(cwd, branch)
    unmerged = lines(git(cwd, "log", "--format=%h %s", "%s..refs/heads/%s" % (ref, branch)))
    if unmerged:
        raise ExitError("%s has commits that %s does not:\n%s"
                        % (branch, ref, "\n".join(unmerged)))
    out = {"worktree": worktree, "branch": branch, "reference": ref, "errors": []}
    ok, _, err = try_git(cwd, "worktree", "remove", worktree)
    if not ok:
        # git unregisters the worktree even when deleting its files fails partway.
        if all(os.path.realpath(e["worktree"]) != worktree for e in worktrees(cwd)):
            err += ("; %s is no longer a registered worktree, but files remain there"
                    % worktree)
        out["errors"].append("git worktree remove: %s" % err)
        return out
    ok, _, err = try_git(cwd, "branch", "-d", branch)
    if not ok:
        out["errors"].append("git branch -d: %s" % err)
    return out


def main(argv):
    if len(argv) != 2:
        sys.stderr.write("usage: worktree_remove.py PATH BRANCH\n")
        return 2
    try:
        out = remove(os.getcwd(), argv[0], argv[1])
    except ExitError as e:
        sys.stderr.write("worktree_remove.py: nothing removed: %s\n" % e)
        return 1
    print(json.dumps(out, ensure_ascii=False))
    return 1 if out["errors"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
