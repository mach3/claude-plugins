---
name: sweep
description: Clean up worktrees made by /worktree:create from outside them. Lists the repository's worktrees with uncommitted changes, last commit time, port, and the processes and Herdr agents still working in each; removes the ones the user picks, never one in which a process is running. Also cleans up worktree.json files left without a worktree. Use when the user says "/worktree:sweep", "which worktrees can I delete", or "clean up old worktrees".
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py:*)
---

# Sweep worktrees

## 1. List

```sh
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py list
```

Add `--repo <path>` for a child repository and `--dir <dir>` when the user named a non-default worktree directory.

Show the `worktrees` as a table: name, branch, port, uncommitted changes (`dirty`), last commit (`last_commit`), and who is inside (`processes`, `agents`). A worktree with processes is running: say it cannot be removed until they exit, and name them so the user can close the tab. When `lsof_error` is set, say that nothing can be removed until `lsof` works.

List `orphans` separately: worktree.json files whose worktree is gone, safe to clean up.

## 2. Remove what the user picks

Ask which to remove. Never pick for them. For each one:

```sh
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py remove <path> --registry ${CLAUDE_PLUGIN_DATA}/registry.json [--repo <path>]
```

Pass the same `--repo` as in step 1.

- `"status": "removed"` or `"cleaned"`: report it, with any `notes`.
- `"status": "refused"`: report the `blockers`. When `force_command` is present, show it as the command **the user** can run in a terminal outside Claude to remove the worktree anyway. Never run it yourself, and never run anything with `--force`.

Branches are never deleted.
