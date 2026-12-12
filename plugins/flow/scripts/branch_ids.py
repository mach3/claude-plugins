#!/usr/bin/env python3
"""Read the commit-message identifiers out of a branch name.

usage: branch_ids.py [BRANCH]
  Without BRANCH, reads the current branch with `git branch --show-current`.
  Either way, reads the recent commit subjects of the current repository.

Prints one JSON object:
  branch          the branch name ("" when HEAD is detached)
  prefix          ticket number, version or date to put before the message, or null
  prefix_kind     "ticket", "version", "date" or null
  confirm_prefix  true when the user must be asked before using the prefix: always
                  for a version or a date, and for a ticket whose key (PROJ in
                  PROJ-123) starts none of the last HISTORY commit subjects
  issue           GitHub issue number to append as " (#N)", or null
  linked_issue    the issue the branch is for, only when it is named
                  <type>/<number> followed by "-", "_" or the end, and that number
                  is `issue` (not part of a ticket, version or date); else null
"""
import json
import re
import subprocess
import sys

# A Jira-style key: letters, then letters, digits or "_", e.g. PROJ-123, AB2-7.
TICKET = re.compile(r"(?<![A-Za-z0-9])[A-Z][A-Z0-9_]*-[0-9]+")
VERSION = re.compile(r"v?\d+\.\d+(?:\.\d+)?")
DATE = re.compile(r"\d{4}[-/]?\d{2}[-/]?\d{2}")
# Prefix candidates in priority order: the first kind that matches wins.
PREFIX_KINDS = (("ticket", TICKET), ("version", VERSION), ("date", DATE))
TOKEN = re.compile(r"[^/_-]+")
# Strict enough to write "Closes #N": chore/upgrade-node-20 must not link #20.
LINKED = re.compile(r"^[^/]+/(\d+)(?:[-_]|$)")
# How many recent commit subjects show whether a ticket key is in use.
HISTORY = 50


def key_in_use(ticket, subjects):
    """Whether a recent subject starts with the ticket's key, e.g. "PROJ-1 fix: ..."."""
    starts = re.compile(re.escape(ticket.rsplit("-", 1)[0]) + r"-[0-9]+\b")
    return any(starts.match(s) for s in subjects)


def parse(branch, subjects=()):
    """subjects: recent commit subjects, newest first."""
    # In priority order, so the first match is the prefix.
    matches = [(name, m) for name, p in PREFIX_KINDS for m in p.finditer(branch)]
    kind, prefix = (matches[0][0], matches[0][1].group(0)) if matches else (None, None)

    # Digits inside any ticket, version or date (8 digits read as a date) are
    # not an issue number, even when that match was not chosen as the prefix.
    taken = [m.span() for _, m in matches]

    issue = None
    for token in TOKEN.finditer(branch):
        text = token.group(0)
        if not text.isdigit():
            continue
        start, end = token.span()
        if any(start < t_end and t_start < end for t_start, t_end in taken):
            continue
        issue = int(text)
        break

    linked = LINKED.match(branch)
    return {
        "branch": branch,
        "prefix": prefix,
        "prefix_kind": kind,
        # Words such as UTF-8 or HTTP-2 look like tickets; trust a ticket only
        # when the repository already uses its key as a commit prefix.
        "confirm_prefix": kind in ("version", "date")
        or (kind == "ticket" and not key_in_use(prefix, subjects)),
        "issue": issue,
        "linked_issue": issue if linked and int(linked.group(1)) == issue else None,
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


def recent_subjects():
    # No commits yet, or git failing, leaves the list empty: tickets are then
    # confirmed, which is the safe side.
    result = subprocess.run(
        ["git", "log", "--format=%s", "-%d" % HISTORY],
        capture_output=True, text=True, errors="replace", check=False,
    )
    return result.stdout.splitlines() if result.returncode == 0 else []


def main(argv):
    if len(argv) > 2:
        sys.stderr.write("usage: branch_ids.py [BRANCH]\n")
        return 2
    branch = argv[1] if len(argv) == 2 else current_branch()
    print(json.dumps(parse(branch, recent_subjects()), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
