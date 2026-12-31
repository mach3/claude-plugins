---
name: leave
description: Return the session from the git worktree it is in to the directory it started from, with Claude Code's ExitWorktree tool and keep, leaving the worktree and its branch on disk. Use when the user says "/worktree:leave", "leave the worktree", "go back to the main checkout" or "step out of the worktree but keep it"; do not use to remove the worktree (use /worktree:exit).
allowed-tools: ExitWorktree Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/session_dirs.py:*)
---

# Leave

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

`ExitWorktree` returns the session to the directory it was started in. First check that it still exists, and note `current`, the worktree the session is in:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/session_dirs.py
```

When `status` is `missing`, do not call `ExitWorktree`: report that the session cannot return to `start_dir`, which no longer exists, that it stays in `current`, and the lock line below. When the session is in a worktree session Claude Code started, it still is: when the session ends, Claude Code removes that worktree without asking if it holds no work and the session is unnamed, and asks otherwise; to keep it, choose keep when asked, or commit or name the session first.

Otherwise call `ExitWorktree` with `action` set to `keep`. If its schema is not loaded, load it with ToolSearch first.

When it reports that no worktree session is active (for example the session was started inside the worktree), report that as it is: there is nothing to return to.

Otherwise run `session_dirs.py` again, as above. When its `current` is the same as before, `ExitWorktree` could not return: report that the session is still in `current`, which is kept, that it is no longer a worktree session, and the lock line below, instead of the report that follows.

The lock line: when `lock` is `null`, there is no lock to report. When `lock.holder` is `self`, say that `git worktree unlock <current>`, run in the main checkout after this session ends, releases the lock this session holds, if `git worktree list` still shows it then. When it is `other`, name the lock's `reason`: another running process, likely a Claude Code session, holds it. When it is `stale`, name the `reason` and say the lock names no pid or a process that has ended or been replaced, so `git worktree unlock <current>` releases it once the user has checked the reason.

Otherwise report:

- the directory the session is now in;
- the worktree's path and branch, which stay on disk;
- the worktree is no longer removed when the session ends: `/worktree:enter <name>` goes back into it, and `/worktree:exit` from inside it removes it when it is directly under `.claude/worktrees/`, and otherwise gives the commands that do.

## Never

- Call `ExitWorktree` with `remove`, or pass `discard_changes`
