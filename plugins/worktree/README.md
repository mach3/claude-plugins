# worktree

Skills for working in git worktrees.

## Install

```sh
claude plugin marketplace add mach3/claude-plugins
claude plugin install worktree@mach3
```

Requires `git` (2.36 or later) and Python 3.9 or later (standard library only).

## Skills

### `/worktree:init`

Creates a worktree for the work, moves the session into it, and runs `/worktree:setup` there. The worktree is made by Claude Code's built-in mechanism (the `EnterWorktree` tool), so it lives under `.claude/worktrees/` on a new branch from the `worktree.baseRef` setting, `.worktreeinclude` is applied, and Claude Code's own exit and cleanup work as usual. Asking Claude to exit the worktree lets you keep or remove it. When you end the session in it, Claude Code removes it without asking if it holds no work (no changed or untracked files and no new commits; gitignored files such as the ones `/worktree:setup` copied do not count) and the session is unnamed, and asks otherwise.

The name comes from the argument (`/worktree:init fix-login`), otherwise from the task in the conversation with its issue or PR number (`29-worktree-init`), otherwise Claude Code picks one. It is normalized to lowercase ASCII letters, digits, `.`, `_` and `-`. If a worktree of that name, or a leftover `worktree-<name>` branch, already exists, it uses `<name>-2`, `<name>-3` and so on instead: Claude Code would otherwise resume the old worktree, or reset the leftover branch and lose its unmerged commits.

Leaving a worktree returns the session to the directory it was started in, so first it checks that directory with `scripts/session_dirs.py`. When the session was started inside a linked worktree, which another session may remove, or in a directory that no longer exists, it stops with nothing changed and asks you to start a new session in the main checkout. When the repository's main worktree is bare, or the start directory cannot be determined, it goes on and says so in its report. When the session is already in a worktree session Claude Code started (`--worktree` or an earlier `EnterWorktree`), it stops and asks you to leave that worktree first. It never creates a worktree with `git worktree add`, enters one by path, or removes one.

### `/worktree:setup`

Prepares the worktree you are in. A new worktree has none of the main checkout's ignored files, so `.env` and local settings are missing, and dependencies are not installed. Claude Code's `.worktreeinclude` covers only worktrees Claude Code creates, at creation time, from a list in each repository. This skill works in any linked worktree, needs no list, and can be run again later to sync.

1. Lists the main checkout's files that this worktree ignores, leaving out dependency, build and cache directories, nested repositories, and large directories
2. Copies the ones the work needs that are absent here (environment files, local settings, credentials) without asking, since that overwrites nothing, and lists afterwards what it copied and what it left out and why; you can ask it to copy any file it left out
3. For a file that already exists here with different content, shows which keys or how many lines differ and which side is newer, and replaces it only if you choose to, after backing up the old copy
4. Proposes setup commands for the worktree root from its lockfiles (`pnpm`, `npm`, `yarn`, `bun`, `uv`, `poetry`, `pipenv`, `bundle`, `composer`), `.gitmodules`, `.envrc`, `mise.toml` and the project's README, CLAUDE.md and CONTRIBUTING, and runs them one at a time after you approve them

The report of what was copied, the choice for each differing file and the commands to approve come in one message, so one reply settles them. When there is nothing to choose or approve, that message is the report and it does not wait.

It never shows the values in the files it copies, never copies a file this worktree does not ignore (a copy could be committed), and never deletes anything. When the repository's main worktree is bare, it asks which worktree to copy from.

It does not create or remove worktrees.

### `/worktree:list`

Lists the repository's worktrees from `git worktree list`: each one's path, its branch (or `detached` or `bare`), whether it is locked and why, and the name `/worktree:enter` takes for the ones under `.claude/worktrees/`. It marks the one the session is in.

### `/worktree:enter`

Moves the session into an existing worktree with Claude Code's `EnterWorktree` tool, given a name (`/worktree:enter 46-worktree-exit`, matched against `.claude/worktrees/<name>` without regard to case) or a path. The target must already be in `git worktree list`; it never creates one. From inside a worktree session, Claude Code accepts only worktrees under `.claude/worktrees/` of the same repository. A worktree entered this way is not removed when the session ends. Like `/worktree:init`, it first checks the directory the session was started in, and stops when that is inside a linked worktree or no longer exists.

### `/worktree:leave`

Returns the session to the directory it was in before it entered the worktree, with `ExitWorktree` and `keep`. The worktree and its branch stay on disk, and are no longer removed when the session ends. When that directory no longer exists, it does not call `ExitWorktree`; when `ExitWorktree` still leaves the session in the worktree, it says so. Either way it tells you how to release the lock, unless the lock names another running process.

### `/worktree:exit`

Removes the worktree the session is in, when it is directly under `.claude/worktrees/`, with Claude Code's `ExitWorktree` tool. The tool also works where the Bash sandbox keeps git from removing a worktree:

1. Checks the worktree: it stops when there are uncommitted or untracked files (counted even when `status.showUntrackedFiles` is `no`), initialised submodules, the git directory a deinitialised submodule left behind, or a detached HEAD, or when it is the main worktree. It also stops when the branch `worktree-<name>`, which is deleted with the worktree, has commits that no other local branch and no remote-tracking branch has. The session stays where it is
2. When the session entered the worktree with `/worktree:enter`, leaves it with `keep` and enters it again by name, because `ExitWorktree` does not remove a worktree entered by path. This also takes over the lock that a session which has ended left on it
3. Removes the worktree and `worktree-<name>`. It does not ask when there are no new commits: running the skill is the request. When there are, it shows which branch is kept and which is deleted, and asks; after you agree, it checks the worktree again before it removes anything
4. Reports each branch that is left, such as the task branch you switched to, with the `git branch -d` command that deletes it. It never deletes one itself

A worktree made with `git worktree add` directly under `.claude/worktrees/` is removed the same way. For a worktree anywhere else, for one with a lock you set yourself, and for one entered by path by a session that was started in another linked worktree, it returns the session, removes nothing, and gives the commands that remove the worktree and its branches. For a lock that names another running process, it gives no commands. When the session was started inside the worktree, when the directory it was started in no longer exists, or when `ExitWorktree` leaves the session in the worktree, it removes nothing and gives the commands to run after the session ends.

When it stops after it has left the worktree in step 2, the session ends up back where it started and the worktree is kept, as with `/worktree:leave`. When the session made the worktree or entered it by name, step 2 is skipped, and the session stays in the worktree when it stops, such as when you do not agree. A removal that fails partway returns the session in either case.

Know before you run it:

- Gitignored files in the worktree, such as a `.env` that `/worktree:setup` copied, are deleted with it, as Claude Code's own cleanup does.
- Another session that entered the same worktree with `/worktree:enter` holds no lock, so the check does not notice it. `ExitWorktree` does, and refuses to remove the worktree while that session is running.
- A remote-tracking branch counts as having a commit even when the branch is gone from the remote. A squash-merged `worktree-<name>` without one counts as having commits of its own; delete that worktree yourself.

### Scripts

| Script | Does |
|---|---|
| `skills/setup/scripts/worktree_files.py` | `scan` lists the candidates with their status (`new`, `same`, `differs`, `blocked`), a masked summary of each difference, and what it skipped and why. `copy` creates new files exclusively, and replaces a differing file only with `--overwrite` and the content hash shown to you, after a backup into the worktree's git directory; the new contents are staged there too, never in the working tree |
| `skills/setup/scripts/setup_steps.py` | Lists the setup commands the files at the worktree root call for |
| `skills/exit/scripts/worktree_check.py` | Read-only: the current worktree's path, name and branch, the main worktree's path, the branch `worktree-<name>` and the commits only it has, the worktree's uncommitted and untracked files, and its initialised submodules or, when there are none, the git directory a deinitialised one left behind; refuses the main worktree and a detached HEAD |
| `scripts/session_dirs.py` | Read-only: the directory the session was started in, where `ExitWorktree` returns, and whether it is in a linked worktree or gone; the current worktree, and whether its lock is this session's, another running process's, or stale. It reads the session's transcript, an internal Claude Code format, and reports `unknown` when it cannot |
| `scripts/worktree_list.py` | Not run on its own: the parser of `git worktree list --porcelain -z` that `worktree_files.py` and `worktree_check.py` share |

The setup scripts and `worktree_check.py` run git only in the current worktree: the main checkout is read as plain files, and the worktree's own ignore rules decide what counts as ignored. Claude Code's worktree-isolated sessions refuse git commands that run outside their worktree.

## Hook

A skill's `allowed-tools` lets its scripts run without asking, but only until the turn ends: after you reply to an approval, every script call would ask again. The plugin's PreToolUse hook (`hooks/allow_scripts.py`) allows a Bash command when the whole command is `python3` running one of this plugin's own scripts (`scripts/*.py` or `skills/*/scripts/*.py`) with plain arguments. Anything else, including any shell syntax such as `;`, `|`, `>` or `$`, is left to your permission rules and other hooks.

Because of this hook, `worktree_files.py copy` runs without a permission prompt. Its own checks keep it safe: it copies only current candidates, never replaces a file without `--overwrite` and the matching hash, and backs up what it replaces.

## License

MIT
