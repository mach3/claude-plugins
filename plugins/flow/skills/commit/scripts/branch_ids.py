#!/usr/bin/env python3
"""Read the commit-message identifiers out of a branch name.

usage: branch_ids.py [BRANCH]
  Without BRANCH, reads the current branch with `git branch --show-current`.

Prints one JSON object:
  branch          the branch name ("" when HEAD is detached)
  prefix          ticket number, version or date to put before the message, or null
  prefix_kind     "ticket", "version", "date" or null
  confirm_prefix  true when the user must be asked before using the prefix
  issue           GitHub issue number to append as " (#N)", or null
"""
import json
import re
import subprocess
import sys

TICKET = re.compile(r"[A-Z]+-[0-9]+")
VERSION = re.compile(r"v?\d+\.\d+(?:\.\d+)?")
DATE = re.compile(r"\d{4}[-/]?\d{2}[-/]?\d{2}")
# Prefix candidates in priority order: the first kind that matches wins.
PREFIX_KINDS = (("ticket", TICKET), ("version", VERSION), ("date", DATE))
TOKEN = re.compile(r"[^/_-]+")


def parse(branch):
    prefix, kind = None, None
    for name, pattern in PREFIX_KINDS:
        match = pattern.search(branch)
        if match:
            prefix, kind = match.group(0), name
            break

    # Digits inside any ticket, version or date are not an issue number,
    # even when that match was not chosen as the prefix.
    taken = [m.span() for _, p in PREFIX_KINDS for m in p.finditer(branch)]

    issue = None
    for token in TOKEN.finditer(branch):
        text = token.group(0)
        if not text.isdigit() or len(text) == 8:  # 8 digits read as a date
            continue
        start, end = token.span()
        if any(start < t_end and t_start < end for t_start, t_end in taken):
            continue
        issue = int(text)
        break

    return {
        "branch": branch,
        "prefix": prefix,
        "prefix_kind": kind,
        "confirm_prefix": kind in ("version", "date"),
        "issue": issue,
    }


def current_branch():
    result = subprocess.run(
        ["git", "branch", "--show-current"],
        capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        sys.stderr.write(result.stderr)
        sys.exit(1)
    return result.stdout.strip()


def main(argv):
    if len(argv) > 2:
        sys.stderr.write("usage: branch_ids.py [BRANCH]\n")
        return 2
    branch = argv[1] if len(argv) == 2 else current_branch()
    print(json.dumps(parse(branch), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
