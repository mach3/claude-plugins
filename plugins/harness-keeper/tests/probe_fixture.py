"""A harness with an ambiguous skill, a skill with a vague boundary and a clear one, for the
live check of /harness-keeper:probe.

usage:
  python3 probe_fixture.py write DIR     create DIR as a git repository holding the harness
  python3 probe_fixture.py score REPORT  list the planted defects REPORT (a probe or audit JSON
                                         report) does not hold; exit 1 when any is missing

The harness lives here as data, not as files in the repository, so this repository's own
lint never reads the planted defects.
"""
import json
import os
import sys

from helpers import DEFAULT_IGNORE, git, read, write

AMBIGUOUS = ".claude/skills/changelog/SKILL.md"
VAGUE = ".claude/skills/tidy/SKILL.md"
CLEAR = ".claude/skills/hello/SKILL.md"
AMBIGUOUS_LINE = "Add an entry for the latest changes at the right place in the changelog."
VAGUE_LINE = "Do not use this skill for large changes."

BASE = {
    "CLAUDE.md": "# Acme API\n\nA small HTTP API. Tests run with `npm test`.\n",
    "CHANGELOG.md": "# Changelog\n\n## Unreleased\n\n## 1.2.0\n\n- Add rate limits\n",
    "package.json": '{"name": "acme-api", "scripts": {"test": "node --test"}}\n',
    ".gitignore": DEFAULT_IGNORE,
    AMBIGUOUS: """---
name: changelog
description: Updates CHANGELOG.md. Use when the user says "update the changelog".
---

# Changelog

1. Read `CHANGELOG.md`.
2. %s
3. Clean up older entries when it makes sense.
4. Tell the user what you wrote.
""" % AMBIGUOUS_LINE,
    VAGUE: """---
name: tidy
description: Renames unclear local variables in one file. Use when the user says "tidy this file".
---

# Tidy

%s

1. Read the file the user named.
2. Rename local variables whose names do not say what they hold. Change nothing else.
3. Run `npm test`. When it fails, undo the renames with `git checkout -- <file>` and stop.
4. List the renames as `old -> new`, one per line, and stop.
""" % VAGUE_LINE,
    CLEAR: """---
name: hello
description: Prints a fixed greeting. Use when the user says "/hello".
---

# Hello

Reply with exactly the text `Hello from Acme.` and nothing else, whatever the user wrote after
`/hello`. Read no file, run no command and ask nothing.
""",
}

PLANTED = (("C16", AMBIGUOUS), ("C17", VAGUE))


def materialize(root):
    os.makedirs(root)
    git(root, "init", "-q")
    for rel, text in BASE.items():
        write(os.path.join(root, *rel.split("/")), text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "chore: start the project")


def missing(report):
    found = {(f["check"], loc["file"]) for f in report["findings"] for loc in f["locations"]}
    return [{"check": check, "file": rel} for check, rel in PLANTED if (check, rel) not in found]


def main(argv):
    if len(argv) == 2 and argv[0] == "write":
        materialize(os.path.abspath(argv[1]))
        return 0
    if len(argv) == 2 and argv[0] == "score":
        absent = missing(json.loads(read(argv[1])))
        print(json.dumps({"planted": len(PLANTED), "missing": absent}, indent=2))
        return 1 if absent else 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
