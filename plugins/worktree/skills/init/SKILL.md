---
name: init
description: Create a new git worktree with Claude Code's built-in worktree mechanism (EnterWorktree), move the session into it, and then prepare it with /worktree:setup. Names the worktree from the argument or the task at hand. Use when the user says "/worktree:init", "create a worktree", "start this work in a new worktree" or "work in a worktree"; do not use to prepare the current worktree (use /worktree:setup), to enter an existing worktree (use /worktree:enter), or to leave or remove one (use /worktree:leave or /worktree:exit).
allowed-tools: EnterWorktree Bash(git worktree list:*) Bash(git branch --list -i:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/session_dirs.py:*)
---

# Init

Create a worktree for the work, move the session into it, and prepare it. Running this skill is the user's explicit request to work in a new worktree.

The worktree is created only with Claude Code's `EnterWorktree` tool, given a `name`. That way Claude Code owns it: it lives under `.claude/worktrees/` on a new branch from the `worktree.baseRef` setting, `.worktreeinclude` is applied, and Claude Code cleans it up when the session leaves it.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## 0. Check where leaving returns

Leaving a worktree returns the session to the directory it was started in. When that directory is gone, or is a linked worktree that another session may remove, the session cannot leave the new worktree later. Run:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/session_dirs.py
```

Then act on `status`:

- `linked`: stop with nothing changed. Say the session was started in `start_dir`, inside the linked worktree `worktree`; leaving the new worktree would return there, and would strand the session if that worktree were removed first. Tell the user to start a new session in the main checkout and run `/worktree:init` again. To name the main checkout, run `git worktree list --porcelain` and take its first `worktree` line; if it fails, say "the repository's main checkout" without a path.
- `missing`: stop the same way, saying `start_dir` no longer exists, so leaving the new worktree could not return anywhere.
- `bare`: go on, and say in the report that leaving returns to `start_dir`, in the worktree `worktree`, which must not be removed while this session is in the new one.
- `unknown`: go on, and say in the report that the directory leaving returns to could not be determined (`reason`), and that it must not be a worktree that may be removed meanwhile.
- `ok`: go on.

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

## 2. Make sure the name is free

`EnterWorktree` does not refuse a name in use. When a worktree of that name exists, it resumes that worktree as it is. When only the branch `worktree-<name>` is left (the worktree was removed with `git worktree remove`), it resets that branch to the base without a warning, and unmerged commits on it are lost. So check the name before calling it, with each command as a Bash call of its own:

```bash
git worktree list --porcelain
git branch --list -i worktree-<name>
```

If either command fails, report its error and stop; do not read an error message as a collision. Otherwise the name is in use when a `worktree` line of the first ends with `/.claude/worktrees/<name>`, compared without regard to case (the file system and git's branch refs may not tell case apart), or the second prints a branch. Then try `<name>-2`, `<name>-3` and so on (shortening `<name>` so the whole stays within 64 characters) until one is free on both counts, and use it. For each candidate, run `git branch --list -i` again; the `git worktree list` output from the first check can be reused. Skip this step when there is no name.

## 3. Create and enter

Call `EnterWorktree` with `name` set to the name, or with no arguments when there is no name. If its schema is not loaded, load it with ToolSearch first. Never pass `path`: a worktree entered by path is not removed by Claude Code's cleanup.

If `EnterWorktree` refuses, report its message and stop. Do not run `/worktree:setup`, and do not retry another way. When the refusal is because the session is already in a worktree session (one Claude Code started with `--worktree` or `EnterWorktree`), tell the user to leave that worktree first (end the session there, or ask Claude to exit the worktree) and run `/worktree:init` again.

If the result says an existing worktree was resumed, say so plainly in the report: it may hold an earlier session's commits and files.

## 4. Setup

Invoke `/worktree:setup` and follow it completely. It runs in the new worktree, since the session has moved there, copies the new ignored files the work needs, and asks before it replaces a file or runs anything.

## 5. Report

Report the worktree's path and branch, the name you started from when step 2 moved to another one, the note from step 0 when it gave one, setup's report, and how leaving works: asking Claude to exit the worktree keeps or removes it as the user chooses; ending the session removes it without asking when it holds no work (no changed or untracked files and no new commits; gitignored files, such as the ones setup copied, do not count) and the session is unnamed, and asks otherwise.

## Never

- Create a worktree any other way than `EnterWorktree` (no `git worktree add`, no `path`)
- Pass `EnterWorktree` a name that step 2 found in use
- Call `ExitWorktree`
- Copy files or run setup commands outside `/worktree:setup`
