# flow

Skills for the everyday development flow.

## Install

```sh
claude plugin marketplace add mach3/claude-plugins
claude plugin install flow@mach3
```

Requires `git` and Python 3.9 or later (standard library only).

## Skills

### `/flow:commit`

Commits the working tree, split by concern.

1. Reads staged, unstaged and untracked changes
2. Groups them into self-contained commits: an implementation with its tests, a manifest with its lockfile, both halves of a rename. When everything shares one concern, the plan has one commit
3. Presents the plan, with a Conventional Commits message for each commit, and waits for approval
4. Stages each group by file name and commits it, in order

The messages take a prefix and an issue number from the branch name:

| Branch | Message |
|---|---|
| `feat/PROJ-123-add-login` | `PROJ-123 feat: add login` (asks first unless recent commits already start with `PROJ-`) |
| `fix/42-login-redirect` | `fix: fix the login redirect (#42)` |
| `release/v2.1.0` | `v2.1.0 fix: ...` (asks first) |

Arguments are hints: `/flow:commit fix login bug` builds a message on `fix login bug`.

It never uses `git add -A`, `git add .` or `git add -p`, never unstages what you staged without asking, and never pushes. Before committing it warns about secrets, build output, editor files, large binaries and logs.

Two scripts do the mechanical parts, so they give the same answer every time: `scripts/branch_ids.py` reads the prefix and issue number from the branch name, and `scripts/check_files.py` flags files to warn about. Staging and committing stay as plain `git` commands the agent runs one at a time, so permission rules and hooks that inspect Bash commands still see them.

#### For other skills

A skill that has already staged exactly what to commit, and had its message approved, can call:

```
/flow:commit --pre-approved <message>
```

This commits the index as it is, without a plan or another approval. The safety check still runs.

## License

MIT
