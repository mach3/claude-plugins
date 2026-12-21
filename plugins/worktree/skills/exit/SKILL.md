---
name: exit
description: Remove the git worktree the session is in, and its branch. Checks it for uncommitted files first, returns the session with ExitWorktree keep, and then removes the worktree and deletes the branch only when every commit is merged, asking for permission before it removes anything. Works for worktrees made by /worktree:init, entered with /worktree:enter, or made with `git worktree add`. Use when the user says "/worktree:exit", "remove this worktree", "delete this worktree" or "clean up this worktree"; do not use to leave a worktree and keep it (use /worktree:leave), or to remove a worktree the session is not in.
allowed-tools: ExitWorktree Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/worktree_check.py:*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/session_dirs.py:*)
---

# Exit

Remove the worktree the session is in, and its branch. The worktree is removed with git after the session has left it, whether or not the session created it.

Run each `python3` script command in this skill exactly as written, as a Bash call of its own, with no
variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a
permission prompt.

## 1. Check

```bash
python3 ${CLAUDE_SKILL_DIR}/scripts/worktree_check.py
```

On exit 1, report its message and stop. Otherwise it prints `worktree`, `branch`, `dirty` and `submodules`. When `dirty` is not empty, name those files and stop: commit, stash or remove them first. When `submodules` is not empty, name them and stop: git does not remove a worktree with submodules, or with the git directory a deinitialised one left behind, without forcing it. In both cases the session has not moved and nothing has changed.

## 2. Leave

`ExitWorktree` returns the session to the directory it was started in. First check that it still exists:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/session_dirs.py
```

When `status` is `missing`, do not call `ExitWorktree`: report that the session cannot return to `start_dir`, which no longer exists, and that nothing changed. When the session is in a worktree session Claude Code started, it still is: ending the session lets Claude Code remove the worktree itself, without asking if it holds no work and the session is unnamed, and asking otherwise. Then give the report in [Stuck](#stuck), saying its commands are for when the worktree is still there after the session ends.

Otherwise call `ExitWorktree` with `action` set to `keep`. If its schema is not loaded, load it with ToolSearch first.

When it reports that no worktree session is active (for example the session was started inside the worktree), say the session is not in a worktree it can leave, and stop with nothing removed.

Otherwise run `session_dirs.py` again, as above. When its `current` is still step 1's `worktree`, `ExitWorktree` could not return and left the session where it was. Do not run step 3. Report that the session could not leave, that it is no longer a worktree session, so Claude Code will not offer to remove the worktree when the session ends, and then give the report in [Stuck](#stuck).

### Stuck

Report that the worktree and the branch from step 1 are kept, and the lock from `lock` (`null` means none) with its `reason`. Then:

- when `lock.holder` is `other`, the lock names another running process, likely a Claude Code session working in the worktree: say so and give no commands;
- otherwise give the commands to run in the main checkout after ending this session, in order:
  1. `git worktree unlock <worktree>`, only when `lock` is set: when `holder` is `self`, only if `git worktree list` still shows the worktree locked then; when it is `stale`, the lock names no pid or a process that has ended or been replaced, so say the user should check its reason before unlocking;
  2. `git worktree remove <worktree>`;
  3. `git branch -d <branch>`.

## 3. Remove

From the directory the session returned to, with `worktree` and `branch` from step 1:

```bash
python3 ${CLAUDE_SKILL_DIR}/bin/worktree_remove.py <worktree> <branch>
```

It asks the user for permission: it is kept outside the plugin's hook on purpose. It refuses and removes nothing when the worktree is dirty or the branch has commits that `git branch -d` would refuse to lose; its message names them and the reference it checked. Otherwise it runs `git worktree remove`, then `git branch -d` when that succeeded, and prints the `reference` it checked and `errors`. Each error starts with the git command that failed; with no errors, both the worktree and the branch are gone.

When the `git worktree remove` error says the worktree is no longer registered, git stopped partway through deleting it: `/worktree:enter` cannot find it any more. Name the directory and ask the user to delete it and then to run `git branch -d <branch>`; do neither yourself.

When it refuses, the user declines the prompt, or any other error starts with `git worktree remove`, report what is left and why, and say:

- the session is now in the directory it returned to;
- the worktree and its branch are kept, and are no longer removed when the session ends;
- to finish, fix the cause (for example pull the main checkout so it has the merged commits, or push the branch), then run `/worktree:enter <name>` and `/worktree:exit` again.

When the error starts with `git branch -d`, the worktree was removed but its branch was not: name the branch that is left and the command that deletes it, `git branch -d <branch>`; running `/worktree:exit` again cannot, since the session is no longer in a worktree.

When a failure looks like a sandbox denial (`EPERM`, `operation not permitted`), give the user the same command to run themselves with `! `.

## 4. Report

Report the worktree and branch removed, and the reference the commits were checked against.

## Never

- Call `ExitWorktree` with `remove`
- Pass `discard_changes`, `--force`, `-f` or `-D`
- Run `git worktree remove` or `git branch` directly
- Run `worktree_remove.py` on a worktree other than the one step 1 reported
