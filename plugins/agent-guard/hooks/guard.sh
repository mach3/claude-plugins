#!/bin/sh
# Entry point of agent-guard. Called from hooks.json; lets guard.py make the decision.
#
# When a hook command is missing or exits abnormally, Claude Code goes on running the tool.
# That would silently disable the guard where python3 is missing, so this returns ask
# when python3 is missing or guard.py exits abnormally (fail closed).
# No external commands (dirname, cat, ...) are used, so this works even with an empty PATH.

# When bash runs as sh it may inherit set -e / -u and friends from an exported SHELLOPTS
set +aCeu

ask() {
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask","permissionDecisionReason":"[agent-guard] %s"}}\n' "$1"
  exit 0
}

command -v python3 >/dev/null 2>&1 || ask "cannot judge the command because python3 was not found"

case "$0" in
  */*) here=${0%/*} ;;
  *) here=. ;;
esac

# -I: ignore the user's PYTHONPATH and site-packages. Only the standard library is needed
answer=$(python3 -I "$here/guard.py") || ask "the guard script exited abnormally"
[ -n "$answer" ] && printf '%s\n' "$answer"
exit 0
