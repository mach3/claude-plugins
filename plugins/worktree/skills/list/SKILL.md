---
name: list
description: List the repository's git worktrees with their branches, mark the one the session is in, and give the name /worktree:enter takes for each one under .claude/worktrees/. Use when the user says "/worktree:list", "list the worktrees", "which worktrees are there" or "which worktree am I in"; do not use to create, enter, leave or remove a worktree.
allowed-tools: Bash(git worktree list:*) Bash(git rev-parse --show-toplevel)
---

# List

Show the repository's worktrees. Run each command as a Bash call of its own:

```bash
git worktree list --porcelain
git rev-parse --show-toplevel
```

If the first fails, report its error and stop. The second fails in a bare repository; then no entry is the session's.

The output has one block per worktree, the main worktree first. For each, show:

- its path (the `worktree` line);
- its branch, from `branch refs/heads/<name>`, or `detached` or `bare`;
- `locked`, with the reason when the line has one; Claude Code locks a worktree it created while the session that created it is inside;
- its name, when the path is under `/.claude/worktrees/`: the last path segment, which `/worktree:enter <name>` takes;
- a mark on the one whose path is the session's toplevel. Compare resolved paths, so a symlink such as `/tmp` and `/private/tmp` on macOS does not hide the match.

Add nothing else, and change nothing.
