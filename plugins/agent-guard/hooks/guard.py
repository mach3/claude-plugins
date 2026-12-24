#!/usr/bin/env python3
"""The body of agent-guard's PreToolUse(Bash) hook. Called from guard.sh.

Reads the hook input JSON on stdin and prints a decision as JSON only for ask / deny.
Printing nothing lets the command through. Exceptions during the check become ask (fail closed).
"""
import json
import os
import sys

# With -I the script's directory is not on sys.path, so add it explicitly
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent_guard.config import ConfigError, load_config  # noqa: E402
from agent_guard.engine import evaluate  # noqa: E402

TAG = "[agent-guard]"
# Commands longer than this ask without analysis, so the check always finishes well within the hook timeout.
MAX_COMMAND_BYTES = 100_000


def emit(decision, reason):
    sys.stdout.write(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": f"{TAG} {reason}",
        }
    }) + "\n")


def main():
    data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    if data.get("tool_name", "Bash") != "Bash":
        return
    tool_input = data.get("tool_input") or {}
    command = tool_input.get("command") or ""
    if len(command.encode("utf-8")) > MAX_COMMAND_BYTES:
        emit("ask", f"the command is too long to check ({len(command)} characters)")
        return
    try:
        config = load_config()
    except ConfigError as e:
        emit("ask", f"cannot judge because the configuration is invalid: {e}")
        return
    result = evaluate(command, data.get("cwd") or os.getcwd(), config,
                      disable_sandbox=tool_input.get("dangerouslyDisableSandbox") is True)
    if result:
        emit(result.decision, result.reason)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        emit("ask", f"an error occurred during the check: {e!r}")
