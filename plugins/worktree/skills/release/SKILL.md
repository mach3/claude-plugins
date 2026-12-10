---
name: release
description: Remove the worktree this session runs in, after checking that nothing would be lost. Run inside a worktree made by /worktree:create; takes no name. Stops on uncommitted changes and on local files placed at creation that changed since, mentions an unpushed branch, then removes the worktree and its worktree.json and keeps the branch. Use when the user says "/worktree:release", "this task is done, remove the worktree", or "clean up this worktree".
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py:*)
---

# Release this worktree

Run:

```sh
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py release --worktree "${CLAUDE_PROJECT_DIR}" --registry ${CLAUDE_PLUGIN_DATA}/registry.json
```

It prints JSON.

- `"status": "removed"`: report the path, the branch (kept), and every entry of `notes` (no upstream, unpushed commits, a changed `.claude/settings.local.json`). Tell the user the worktree is gone, so this session has no working directory left: they can close the tab or exit.
- `"status": "refused"`: report every entry of `blockers` and `notes`.
  - When the blockers can be resolved (commit or stash the changes, copy a changed local file back to the main worktree), say how, and offer to do the safe part.
  - When `force_command` is present, show it as the command **the user** can run in a terminal outside Claude to remove the worktree anyway, discarding what the blockers name. Never run it yourself, and never run anything with `--force`: the script refuses `--force` from Claude, and getting around that is not allowed.
- `error: ...` on stderr: this is not a worktree made by `/worktree:create`, or something else is wrong. Report it.

The branch is never deleted.
