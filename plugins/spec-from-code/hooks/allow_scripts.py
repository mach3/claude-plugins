#!/usr/bin/env python3
"""PreToolUse hook: allow a Bash command that only runs one of this plugin's own scripts.

A skill's allowed-tools grant ends when the user replies or a background task
finishes, so later script calls in the same skill run would ask for permission.
"""
import json
import os
import re
import shlex
import sys

SHELL_SYNTAX = set(";&|<>$`(){}*?[]!#~\\\n\r")
SCRIPT_PATH = re.compile(r"^(?:scripts|skills/[a-z0-9-]+/scripts)/[a-z0-9_]+\.py$")


def allows(command, root):
    if not isinstance(command, str) or not root or SHELL_SYNTAX & set(command):
        return False
    try:
        argv = shlex.split(command)
    except ValueError:
        return False
    if len(argv) < 2 or argv[0] != "python3" or argv[1].startswith("-"):
        return False
    root = os.path.realpath(root)
    script = os.path.realpath(argv[1])
    rel = os.path.relpath(script, root)
    return bool(SCRIPT_PATH.match(rel.replace(os.sep, "/"))) and os.path.isfile(script)


def main():
    try:
        payload = json.load(sys.stdin)
        command = payload.get("tool_input", {}).get("command")
        allowed = payload.get("tool_name") == "Bash" and allows(
            command, os.environ.get("CLAUDE_PLUGIN_ROOT"))
    except Exception:
        return 0
    if allowed:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "permissionDecisionReason": "[spec-from-code] spec-from-code's own script",
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
