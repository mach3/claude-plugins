# worktree

Sets up a Git worktree for a task and starts Claude in it. A bundled script does the deterministic part (branch, worktree, port, rollback); Claude does the part that needs judgment (which ignored files to copy, how the project takes its port).

## Install

```sh
claude plugin marketplace add mach3/claude-plugins
claude plugin install worktree@mach3
```

Requires `git`, `lsof` (for `/worktree:sweep`) and Python 3.9 or later (standard library only). Herdr is optional: with it, the new session opens in its own tab.

## Layout

```
<repo>/.worktrees/<name>/
├ worktree.json   # name, branch, port, from, created_at, copied
└ <repo_name>/    # the worktree itself
```

- `.worktrees/` is added to `.git/info/exclude` on first use. `worktree.json` sits outside the worktree's root, so neither the repository nor the worktree tracks it.
- `<name>` is used as is for the worktree and the initial branch. It is usually a ticket or issue number; rename the branch in the new session once the work is clear. A name with `/` makes nested directories.
- `copied` lists the files placed at creation with their SHA-256, so removal can tell when one was edited.

## Skills

### `/worktree:create <name> [--from <ref>] [--dir <dir>] [--repo <child>] [-- <prompt>]`

1. Claude lists the ignored files of the repository's main worktree and picks what to copy: configuration and secrets (`.env.local`, `.claude/settings.local.json`, editor settings) yes, regenerable output (`node_modules`, build output, caches, logs) no. It asks only about unclear ones.
2. The script creates the branch from the remote default branch, fetched first (or `--from`), adds the worktree, copies the files, assigns a free port and writes `worktree.json`. On any failure, or on Ctrl-C, it undoes what it did, except the harmless `.git/info/exclude` line.
3. The port goes into the project's dotenv file through the script, so Claude never reads the file's secrets. For other setups Claude tells you where to put it.
4. With Herdr, a new tab runs `claude` in the worktree with the port in `WORKTREE_PORT`, and receives the prompt after `--` if one was given. Without Herdr, the command to run is printed.

An existing branch of that name is fast-forwarded to the start point only when it has no commits of its own, no upstream, and nothing outside the default branch; otherwise it is used as is. When `origin/<name>` exists and `--from` is not given, the new branch tracks it.

`--repo <child>` makes the worktree of a child repository, inside that child, so a session there still reads the parent's `CLAUDE.md`.

### `/worktree:release`

Run inside a worktree. Stops on uncommitted changes and on files placed at creation that changed since (a changed `.claude/settings.local.json` is only reported), and mentions an unpushed branch. Otherwise removes the worktree and its `worktree.json`, and keeps the branch. The tab stays open with the report.

Ignored files that were not placed at creation, such as `node_modules` and build output, are deleted with the worktree.

### `/worktree:sweep`

Cleanup from outside: lists the repository's worktrees with uncommitted changes, last commit time, port, and the processes and Herdr agents working in each. A worktree in which any process has its working directory (a running Claude, a dev server, a shell left in a tab) cannot be removed. You pick the rest. It also cleans up `worktree.json` files whose worktree is gone, when the worktree directory is inside the repository (a directory shared by several repositories cannot tell whose they are).

### `/worktree:config`

Reads and writes the settings, in `git config` (repository settings win over global ones):

| Key | Meaning | Default |
|---|---|---|
| `worktree-plugin.dir` | Where worktrees go; relative to the main worktree. When several repositories share one absolute directory, names must be unique across them | `.worktrees` |
| `worktree-plugin.portRange` | Ports to assign | `3001-3999` |
| `worktree-plugin.portHint` | Free text telling `/worktree:create` how the project takes its port, e.g. `PORT in .env.local` | none |

## Ports

`worktree.json` is the source of truth. A new port is one that no other `worktree.json` holds and that binds on `127.0.0.1` and `::1`. To see the worktrees of every repository, the plugin keeps a list of their paths in its data directory; it holds paths only. Removing a worktree frees its port.

## `--force`

`release` and `remove` refuse what would lose work. The command they print with `--force` removes the worktree anyway. It is for humans only: the script refuses `--force` when `CLAUDECODE` is set, and the skills never run it. Run it in a plain terminal, not inside Claude or a shell started from it.

## Script

`scripts/worktree.py` has the subcommands `create`, `set-env`, `launch`, `release`, `list` and `remove`; each prints one JSON object. It only deletes the worktree (through `git worktree remove`), `worktree.json` and directories left empty.
