---
name: enter
description: Move the session into an existing git worktree of the repository, given its name under .claude/worktrees/ or its path, with Claude Code's EnterWorktree tool. Never creates one. Use when the user says "/worktree:enter <name>", "enter the worktree <name>", "switch to the worktree <name>" or "go into that worktree"; do not use to create a worktree (use /worktree:init), or to leave or remove one (use /worktree:leave or /worktree:exit).
allowed-tools: EnterWorktree Bash(git worktree list:*) Bash(git rev-parse --show-toplevel) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/session_dirs.py:*)
---

# Enter

Move the session into a worktree that already exists.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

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

## 2. Check where leaving returns

Leaving a worktree returns the session to the directory it was started in. When that directory is gone, or is a linked worktree that another session may remove, the session cannot leave the worktree it enters. Run:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/session_dirs.py
```

Act on `status`; the main checkout is the first `worktree` entry of step 1's list:

- `linked`: stop with nothing changed. Say the session was started in `start_dir`, inside the linked worktree `worktree`; leaving would return there, and would strand the session if that worktree were removed first. Tell the user to start a new session in the main checkout and run `/worktree:enter` again.
- `missing`: stop the same way, saying `start_dir` no longer exists, so leaving could not return anywhere.
- `bare`: go on, and say in the report that leaving returns to `start_dir`, in the worktree `worktree`, which must not be removed while this session is in the one it enters.
- `unknown`: go on, and say in the report that the directory leaving returns to could not be determined (`reason`), and that it must not be a worktree that may be removed meanwhile.
- `ok`: go on. A session started in the main checkout that is now in a worktree session gets `ok`, and switches worktrees as before.

## 3. Enter

Call `EnterWorktree` with `path` set to the matched entry's `worktree` path. If its schema is not loaded, load it with ToolSearch first. Never pass `name`: that creates a worktree.

If it refuses, report its message as it is and stop. From inside a worktree session it accepts only worktrees under `.claude/worktrees/` of the same repository.

## 4. Report

Report the worktree's path and branch, the note from step 2 when it gave one, and:

- a worktree entered by path is not removed when the session ends;
- `/worktree:leave` returns the session and keeps the worktree. `/worktree:exit` removes a worktree directly under `.claude/worktrees/`, and gives the commands that remove any other;
- when the session was already in another worktree, that one is left on disk as it was.
