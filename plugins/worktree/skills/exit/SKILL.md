---
name: exit
description: Remove the git worktree the session is in, with Claude Code's ExitWorktree tool, when it is directly under .claude/worktrees/ (made by /worktree:init, in this session or an earlier one). Stops when it has uncommitted files, or commits that no other branch has; keeps a task branch and asks first when it has new commits; gives the commands to run for a worktree anywhere else. Use when the user says "/worktree:exit", "remove this worktree", "delete this worktree" or "clean up this worktree"; do not use to leave a worktree and keep it (use /worktree:leave), or to remove a worktree the session is not in.
allowed-tools: ExitWorktree EnterWorktree Bash(git worktree list:*) Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/worktree_check.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/session_dirs.py:*)
---

# Exit

Remove the worktree the session is in. The `ExitWorktree` tool removes it, with the branch `worktree-<name>` that Claude Code made for it, also where the Bash sandbox keeps git from doing so. The tool accepts only a worktree the session entered by name; one it entered by path is left and entered again by name first.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt. When the schema of `ExitWorktree` or `EnterWorktree` is not loaded, load it with
ToolSearch first.

## 1. Check

```bash
python3 ${CLAUDE_SKILL_DIR}/scripts/worktree_check.py
```

On exit 1, report its message and stop. Otherwise it prints `worktree`, `main` (the main worktree), `name`, `branch` (checked out here), `worktree_branch` (the branch `worktree-<name>`, or null), `dirty`, `submodules` and `lost`. Below, the **kept branch** is `branch` when it is not `worktree_branch`; otherwise there is none. Stop when one of these is not empty, and name what it lists:

- `dirty`: uncommitted files. Commit, stash or remove them first;
- `submodules`: this skill does not remove a worktree with submodules, or with the git directory a deinitialised one left behind;
- `lost`: commits that only `worktree_branch` has, and that would be deleted with it. Push or merge them first. When the user says they are already merged, by a squash for example, git cannot tell: say that this skill does not remove the worktree, and how the user can: leave with `/worktree:leave`, then `git worktree remove`, and then delete the branch, which `git branch -d` refuses here, so they have to force it.

The session has not moved and nothing has changed.

## 2. Choose the route

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/session_dirs.py
```

Below, `lock` is the one in the newest output of this script whose `current` is step 1's `worktree`; `status` and `start_dir` are from this run. Take the first that applies:

1. `status` is `missing`: do not call `ExitWorktree`. Report that the session cannot return to `start_dir`, which no longer exists, and that nothing changed. When the session is in a worktree session Claude Code started, it still is: ending the session lets Claude Code remove the worktree itself, without asking if it holds no work and the session is unnamed, and asking otherwise. Then give the report in [Stuck](#stuck), saying its commands are for when the worktree is still there after the session ends.
2. `name` is null, or `lock.holder` is `other`: go to [step 5](#5-leave-and-give-commands).
3. `lock.holder` is `self`: go to [step 4](#4-remove).
4. Otherwise (no lock, or a `stale` one): go to [step 3](#3-enter-again) when `status` is `ok` or `unknown`, otherwise to [step 5](#5-leave-and-give-commands). Entering by name takes over the lock of a session that has ended, but not one that a person set.

## 3. Enter again

1. Leave as in [Leave](#leave). Go on only when the session left.
2. Run `git worktree list --porcelain`. When it fails, or no `worktree` line has exactly step 1's `worktree`, do not enter: `EnterWorktree` would create a new worktree of that name, and reset a leftover `worktree-<name>` branch. Give the report of [step 5](#5-leave-and-give-commands).
3. Call `EnterWorktree` with `name` set to step 1's `name`, each `+` in it written as `/`: Claude Code stores the name `feat/x` as the directory `feat+x`, and refuses a `+`. When it refuses, give the report of step 5 with its message.
4. Run `session_dirs.py` again. When `current` is step 1's `worktree` and `lock.holder` is `self`, go to [step 4](#4-remove). Otherwise leave as in [Leave](#leave) and give the report of step 5; when the session had entered or created another worktree, name it.

## 4. Remove

Call `ExitWorktree` with `action` set to `remove`, without `discard_changes`. When it removes the worktree, go to [step 6](#6-report). When it refuses, go by the reason it gives:

- **The session does not own the worktree**, and step 3 has not run: go to step 3 when `status` was `ok` or `unknown`, otherwise to step 5.
- **No active worktree session**: the session is in the worktree but Claude Code no longer counts it as one, as after a `keep` that could not return. Give the report in [Stuck](#stuck) and stop.
- **Commits**, and nothing else: it says that the branch is kept and no commit is lost, or it names commits and says that work is discarded permanently. The second ending alone is not enough: the tool also uses it for uncommitted files and for files saved from connectors, which `worktree_check.py` may not see. Ask the user, showing:
  - its message;
  - the kept branch, when there is one;
  - the branch that is deleted: `worktree_branch`, when it is not null. `lost` was empty, so another branch has every commit on it, whatever the message says;
  - that a task still running in the worktree would lose its directory, with the ones this session started there.

  When the user agrees, run `worktree_check.py` again, as in step 1: `discard_changes` also skips the tool's own check for uncommitted files, and files may have appeared while the question waited. Only when it exits 0, `dirty`, `submodules` and `lost` are empty and `branch` is the same as before, call `ExitWorktree` with `remove` and `discard_changes: true` right away. Otherwise report what changed and stop.
- **Anything else**, such as a task or another session still running in the worktree, or a message that fits none of the above: report it as it is and stop. Do not stop the task, and do not pass `discard_changes`.

When it says that the removal itself failed, files may already be gone. Run `git worktree list --porcelain`, and call `ExitWorktree` with `keep`, whatever either answers. Report the failure's message, whether the worktree is still registered (or that this could not be determined, when the command failed), and its path and branches as what may be left. Do not say that nothing was removed, do not give the report in Stuck, and do not delete the rest. Stop there.

In every other case where this step stops without removing the worktree, the user's refusal included, and step 3 has run, leave as in [Leave](#leave): otherwise Claude Code could remove the worktree when the session ends, which it does not do for one entered by path. Report that nothing was removed, why, and the directory the session is in.

## 5. Leave and give commands

Leave as in [Leave](#leave), and go on only when the session left. Say first that nothing has been removed, and that the worktree stays until the user runs the commands; when `lock.holder` was `other`, that it stays because of that lock. Say why this skill does not remove it: it is not directly under `.claude/worktrees/`, it has another lock than this session's, the session was started in a linked worktree or the main worktree is bare (`status` is `linked` or `bare`), or the reason that led here from step 3 or 4. Then give the [commands](#commands), to run now with `! `.

## Leave

Call `ExitWorktree` with `action` set to `keep`.

When it reports that no worktree session is active, the session has nothing to return to: it was started inside the worktree, or, when step 2's `start_dir` is outside it, an earlier `keep` could not return. Say which, and give the report in [Stuck](#stuck).

Otherwise run `session_dirs.py` again, as in step 2. When its `current` is still the worktree the session was in before `keep`, `ExitWorktree` could not return and left the session where it was. Report that the session could not leave, that it is no longer a worktree session, so Claude Code will not offer to remove the worktree when the session ends, and then give the report in Stuck. In both cases, stop there.

## Stuck

Report that the worktree and its branches are kept, and the `lock` with its `reason`, if there is one. Then give the [commands](#commands), to run after ending this session.

## Commands

When `lock.holder` is `other`, the lock names another running process, likely a Claude Code session working in the worktree: say so with its `reason`, and give no commands. Otherwise give these, in order, with the values from step 1, each quoted for the shell when it has a space or another special character:

1. `git -C <main> worktree unlock <worktree>`, only when `lock` is set. When `holder` is `self`, only if `git worktree list` still shows the worktree locked then. When it is `stale`, the lock names no pid or a process that has ended or been replaced, so say the user should check its reason before unlocking;
2. `git -C <main> worktree remove <worktree>`;
3. `git -C <main> branch -d <branch>`, for the kept branch and for `worktree_branch`, whichever there are.

## 6. Report

Report the worktree removed, and each branch that is left, with `git -C <main> branch -d <branch>` for the user to run with `! `, quoted as in [Commands](#commands):

- the kept branch;
- `worktree_branch`, when the tool's result says it could not be deleted.

## Never

- Pass `discard_changes` except as step 4 says
- Pass `--force`, `-f` or `-D`
- Run `git worktree remove`, `git worktree unlock` or `git branch -d` yourself
- Call `EnterWorktree` with `name` before step 3's check of the list, or with `path`
