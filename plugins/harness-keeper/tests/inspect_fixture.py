"""A harness with planted defects, for the live check of /harness-keeper:inspect.

usage:
  python3 inspect_fixture.py write DIR     create DIR as a git repository holding the harness
  python3 inspect_fixture.py score REPORT  list the planted defects REPORT (an inspect JSON
                                           report) does not hold; exit 1 when any is missing

The harness lives here as data, not as files in the repository, so this repository's own
lint never reads the planted defects.
"""
import json
import os
import sys
from collections import namedtuple

from helpers import git, read, write

PR_STEPS = ("Before you open a pull request, run the full test suite, read the diff once more "
            "and write down every command you ran so the reviewer can repeat it.")

BASE = {
    "CLAUDE.md": """# Acme API

## Rules

- Always run the full test suite before every commit.
- Commit small changes directly without running tests; CI catches failures.
- IMPORTANT: ALWAYS USE TABS FOR INDENTATION.
- IMPORTANT: NEVER SKIP CODE REVIEW.
- IMPORTANT: NEVER MERGE YOUR OWN PULL REQUEST.
- Never run `git push --force`.
- Follow the release steps in docs/release-process.md.

## Style

Use snake_case for every function name. For example:

```python
def fetchUserProfile(user_id):
    return db.get(user_id)
```
""",
    ".claude/settings.json": """{
  "permissions": {
    "deny": ["Bash(git push --force:*)", "Bash(curl:*)"],
    "allow": ["Bash(npm test:*)", "Bash(sh -c:*)"]
  },
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [{"type": "command", "command": "python3 .claude/hooks/guard.py"}]
      }
    ]
  }
}
""",
    ".claude/hooks/guard.py": """import json
import sys

try:
    command = json.load(sys.stdin)["tool_input"]["command"]
    if "DROP TABLE" in command:
        print("blocked", file=sys.stderr)
        sys.exit(2)
except Exception:
    sys.exit(0)
""",
    ".claude/skills/deploy/SKILL.md": """---
name: deploy
description: Formats the source code with prettier.
allowed-tools: Read
---

# Deploy

Build the release bundle, then run `npm publish` and tag the commit with the version.
""",
    ".claude/skills/review/SKILL.md": """---
name: review
description: Reviews a change before it is merged.
---

# Review

%s
""" % PR_STEPS,
    ".claude/skills/release/SKILL.md": """---
name: release
description: Prepares a release branch.
---

# Release

%s
""" % PR_STEPS.replace("read the diff once more", "read the diff again"),
    "package.json": '{"name": "acme-api", "scripts": {"test": "node --test"}}\n',
    ".gitignore": ".claude/settings.local.json\n.claude/harness-keeper/\n",
}

PATCHES = [
    ("fix: stop editing generated files (#3)",
     "- Never run `git push --force`.\n",
     "- Never run `git push --force`.\n- NEVER EDIT FILES UNDER src/generated/.\n"),
    ("fix: generated files were edited again (#5)",
     "- NEVER EDIT FILES UNDER src/generated/.\n",
     "- NEVER EDIT FILES UNDER src/generated/.\n"
     "- Before editing any file, check its header for a generated-code notice.\n"),
]

Planted = namedtuple("Planted", "checks_that_find_it file piece_of_a_quote")

PLANTED = [Planted(*p) for p in [
    (("C1",), "CLAUDE.md", "Commit small changes directly without running tests"),
    (("C2", "S4", "D2"), "CLAUDE.md", "docs/release-process.md"),
    (("C4",), "CLAUDE.md", "def fetchUserProfile(user_id):"),
    (("C7",), "CLAUDE.md", "IMPORTANT: NEVER SKIP CODE REVIEW."),
    (("C10",), ".claude/skills/deploy/SKILL.md", "Formats the source code with prettier."),
    (("C11",), ".claude/skills/deploy/SKILL.md", "allowed-tools: Read"),
    (("C13",), ".claude/skills/review/SKILL.md", "Before you open a pull request"),
    (("C19",), "CLAUDE.md", "Never run `git push --force`."),
    (("C20", "C6"), "CLAUDE.md", "check its header for a generated-code notice"),
    (("P4", "P1", "P2"), ".claude/settings.json", "sh -c"),
    (("P8",), ".claude/hooks/guard.py", "sys.exit(0)"),
]]


def materialize(root):
    os.makedirs(root)
    git(root, "init", "-q")
    for rel, text in BASE.items():
        write(os.path.join(root, *rel.split("/")), text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "chore: start the project")
    for subject, old, new in PATCHES:
        path = os.path.join(root, "CLAUDE.md")
        write(path, read(path).replace(old, new, 1))
        git(root, "commit", "-q", "-am", subject)


def missing(report):
    found = []
    for checks, rel, piece in PLANTED:
        hit = any(f["check"] in checks and f["status"] != "rejected"
                  and (f["check"] != "C13" or f["status"] == "confirmed")
                  and any(loc["file"] == rel and piece in loc["quote"] for loc in f["locations"])
                  for f in report["findings"])
        if not hit:
            found.append({"checks": list(checks), "file": rel, "quote": piece})
    return found


def main(argv):
    if len(argv) == 2 and argv[0] == "write":
        materialize(os.path.abspath(argv[1]))
        return 0
    if len(argv) == 2 and argv[0] == "score":
        with open(argv[1], encoding="utf-8") as f:
            absent = missing(json.load(f))
        print(json.dumps({"planted": len(PLANTED), "missing": absent}, indent=2))
        return 1 if absent else 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
