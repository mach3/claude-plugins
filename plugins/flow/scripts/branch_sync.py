#!/usr/bin/env python3
"""Compare the current branch with its copy on origin.

usage: branch_sync.py
  Run inside the repository. Asks origin for refs/heads/<branch> (the exact
  ref) with git ls-remote; it does not fetch.

Prints one JSON object:
  branch          the current branch, or null when HEAD is detached
  default_branch  the branch origin/HEAD points to, or null
  head            full commit id of HEAD, or null before the first commit
  remote_head     full commit id of origin's branch, or null
  relation        "equal", "ahead" (local has commits origin lacks), "behind",
                  "diverged", "absent" (origin has no such branch), or
                  "unknown": HEAD is detached or unborn, ls-remote failed, or
                  origin's commit is not in the local repository
  dirty           true when there are staged, unstaged or untracked changes
  error           why ls-remote failed, or null
Exits 1 with a message outside a git repository.
"""
import json
import os
import subprocess
import sys

from scope import default_branch

GIT_ENV = dict(os.environ, LC_ALL="C")


def git(*args):
    return subprocess.run(["git", *args], env=GIT_ENV, capture_output=True, text=True,
                          errors="replace", check=False)


def out(*args):
    r = git(*args)
    return r.stdout.strip() if r.returncode == 0 else None


def relation(head, remote_head):
    counts = out("rev-list", "--left-right", "--count", "%s...%s" % (head, remote_head))
    if counts is None:
        return "unknown"
    ahead, behind = (int(n) for n in counts.split())
    return {(False, False): "equal", (True, False): "ahead",
            (False, True): "behind"}.get((ahead > 0, behind > 0), "diverged")


def sync():
    branch = out("symbolic-ref", "--quiet", "--short", "HEAD")
    result = {
        "branch": branch,
        "default_branch": default_branch("."),
        "head": out("rev-parse", "--verify", "--quiet", "HEAD"),
        "remote_head": None,
        "relation": "unknown",
        "dirty": bool(out("status", "--porcelain")),
        "error": None,
    }
    if branch is None:
        return result
    r = git("ls-remote", "--exit-code", "origin", "refs/heads/" + branch)
    if r.returncode == 2:
        result["relation"] = "absent"
    elif r.returncode != 0:
        result["error"] = r.stderr.strip() or "git ls-remote exited %d" % r.returncode
    else:
        result["remote_head"] = r.stdout.split()[0]
        if result["head"]:
            result["relation"] = relation(result["head"], result["remote_head"])
    return result


def main(argv):
    if len(argv) > 1:
        sys.stderr.write("usage: branch_sync.py\n")
        return 2
    if out("rev-parse", "--show-toplevel") is None:
        sys.stderr.write("branch_sync.py: not inside a git repository\n")
        return 1
    print(json.dumps(sync(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
