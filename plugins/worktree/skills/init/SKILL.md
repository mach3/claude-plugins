---
name: init
description: Create a new git worktree with Claude Code's built-in worktree mechanism (EnterWorktree), move the session into it, and then prepare it with /worktree:setup. Names the worktree from the argument or the task at hand. Use when the user says "/worktree:init", "create a worktree", "start this work in a new worktree" or "work in a worktree"; do not use to prepare the current worktree (use /worktree:setup), to enter an existing worktree, or to leave or remove one.
allowed-tools: EnterWorktree
---

# Init

Create a worktree for the work, move the session into it, and prepare it. Running this skill is the user's explicit request to work in a new worktree.

The worktree is created only with Claude Code's `EnterWorktree` tool, given a `name`. That way Claude Code owns it: it lives under `.claude/worktrees/` on a new branch from the `worktree.baseRef` setting, `.worktreeinclude` is applied, and leaving it (with `ExitWorktree` or at the end of the session) offers to keep or remove it.

## 1. Name

Take the name from the first of these that applies:

1. The skill's argument.
2. The task in the conversation: a short kebab-case slug of it, a few words long, prefixed with the issue or PR number when there is one (for example `29-worktree-init`).
3. Nothing: pass no name, and `EnterWorktree` generates one.

Normalize a given or derived name to one segment that `EnterWorktree` and git accept:

- lowercase it, then keep ASCII letters `a-z`, digits, `.`, `_` and `-` only; turn every other character, including `/`, spaces and non-ASCII letters, into `-`;
- collapse each run of `-` into one, and each run of `.` into one;
- cut to 64 characters, then trim `.`, `_` and `-` from both ends.

When the name is in words outside ASCII (for example Japanese), first turn it into a short English kebab-case slug with the same meaning. If the result has no letter or digit, pass no name.

## 2. Create and enter

Call `EnterWorktree` with `name` set to the name, or with no arguments when there is no name. If its schema is not loaded, load it with ToolSearch first. Never pass `path`: a worktree entered by path is not removed by Claude Code's cleanup.

If `EnterWorktree` refuses, report its message and stop. Do not run `/worktree:setup`, and do not retry another way. When the refusal is because the session is already in a worktree session (one Claude Code started with `--worktree` or `EnterWorktree`), tell the user to leave that worktree first (end the session there, or ask Claude to exit the worktree) and run `/worktree:init` again.
## 3. Setup

Invoke `/worktree:setup` and follow it completely. It runs in the new worktree, since the session has moved there, and asks before it copies or runs anything.

## 4. Report

Report the worktree's path and branch, setup's report, and that leaving the worktree offers to keep or remove it.

## Never

- Create a worktree any other way than `EnterWorktree` with `name` (no `git worktree add`, no `path`)
- Call `ExitWorktree`
- Copy files or run setup commands outside `/worktree:setup`
