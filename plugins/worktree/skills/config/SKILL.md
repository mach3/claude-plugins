---
name: config
description: Read or change the worktree plugin's settings, kept in git config. worktree-plugin.dir (where worktrees go, default <repo>/.worktrees), worktree-plugin.portRange (default 3001-3999) and worktree-plugin.portHint (free text telling /worktree:create how the project takes its port, e.g. "PORT in .env.local"). Use when the user says "/worktree:config", "put worktrees somewhere else", "change the port range", or "this project reads its port from ...".
allowed-tools: Bash(git config --show-origin:*)
---

# Worktree settings

| Key | Meaning | Default |
|---|---|---|
| `worktree-plugin.dir` | Where worktrees go. A relative path is relative to the repository's main worktree | `.worktrees` |
| `worktree-plugin.portRange` | Ports to assign, as `<low>-<high>` | `3001-3999` |
| `worktree-plugin.portHint` | Free text for `/worktree:create`: how this project takes its dev server port | none |

## Show

```sh
git config --show-origin --get-regexp '^worktree-plugin\.'
```

Show each value with where it comes from (repository or global), and the default for keys that are not set.

## Change

1. Confirm the key and the new value. Check a `portRange` has the `<low>-<high>` form with `1 <= low <= high <= 65535`.
2. Ask whether it is for this repository only or global (all repositories). Repository settings win over global ones. For `portHint`, suggest this repository; for `dir`, mention that a global absolute path collects worktrees of every repository in one place, so two repositories cannot then use the same worktree name.
3. Run it:

   ```sh
   git config [--global] worktree-plugin.<key> '<value>'
   ```

   To remove a setting: `git config [--global] --unset worktree-plugin.<key>`.
4. Show the result as in "Show".

Changing `dir` or `portRange` does not move or renumber existing worktrees.
