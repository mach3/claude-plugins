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

From a linked worktree made outside Claude Code (for example with `git worktree add`), it still creates the new worktree under the main checkout's `.claude/worktrees/`, branched from `worktree.baseRef` rather than from the branch you are on, and leaves the worktree you started in as it is. When the session is already in a worktree session Claude Code started (`--worktree` or an earlier `EnterWorktree`), it stops and asks you to leave that worktree first. It never creates a worktree with `git worktree add`, enters one by path, or removes one.

### `/worktree:setup`

Prepares the worktree you are in. A new worktree has none of the main checkout's ignored files, so `.env` and local settings are missing, and dependencies are not installed. Claude Code's `.worktreeinclude` covers only worktrees Claude Code creates, at creation time, from a list in each repository. This skill works in any linked worktree, needs no list, and can be run again later to sync.

1. Lists the main checkout's files that this worktree ignores, leaving out dependency, build and cache directories, nested repositories, and large directories
2. Copies the ones the work needs that are absent here (environment files, local settings, credentials) without asking, since that overwrites nothing, and lists afterwards what it copied and what it left out and why; you can ask it to copy any file it left out
3. For a file that already exists here with different content, shows which keys or how many lines differ and which side is newer, and replaces it only if you choose to, after backing up the old copy
4. Proposes setup commands for the worktree root from its lockfiles (`pnpm`, `npm`, `yarn`, `bun`, `uv`, `poetry`, `pipenv`, `bundle`, `composer`), `.gitmodules`, `.envrc`, `mise.toml` and the project's README, CLAUDE.md and CONTRIBUTING, and runs them one at a time after you approve them

The report of what was copied, the choice for each differing file and the commands to approve come in one message, so one reply settles them. When there is nothing to choose or approve, that message is the report and it does not wait.

It never shows the values in the files it copies, never copies a file this worktree does not ignore (a copy could be committed), and never deletes anything. When the repository's main worktree is bare, it asks which worktree to copy from.

It does not create or remove worktrees.

### Scripts

| Script | Does |
|---|---|
| `skills/setup/scripts/worktree_files.py` | `scan` lists the candidates with their status (`new`, `same`, `differs`, `blocked`), a masked summary of each difference, and what it skipped and why. `copy` creates new files exclusively, and replaces a differing file only with `--overwrite` and the content hash shown to you, after a backup into the worktree's git directory; the new contents are staged there too, never in the working tree |
| `skills/setup/scripts/setup_steps.py` | Lists the setup commands the files at the worktree root call for |

Git runs only in the current worktree: the main checkout is read as plain files, and the worktree's own ignore rules decide what counts as ignored. Claude Code's worktree-isolated sessions refuse git commands that run outside their worktree.

## Hook

A skill's `allowed-tools` lets its scripts run without asking, but only until the turn ends: after you reply to an approval, every script call would ask again. The plugin's PreToolUse hook (`hooks/allow_scripts.py`) allows a Bash command when the whole command is `python3` running one of this plugin's own scripts (`scripts/*.py` or `skills/*/scripts/*.py`) with plain arguments. Anything else, including any shell syntax such as `;`, `|`, `>` or `$`, is left to your permission rules and other hooks.

Because of this hook, `worktree_files.py copy` runs without a permission prompt. Its own checks keep it safe: it copies only current candidates, never replaces a file without `--overwrite` and the matching hash, and backs up what it replaces.

## License

MIT
