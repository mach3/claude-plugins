# flow

Skills for the everyday development flow: carrying an issue through to a mergeable pull request, committing, reviewing, and tuning tests and comments.

## Install

```sh
claude plugin marketplace add mach3/claude-plugins
claude plugin install flow@mach3
```

Requires `git` and Python 3.9 or later (standard library only). Some skills also use `gh` and `curl` (the issue and pull-request skills, and pull-request targets), `diff` and `patch` (`/flow:comment-optimize`), and `lsof` (the E2E guard in the test skills).

## Skills

### From issue to pull request

Eight skills carry a piece of work from an issue to a pull request that is ready to merge. Each one stops for your approval before anything leaves your machine: filing an issue, editing an issue or pull request body, opening a pull request, or posting the record of a review.

```
/flow:issue → /flow:plan → /flow:build (runs /flow:polish) → /flow:pr → /flow:review → /flow:revise (runs /flow:polish) → /flow:gate
```

`/flow:next` tells you where the work stands and which of them to run next. When `/flow:review` finds nothing to handle, skip `/flow:revise`. [`/flow:review`](#flowreview) also works outside this flow, on someone else's pull request.

They read issues written with either English headings (Summary, Changes, Completion criteria, …) or Japanese ones (概要, 対応内容, 完了条件, …), and the implementation plan inside the `<!-- implementation-plan:start -->` and `<!-- implementation-plan:end -->` markers.

#### `/flow:next`

Reads, without changing anything, where the work stands: the branch, the linked issue and its plan, uncommitted changes, unpushed commits, and the branch's pull request. It reports the stage and the next step, with the reason in one line: a `/flow:` command, or a step you do by hand, such as pushing. Pass an issue number (`/flow:next 23`) when the branch name does not name the issue. For an open pull request it looks for the record of a review: without one it says that none is recorded and names `/flow:review`, and with one it names `/flow:gate`, which judges checks, reviews and threads and gives the next step for each must and want item. When the conversation holds a review whose findings are not handled yet, it names `/flow:revise`. It never runs the next skill.

#### Order checks

`/flow:build`, `/flow:pr` and `/flow:revise` check, when they start, that the steps before them are done, and stop naming the missing step and the command for it:

| Skill | Stops when | Can be skipped |
|---|---|---|
| `/flow:build` | the issue has no implementation plan | yes |
| `/flow:build` | the plan markers are malformed | no |
| `/flow:pr` | on the default branch or a detached HEAD | no |
| `/flow:pr` | the linked issue has no plan, or malformed plan markers | yes for no plan, no for malformed markers |
| `/flow:pr` | uncommitted changes that belong to this work | yes |
| `/flow:pr` | the branch does not equal its copy on origin | no |
| `/flow:revise` | on the default branch or a detached HEAD | no |
| `/flow:revise` | unpushed commits | yes |
| `/flow:revise` | the branch is not on origin, or is behind or diverged from it | no |

To skip a step that can be skipped, say so explicitly, in the arguments, earlier in the conversation, or in reply to the stop; the skill then names the skipped step in its report. A step the skill cannot work without stops it even then. When they finish, the same three skills end their report with the next step (`/flow:pr` names `/flow:review`, and `/flow:gate` after it), so you do not need `/flow:next` after each of them.

#### `/flow:issue`

Drafts a GitHub issue from your request and the conversation, shows the whole draft, and files it after you approve it. The headings follow the repository's recent issues (Japanese or English); in a repository without issues, they follow the language of the conversation.

#### `/flow:plan`

Investigates an issue and the code, asks you about the decisions it cannot make alone, red-teams the approach, and has a lower-tier model check that the plan can be implemented without guessing. For code that judges text by patterns or keywords, the plan lists the inputs the code must and must not match, and each becomes a test. After you approve the plan, it writes it into the issue body, together with any fixes to statements in the issue that the plan's decisions overturned. Work that belongs elsewhere is split off into a new issue through `/flow:issue`.

#### `/flow:build`

Implements the plan from an issue (or a document or the conversation) on a task branch, checks it, runs `/flow:polish`, and leaves the result uncommitted for you to review.

When it starts outside a linked worktree, it first asks once whether to move into one, so that your main checkout keeps its branch and files. It offers a new worktree, any existing one for the issue, and the current checkout, and names the uncommitted changes, and the commits not on the remote default branch, that a new worktree would not have. It does not ask when you have already said where to work, or when the checkout is already on the issue's task branch and you have not asked for a worktree; when you asked for one and it is not clear which, it asks. Inside a linked worktree it stays there, unless you asked for another one; when Claude Code refuses the move, as it does for a new worktree from inside a worktree session, it says why and asks whether to build where it is. When the checkout it builds in is on the issue's task branch, it goes on with that branch, unless you asked for another. It moves with the [worktree](../worktree) plugin when that is installed, and otherwise with Claude Code's own `EnterWorktree` tool, which installs nothing and copies only the ignored files that `.worktreeinclude` lists. The unused `worktree-<name>` branch that comes with a new worktree is renamed to the task branch; when it cannot be, it is kept and the report names it.

#### `/flow:polish`

The quality pass after implementing: a static scan (fallow, where the project uses it), `/simplify`, `/flow:comment-optimize`, `/flow:test-essentials`, `/flow:principles review`, and `/code-review`. Which steps run is decided by the kinds of the changed lines that `scripts/scope.py` reports, so a comment-only change skips the steps that have nothing to check, and the report names the kinds behind each skip. It verifies each finding before fixing it, and leaves the result uncommitted.

`/code-review` runs at `high` on the whole change. When its fixes changed something that matters, such as control flow, contracts or tests, a closing pass at `medium` reviews only the diff those fixes made. Both passes also return the findings rated `nit`; one is fixed only when its failure can be shown, someone would meet it in realistic use, and the fix is small. The report lists every finding it did not apply with the reason, the fixes no review has seen, and the behaviors its fixes added without a test.

#### `/flow:pr`

Drafts a pull request from the branch's commits, its diff, the linked issue and the conversation, including why the changes were made. It checks the issue's completion criteria against what was verified, writes a criterion verified by a live check in this session as a record that `/flow:gate` can count, lists places to look at closely under Review Points, the `/flow:polish` fixes no review has seen among them, and whatever still needs a decision under Open Items, and opens the pull request after you approve the exact draft. It then names `/flow:review` with the new pull request's number as the next step. It never pushes.

#### `/flow:revise`

Collects the open review threads and comments, and the findings of a `/flow:review` run in the same conversation, checks each against the code, and proposes a triage (fix, body edit, decline, out of scope, answer only). After you approve the triage, it makes the fixes in the working tree, runs `/flow:polish` on them, and proposes updates to the pull request and issue bodies when the fixes change what they say, or when that `/flow:polish` run leaves fixes no review has seen, findings that need a decision, untested behaviors or cases only a live run or reading can check. It also records a live check you report after the pull request is open, and moves an Open Items item you have decided to Design Decisions, or one you call only a place to look at to Review Points; with nothing to fix, it only proposes those body updates. For a review from `/flow:review`, it also drafts the record: one pull request comment that names the reviewed commit and lists only the findings that led to a change. It posts the record after you approve it together with the body updates, before you push the fixes. That is its only comment; it never replies to or resolves a thread.

#### `/flow:gate`

Judges, read-only, whether a pull request can be merged: GitHub's state (draft, conflicts, checks, reviews when the repository requires them, unresolved threads), and the pushed code against the linked issue's completion criteria, decisions and scope, checked by a subagent that did not write the code. A completion criterion that only a live run can show counts as verified once the body records the check at the pull request's head commit, with who ran it and what was observed; the report lists it with who ran it. A record you carry to a later commit, judging that the commits since do not affect the check, keeps the commit the check ran on and says where it was carried and why. It reports READY, FIX FIRST or BLOCKED, with the next step for each must and want item. Each item under the body's Open Items is a want item; Review Points items are shown without affecting the verdict, unless the body has no Open Items section, in which case they are want items. After FIX FIRST, you merge once every want item is handled, running it again after a push or a body edit.

### `/flow:commit`

Commits the working tree, split by concern. On a task branch, it first asks for `/flow:polish` when code changed after the last `/flow:polish` run has not been through it.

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

Two scripts do the mechanical parts, so they give the same answer every time: `scripts/branch_ids.py` reads the prefix and issue number from the branch name, and `skills/commit/scripts/check_files.py` flags files to warn about. Staging and committing stay as plain `git` commands the agent runs one at a time, so permission rules and hooks that inspect Bash commands still see them.

#### For other skills

A skill that has already staged exactly what to commit, and had its message approved, can call:

```
/flow:commit --pre-approved <message>
```

This commits the index as it is, without a plan or another approval. The safety check still runs.

### `/flow:principles`

Twenty-four engineering principles that steer judgment while designing, implementing, debugging, testing and migrating. Adapted from [pstack](https://github.com/cursor/plugins/tree/main/pstack) by Lauren Tan, under the MIT license in `skills/principles/LICENSE`.

- **apply** (default): read the principle whose condition matches before deciding, and name the principles that changed a choice.
- **review** (`/flow:principles review [--base <rev>] [target]`): check a change against the principles and report findings by severity, without editing. The default target is the uncommitted diff; `--base` reviews everything since that commit.

### `/flow:redteam`

Adversarial review of code, a diff, a pull request, a document or a design. It picks at least three independent angles, launches one subagent per angle in parallel, verifies each finding against the target, and reports them by severity. Angles that could not be reviewed are reported apart from "no findings". It checks that the subagents left the repository clean, and it never applies fixes.

### `/flow:review`

Reviews a pull request the way a reader who did not write it would, with the review assets `/flow:polish` runs on your own work: `/flow:principles review`, `/code-review`, the comment criteria of `/flow:comment-optimize` and the test criteria of `/flow:test-essentials`, plus a check of the diff against the pull request body and its linked issues (intent fit). Each runs in its own subagent, all in parallel, and `scripts/scope.py --head` decides which of them run from the kinds of the pull request's changed lines, as in `/flow:polish`. The skill checks every finding against the code at the pull request's head, and the report sorts the findings into must, should, nit, question and good point, each with file, line and evidence.

Nothing is checked out and nothing from the pull request runs: `/simplify`, fallow, the formatter, static checks and tests are named as not run, and the report shows the CI results instead. When the pull request's commits are not local, it fetches them into `FETCH_HEAD`. The subagents get only the pull request, the issues and git commands; the report says that the platform may still give them background the skill does not control. It drafts no review comments.

On your own open pull request, the report ends with the next step: `/flow:revise`, in the same conversation, when there is a must, should, nit or question finding, and `/flow:gate` when there is none; when there is none but a review unit could not run, it names `/flow:review` again. Together with `/flow:gate` it also drafts the record of the review, one comment saying that there was no finding, and posts it after you approve it. That record is the only thing it posts, and never on someone else's pull request.

Unlike `/flow:redteam`, it also reports questions and good points; unlike `/flow:gate`, it judges the code, not whether the pull request can be merged.

### `/flow:test-essentials`

A quick, single-pass test check for a change. It checks the completion criteria and the plan's test items case by case: a case counts as guarded only when the analysis can cite the input, the assertion and the change to the code the test would catch, and an unguarded one gets a test without a cap. Other critical behaviors get at most five tests. It corrects task-added tests that miss the case they were meant for, removes those that cannot fail, duplicate others, or pin implementation details, and flags those that guard nothing the intent asked for. Read-only subagents analyze by reading; nothing is measured.

### `/flow:test-optimize`

The thorough, measured version. A gap loop closes test gaps found by coverage and hand-made mutations, then a prune loop removes tests that cannot fail or only repeat others. Each loop runs at most five rounds. Mutations run only in a disposable copy of the working tree. `gap` or `prune` runs one loop.

### `/flow:comment-optimize`

Keeps a comment only when it says something the code, tests and types cannot: exported API docs, a specific reason, a warning with its consequence, or a tracked TODO. A claim about behavior becomes a test, what a name or a type can say moves into the code, and the rest is deleted. The default scope is the change; paths widen it. It never changes behavior, and `--dry-run` reports without editing. The run's own edits are written to a patch with the command that reverses it.

### Scripts

The mechanical steps run as scripts, so they give the same answer every time:

| Script | Used by | Does |
|---|---|---|
| `scripts/scope.py` | principles, polish, test-essentials, test-optimize, comment-optimize, review | Finds the task's base (HEAD on the default branch, otherwise the merge-base with it; the default branch is asked from origin, or read from origin/HEAD when origin cannot be asked) and the changed lines, and classifies each changed line as comment, code, test, doc or config. With `--head`, it compares the base with a commit instead of the working tree, so a pull request can be classified without a checkout. Reports a detached HEAD or an upstream other than the default branch and the branch's own origin copy, so the skill asks instead of guessing |
| `scripts/branch_ids.py` | commit, pr, revise, gate, review, `stage.py` | Reads the commit prefix and issue number from the branch name, and the issue the branch is for (`<type>/<number>-…` only) |
| `scripts/issue_body.py` | issue, plan, build, pr, revise, gate, review, `stage.py` | Writes an issue or pull-request body from an API response byte for byte (with `--issue`, refusing a pull request where an issue is expected), reads its sections under English or Japanese headings, and picks the heading language from the repository's recent issues |
| `scripts/merge_issue_plan.py` | plan, revise | Puts the implementation plan into the issue body, replacing the existing plan block |
| `scripts/branch_sync.py` | gate, commit, `stage.py` | Compares the current branch with its copy on origin: equal, ahead, behind, diverged, absent or unknown, and whether the working tree is dirty. Prints the default branch, asked from origin or read from origin/HEAD, which commit falls back to without a GitHub remote |
| `scripts/stage.py` | next, build, pr, revise | Finds the stage of the work and the next step for `/flow:next`, and the steps a skill still lacks (`--for build`, `pr` or `revise`), from local git state and the issue and pull requests fetched with `curl`. It lists the GitHub responses it needs, with their URLs, in one `need` list |
| `skills/polish/scripts/worktree_tree.py` | polish | Records the working tree (tracked files and the untracked ones named) as a git tree without touching the index, so the closing review and the report can take the diff of the fixes alone |
| `skills/comment-optimize/scripts/snapshot.py` | comment-optimize | Keeps the original of each edited file and writes the run's changes as a reversible patch |
| `skills/test-optimize/scripts/copy_tree.py` | test-optimize | Makes a fresh disposable copy per run, syncs edited tests into it, and checks that a mutation was restored |
| `skills/test-optimize/scripts/ledger.py` | test-optimize | Records the mutation ledger and derives the kill matrix: zero-kill, subsumed and sole-killer tests, and which removals would leave a mutation undetected |

Only the agent that runs the skill calls them; subagents get plain commands.

GitHub data reaches the scripts as files fetched with `curl`. The scripts never call `gh` or GitHub's API, because in a sandboxed project `gh` run with a pipe or a redirect, or from inside a script, fails TLS verification. The review-thread query that `/flow:revise` and `/flow:gate` share is in `queries/review_threads.graphql`.

## Hook

A skill's `allowed-tools` lets its scripts run without asking, but only until the turn ends: after you reply to an approval, or after a background task finishes, every script call would ask again. The plugin's PreToolUse hook (`hooks/allow_scripts.py`) allows a Bash command when the whole command is `python3` running one of this plugin's own scripts (`scripts/*.py` or `skills/*/scripts/*.py`) with plain arguments. Anything else, including any shell syntax such as `;`, `|`, `>` or `$` outside single quotes, is left to your permission rules and other hooks.

## License

MIT. `skills/principles` adapts pstack by Lauren Tan, under its own MIT license in `skills/principles/LICENSE`.
