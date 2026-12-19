---
name: enter
description: Move the session into an existing git worktree of the repository, given its name under .claude/worktrees/ or its path, with Claude Code's EnterWorktree tool. Never creates one. Use when the user says "/worktree:enter <name>", "enter the worktree <name>", "switch to the worktree <name>" or "go into that worktree"; do not use to create a worktree (use /worktree:init), or to leave or remove one (use /worktree:leave or /worktree:exit).
allowed-tools: EnterWorktree Bash(git worktree list:*) Bash(git rev-parse --show-toplevel)
---

# Enter

Move the session into a worktree that already exists.

## 1. Find it

Run each command as a Bash call of its own:

```bash
git worktree list --porcelain
git rev-parse --show-toplevel
```

If the first fails, report its error and stop.

Take the target from the skill's argument:

- **A path** (the argument contains `/`): resolve it against the session's current directory. It matches the entry whose `worktree` path is the same once both are resolved (symlinks followed).
- **A name**: it matches each entry whose path ends with `/.claude/worktrees/<name>`, compared without regard to case.

With no argument, no match, or more than one match, show the worktrees as `/worktree:list` does, say which names and paths can be given, and stop. Never create a worktree.

When the match is the session's toplevel (the second command's output, resolved), say the session is already there and stop.

## 2. Enter

Call `EnterWorktree` with `path` set to the matched entry's `worktree` path. If its schema is not loaded, load it with ToolSearch first. Never pass `name`: that creates a worktree.

If it refuses, report its message as it is and stop. From inside a worktree session it accepts only worktrees under `.claude/worktrees/` of the same repository.

## 3. Report

Report the worktree's path and branch, and:

- a worktree entered by path is not removed when the session ends;
- `/worktree:leave` returns the session and keeps the worktree, and `/worktree:exit` removes it and its branch;
- when the session was already in another worktree, that one is left on disk as it was.
