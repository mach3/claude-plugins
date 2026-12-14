#!/usr/bin/env python3
"""Propose the setup commands the worktree root needs, from the files it has there.

usage: setup_steps.py
  Run inside the worktree. Only files at the worktree root count: lockfiles and
  .gitmodules when tracked, and .envrc, mise.toml and .mise.toml whenever present,
  since they are often ignored and copied in.

Prints {"steps": [{trigger, command}]}: run each `command` from the worktree
root, in the order printed. direnv and mise trust come first, since their shims
refuse to run tools from an untrusted config; then submodules, then lockfiles. Several lockfiles are all listed. Exits 1 with a message
outside a git repository, and 2 when given any argument.
"""
import json
import os
import subprocess
import sys

TRACKED = {
    ".gitmodules": "git submodule update --init --recursive",
    "pnpm-lock.yaml": "pnpm install --frozen-lockfile",
    "package-lock.json": "npm ci",
    "yarn.lock": None,
    "bun.lock": "bun install --frozen-lockfile",
    "bun.lockb": "bun install --frozen-lockfile",
    "uv.lock": "uv sync --frozen",
    "poetry.lock": "poetry install",
    "Pipfile.lock": "pipenv sync",
    "Gemfile.lock": "bundle install",
    "composer.lock": "composer install",
}
ENV_TOOLS = {
    ".envrc": "direnv allow .",
    "mise.toml": "mise trust mise.toml",
    ".mise.toml": "mise trust .mise.toml",
}


def yarn_command(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        berry = "__metadata:" in f.read()
    return "yarn install --immutable" if berry else "yarn install --frozen-lockfile"


def steps(root, tracked):
    found = []
    for name in [*ENV_TOOLS, *TRACKED]:
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            continue
        if name in ENV_TOOLS:
            found.append({"trigger": name, "command": ENV_TOOLS[name]})
        elif name in tracked:
            found.append({"trigger": name, "command": TRACKED[name] or yarn_command(path)})
    return found


def main(argv):
    if argv:
        sys.stderr.write("usage: setup_steps.py\n")
        return 2
    r = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write("setup_steps.py: not inside a git repository\n")
        return 1
    root = r.stdout.strip()
    r = subprocess.run(["git", "ls-files", "-z", "--", *(":(literal)" + n for n in TRACKED)],
                       cwd=root, capture_output=True)
    if r.returncode != 0:
        sys.stderr.write("setup_steps.py: git ls-files failed: %s\n" % r.stderr.decode().strip())
        return 1
    tracked = {p.decode("utf-8", "surrogateescape") for p in r.stdout.split(b"\0") if p}
    print(json.dumps({"steps": steps(root, tracked)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
