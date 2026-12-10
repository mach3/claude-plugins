---
name: create
description: Set up a Git worktree for a task and start Claude in it. Creates the branch and the worktree from the latest default branch, copies the ignored local files the task needs (.env.local, local settings), assigns the worktree its own dev server port, and opens a Herdr tab running claude (or prints the command without Herdr). Use when the user says "/worktree:create 42", "make a worktree for this ticket", "start this issue in a new worktree", or when another skill or agent needs a separate worktree for delegated work. Arguments are `<name> [--from <ref>] [--dir <dir>] [--repo <child>] [-- <prompt>]`.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py:*)
---

# Create a task worktree

Arguments: `$ARGUMENTS`

The script `${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py` does every step that follows fixed rules and rolls back what it did when one fails. Your part is the judgment: which files to copy, and how the project takes the port.

## 1. Read the arguments

- `<name>`: the first argument, used as is for the worktree name and the initial branch name. It is usually a ticket or issue number (`42`, `PROJ-123`). Do not turn it into a branch name like `feat/42-...`; the branch is renamed later in the new session, once the work is clear.
- `--from <ref>`, `--dir <dir>`, `--repo <child>`: pass them through to the script.
- Everything after `--` is the initial prompt for the new session. Keep it for step 5.

When no name was given, ask for one.

## 2. Choose the files to copy

The target repository is `--repo` when given, otherwise the current one. Work in its main worktree: the first `worktree` line of `git -C <repo> worktree list --porcelain`.

List the ignored, untracked files there:

```sh
git -C <main worktree> -c core.quotePath=false ls-files --others --ignored --exclude-standard --directory
```

Sort each entry:

- **Copy**: configuration and secrets the project needs to run: `.env.local` and other `.env*` files that are not examples, `.claude/settings.local.json`, editor settings such as `.vscode/settings.json` and `.zed/settings.json`, local tool configuration such as `.codex/config.toml`.
- **Skip**: anything regenerable: `node_modules/`, build output (`dist/`, `build/`, `.next/`, `target/`), caches, logs, coverage, virtual environments.
- **Ask**: only when unsure, such as large data directories or local database files. Ask once, about all of them together.

Copy the clear-cut ones without asking. Do not open files to decide; the name and location are enough. Never print a secret file's contents.

## 3. Create the worktree

```sh
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py create <name> --registry ${CLAUDE_PLUGIN_DATA}/registry.json [--from <ref>] [--dir <dir>] [--repo <path>] --copy <path> --copy <path> ...
```

Pass one `--copy` per chosen entry, as the paths `git ls-files` printed (directories are copied recursively, regular files only). On success it prints JSON with `path`, `branch`, `port`, `from`, `copied`, `skipped` and `warnings`. On failure it prints `error: ...`, has already rolled back, and nothing is left to clean up: report the error and stop.

## 4. Hand the port to the project

Read `git -C <main worktree> config --get worktree-plugin.portHint`. It is free text the user set with `/worktree:config`, such as `PORT in .env.local`.

When the project takes its dev server port from a dotenv file (from the hint, or from what you see: a `.env.example` with `PORT=`, a framework that reads `PORT`), write the port with the script. Run it from the new worktree:

```sh
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py set-env <file> <KEY> --worktree <path>
```

It prints only `updated`, `appended` or `created`. Do not read the file yourself: it may hold secrets. The file must be ignored by git; the script refuses otherwise.

When the project takes the port some other way, edit nothing. Tell the user that the new session has the port in `WORKTREE_PORT` and where the project would need it.

## 5. Start Claude

```sh
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py launch <path> [--prompt=<initial prompt>]
```

Always pass the prompt in the `--prompt=<text>` form.

- `"status": "launched"`: a Herdr tab runs claude in the worktree, with `WORKTREE_PORT` set; `prompt_sent` says whether the prompt was delivered.
- `"status": "manual"`: no Herdr, or the tab could not be opened. Show the `command`, and the `prompt` if any, for the user to run.
- `"status": "failed"`: the tab exists but a later stage failed. Report the `tab` and the `stage`; when the prompt was not sent, tell the user to paste it into that tab.

The worktree stays in every case.

## 6. Report

In a few lines: the path, the branch and where it started (`from`), the port and where it was written, what was copied, what was skipped and why, any warnings, and how Claude was started.
