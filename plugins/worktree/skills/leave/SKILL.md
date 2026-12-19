---
name: leave
description: Return the session from the git worktree it is in to the directory it started from, with Claude Code's ExitWorktree tool and keep, leaving the worktree and its branch on disk. Use when the user says "/worktree:leave", "leave the worktree", "go back to the main checkout" or "step out of the worktree but keep it"; do not use to remove the worktree (use /worktree:exit).
allowed-tools: ExitWorktree
---

# Leave

Call `ExitWorktree` with `action` set to `keep`. If its schema is not loaded, load it with ToolSearch first.

When it reports that no worktree session is active (for example the session was started inside the worktree), report that as it is: there is nothing to return to.

Otherwise report:

- the directory the session is now in;
- the worktree's path and branch, which stay on disk;
- the worktree is no longer removed when the session ends: `/worktree:enter <name>` goes back into it, and `/worktree:exit` from inside it removes it and its branch.

## Never

- Call `ExitWorktree` with `remove`, or pass `discard_changes`
