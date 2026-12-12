# flow

Skills for the everyday development flow: committing, reviewing, and tuning tests and comments.

## Install

```sh
claude plugin marketplace add mach3/claude-plugins
claude plugin install flow@mach3
```

Requires `git` and Python 3.9 or later (standard library only). Some skills also use `diff` and `patch` (`/flow:comment-optimize`), `lsof` (the E2E guard in the test skills), and `gh` (pull-request targets).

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

### `/flow:principles`

Twenty-four engineering principles that steer judgment while designing, implementing, debugging, testing and migrating. Adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack) by Lauren Tan, under the MIT license in `skills/principles/LICENSE`.

- **apply** (default): read the principle whose condition matches before deciding, and name the principles that changed a choice.
- **review** (`/flow:principles review [target]`): check a change against the principles and report findings by severity, without editing. The default target is the uncommitted diff.

### `/flow:redteam`

Adversarial review of code, a diff, a pull request, a document or a design. It picks at least three independent angles, launches one subagent per angle in parallel, verifies each finding against the target, and reports them by severity. Angles that could not be reviewed are reported apart from "no findings". It checks that the subagents left the repository clean, and it never applies fixes.

### `/flow:test-essentials`

A quick, single-pass test check for a change. It adds tests only for critical behaviors from a closed list (at most five), removes task-added tests that cannot fail, duplicate others, or pin implementation details, and flags task-added tests that guard nothing the intent asked for. One read-only subagent analyzes by reading; nothing is measured.

### `/flow:test-optimize`

The thorough, measured version. A gap loop closes test gaps found by coverage and hand-made mutations, then a prune loop removes tests that cannot fail or only repeat others. Each loop runs at most five rounds. Mutations run only in a disposable copy of the working tree. `gap` or `prune` runs one loop.

### `/flow:comment-optimize`

Keeps a comment only when it says something the code, tests and types cannot: exported API docs, a specific reason, a warning with its consequence, or a tracked TODO. A claim about behavior becomes a test, what a name or a type can say moves into the code, and the rest is deleted. The default scope is the change; paths widen it. It never changes behavior, and `--dry-run` reports without editing. The run's own edits are written to a patch with the command that reverses it.

### Scripts

The mechanical steps run as scripts, so they give the same answer every time:

| Script | Used by | Does |
|---|---|---|
| `scripts/scope.py` | principles, test-essentials, test-optimize, comment-optimize | Finds the task's base (HEAD on the default branch, otherwise the merge-base with it) and the changed lines. Reports a detached HEAD or an upstream other than the default branch and the branch's own origin copy, so the skill asks instead of guessing |
| `skills/comment-optimize/scripts/snapshot.py` | comment-optimize | Keeps the original of each edited file and writes the run's changes as a reversible patch |
| `skills/test-optimize/scripts/copy_tree.py` | test-optimize | Makes a fresh disposable copy per run, syncs edited tests into it, and checks that a mutation was restored |
| `skills/test-optimize/scripts/ledger.py` | test-optimize | Records the mutation ledger and derives the kill matrix: zero-kill, subsumed and sole-killer tests, and which removals would leave a mutation undetected |

Only the agent that runs the skill calls them; subagents get plain commands.

The issue-to-pull-request skills were checked end to end.

## License

MIT. `skills/principles` adapts pstack by Lauren Tan, under its own MIT license in `skills/principles/LICENSE`.
