#!/usr/bin/env python3
"""Propose the setup commands a worktree needs, from the files it has.

usage: setup_steps.py
  Run inside the worktree. Lockfiles and .gitmodules count only when tracked;
  .envrc, mise.toml and .mise.toml count when tracked anywhere or present at the
  worktree root, since they are often ignored and copied in.

Prints {"steps": [{dir, trigger, command, nested}]}. `dir` is the step's directory,
relative to the worktree root ("." for the root); `command` runs from the
worktree root: a step in another directory starts with `cd <absolute dir> &&`,
and the direnv, mise and submodule steps name their target by absolute path.
`nested` is true for a lockfile below the directory of another lockfile. Several
lockfiles in one directory are all listed. Exits 1 with a message outside a git repository.
"""
import json
import os
import shlex
import subprocess
import sys

LOCKFILES = {
    "pnpm-lock.yaml": "pnpm install --frozen-lockfile",
    "package-lock.json": "npm ci",
    "bun.lock": "bun install --frozen-lockfile",
    "bun.lockb": "bun install --frozen-lockfile",
    "uv.lock": "uv sync --frozen",
    "poetry.lock": "poetry install",
    "Pipfile.lock": "pipenv sync",
    "Gemfile.lock": "bundle install",
    "composer.lock": "composer install",
}
ENV_TOOLS = {
    ".envrc": "direnv allow {d}",
    "mise.toml": "mise trust {d}/mise.toml",
    ".mise.toml": "mise trust {d}/.mise.toml",
}
SUBMODULES = "git -C {d} submodule update --init --recursive"


def yarn_command(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        berry = "__metadata:" in f.read()
    return "yarn install --immutable" if berry else "yarn install --frozen-lockfile"


def absolute(root, directory):
    return shlex.quote(os.path.normpath(os.path.join(root, directory)))


def in_dir(command, root, directory):
    # corepack and mise shims pick the tool's version from the shell's working directory,
    # not from options like `pnpm --dir`, so a nested project must be entered with cd.
    if directory == ".":
        return command
    return "cd %s && %s" % (absolute(root, directory), command)


def below(directory, other):
    return other == "." and directory != "." or directory.startswith(other + "/")


def steps(root, tracked):
    found, lock_dirs = [], set()
    for rel in tracked:
        if not os.path.isfile(os.path.join(root, rel)):
            continue
        directory, name = os.path.dirname(rel) or ".", os.path.basename(rel)
        if name in LOCKFILES or name == "yarn.lock":
            command = in_dir(LOCKFILES.get(name) or yarn_command(os.path.join(root, rel)),
                             root, directory)
            lock_dirs.add(directory)
            found.append({"dir": directory, "trigger": rel, "command": command, "lock": True})
        elif name in ENV_TOOLS:
            found.append({"dir": directory, "trigger": rel,
                          "command": ENV_TOOLS[name].replace("{d}", absolute(root, directory))})
        elif rel == ".gitmodules":
            found.append({"dir": ".", "trigger": rel,
                          "command": SUBMODULES.replace("{d}", absolute(root, "."))})
    for name, command in ENV_TOOLS.items():
        if name not in tracked and os.path.isfile(os.path.join(root, name)):
            found.append({"dir": ".", "trigger": name,
                          "command": command.replace("{d}", absolute(root, "."))})
    for s in found:
        s["nested"] = s.pop("lock", False) and any(below(s["dir"], d) for d in lock_dirs)
    return sorted(found, key=lambda s: (s["dir"], s["trigger"]))


def main(argv):
    if argv:
        sys.stderr.write("usage: setup_steps.py\n")
        return 2
    r = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write("setup_steps.py: not inside a git repository\n")
        return 1
    root = r.stdout.strip()
    r = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True)
    if r.returncode != 0:
        sys.stderr.write("setup_steps.py: git ls-files failed: %s\n" % r.stderr.decode().strip())
        return 1
    tracked = {p.decode("utf-8", "surrogateescape") for p in r.stdout.split(b"\0") if p}
    print(json.dumps({"steps": steps(root, tracked)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
