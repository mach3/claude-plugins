#!/usr/bin/env python3
"""Check the worktree the session is in before /worktree:exit removes it.

Run inside a linked worktree. Git runs only in the current worktree.

usage:
  worktree_check.py
      Print one JSON object:
        worktree         absolute path of this worktree
        main             absolute path of the main worktree
        name             <name> when this worktree is <main>/.claude/worktrees/<name>,
                         otherwise null
        branch           the branch checked out here (short name)
        worktree_branch  the local branch worktree-<name>, which Claude Code deletes with the
                         worktree, or null when there is none
                         Both are spelled as the ref is, also when HEAD or <name> differs from
                         it in case and git resolves the two to one branch
        dirty            `git status --porcelain` lines, untracked files included
                         whatever status.showUntrackedFiles says
        submodules       `git submodule status --recursive` lines of initialised submodules,
                         or the git directory a deinitialised one left behind
        lost             `<short hash> <subject>` lines of the commits on worktree_branch that
                         no other local branch and no remote-tracking branch contains

Exits 1 with a message outside a git repository, in the main worktree, or on a
detached HEAD.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "scripts"))

import worktree_list  # noqa: E402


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


def toplevel(cwd):
    """The realpath of cwd's worktree, or None outside one (no repository, or a bare one)."""
    ok, out, _ = try_git(cwd, "rev-parse", "--show-toplevel")
    return os.path.realpath(out.strip()) if ok and out.strip() else None


def lines(text):
    return [line for line in text.split("\n") if line]


def dirty(worktree):
    # Without --untracked-files=all, status.showUntrackedFiles=no hides new files, and
    # removing the worktree would delete them.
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


def worktree_name(main, worktree):
    parent, name = os.path.split(worktree)
    return name if parent == os.path.realpath(os.path.join(main, ".claude", "worktrees")) else None


def real_branch(worktree, wanted):
    branches = lines(git(worktree, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads"))
    if wanted in branches:
        return wanted
    # Where the file system ignores case, git finds a loose ref under another case. Elsewhere
    # a branch that differs in case is another branch, which Claude Code does not delete.
    if not try_git(worktree, "rev-parse", "--verify", "--quiet", "refs/heads/" + wanted)[0]:
        return None
    return next((b for b in branches if b.lower() == wanted.lower()), None)


def lost(worktree, branch):
    if branch is None:
        return []
    # --exclude compares case even where the file system does not, so `branch` must be the
    # ref's real name; otherwise the branch hides its own commits.
    return lines(git(worktree, "log", "--format=%h %s", "refs/heads/" + branch,
                     "--not", "--exclude=" + branch, "--branches", "--remotes"))


def check(cwd):
    here = toplevel(cwd)
    if here is None:
        raise ExitError("not inside a git worktree")
    entries = worktree_list.parse(git(here, "worktree", "list", "--porcelain", "-z"))
    main_worktree, *linked = [os.path.realpath(entry["worktree"]) for entry in entries]
    if here == main_worktree:
        raise ExitError("%s is the main worktree, not a linked one" % here)
    if here not in linked:
        raise ExitError("%s is not in git worktree list" % here)
    ref = entries[1 + linked.index(here)].get("branch", "")
    if not ref.startswith("refs/heads/"):
        raise ExitError("%s has a detached HEAD; check out a branch first" % here)
    name = worktree_name(main_worktree, here)
    branch = ref[len("refs/heads/"):]
    branch = real_branch(here, branch) or branch
    own_branch = real_branch(here, "worktree-" + name) if name else None
    return {
        "worktree": here,
        "main": main_worktree,
        "name": name,
        "branch": branch,
        "worktree_branch": own_branch,
        "dirty": dirty(here),
        "submodules": submodules(here),
        "lost": lost(here, own_branch),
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
