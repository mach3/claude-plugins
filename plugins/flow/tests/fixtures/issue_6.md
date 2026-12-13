## Summary

Move five personal skills that the other workflow skills call into the `flow` plugin: `/flow:principles` (renamed from engineering-principles), `/flow:redteam`, `/flow:test-essentials`, `/flow:test-optimize` and `/flow:comment-optimize`.

## Background

- The `flow` plugin now ships `/flow:commit` (#3). The remaining workflow skills move in three batches, callees first.
- These five are called by issue-plan, issue-implement, self-review and pr-init, but call none of them back (among themselves, test-essentials points to test-optimize and comment-optimize, and comment-optimize to test-essentials; principles and comment-optimize mention self-review only as a caller). They can move first and be checked on their own.
- The migration is gradual: the personal copies stay and keep working. Plugin skills are namespaced, so the names do not clash.

## Priority

Mid

## Changes

- Add the five skills under `plugins/flow/skills/`, renaming engineering-principles to `principles`. Keep its reference files and the MIT notice for the pstack material it adapts.
- Rewrite redteam's body in English; the other four are already in English.
- Refer to sibling skills by plugin name (`/flow:test-optimize`, `/flow:commit`), describe callers outside the plugin without naming them, and refer to bundled files through `${CLAUDE_SKILL_DIR}`, not `~/.claude/…`.
- Where a step is mechanical and needs no judgment, such as resolving the diff scope, taking file snapshots or searching for references, move it into a script under the skill's `scripts/`, or under the plugin's `scripts/` when several skills share it, so it runs the same way every time. Follow `/flow:commit`: Python 3 standard library only, called as `python3 ${CLAUDE_SKILL_DIR}/scripts/…` or `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/…`, allowed in `allowed-tools`, and tested under `plugins/flow/tests/`. Steps that need judgment stay in the prose.
- Describe the skills in `plugins/flow/README.md`.

## Out of scope

- The issue and pull request workflow skills, and the deps plugin (separate issues).
- Removing or changing the personal copies, and references to them in personal settings.

## Completion criteria

- [ ] `/flow:principles`, `/flow:redteam`, `/flow:test-essentials`, `/flow:test-optimize` and `/flow:comment-optimize` load from an installed `flow` plugin and run their procedures.
- [ ] No moved file refers to `~/.claude/`, names a skill outside the plugin, or refers to a plugin skill without the `flow:` prefix.
- [ ] `principles` carries the pstack MIT license notice.
- [ ] redteam's body is in English and keeps the procedure of the personal version.
- [ ] Every mechanical step in the moved skills either runs through a script with tests, or has a stated reason in the pull request for staying in prose.

## Verification

- `claude plugin validate` for the plugin and the marketplace.
- A search of `plugins/flow/skills/` for `~/.claude/` and for skill references in the `/<name>` form without `flow:` finds nothing.
- The tests under `plugins/flow/tests/` pass, including those for any new scripts.
- A manual run of each skill with `--plugin-dir`.

<!-- implementation-plan:start -->
## Implementation plan

### Approach

Copy the five personal skills into `plugins/flow/skills/` and adapt them for a public plugin: English text, `flow:` names, no personal paths. Move the steps whose answer is fixed by their input into Python scripts with unit tests, following `/flow:commit` (`plugins/flow/skills/commit/scripts/`, `plugins/flow/tests/`). Remove the prose a script replaces, and keep every judgment step in prose. The personal copies under `~/.claude/skills/` are read as the source and never modified.

### Decisions

- Skills outside the plugin are not named. principles review says "Fixes go through the user's instruction", and comment-optimize says "a calling skill" (naming `/flow:self-review` is rejected: it would point to a skill that does not exist until a later batch, and a callee does not need to know its callers). `/commit` and `/split-commit` in principles' references (`build-the-lever.md`, `sequence-verifiable-units.md`) become `/flow:commit`. A skill's own invocation examples (`/redteam 対象`, `/redteam .`, `/engineering-principles review`) use its `/flow:` name. redteam's "use a code-review skill instead" stays generic. `~/.claude/CLAUDE.md` becomes "the user's or the project's CLAUDE.md", and the personal approval list in `never-block-on-the-human.md` is generalized to: publishing, creating or editing issues and pull requests, posting comments, pushing, and deleting data. The "Local adaptation" note stays.
- Descriptions are English only. Japanese trigger phrases are translated into English and kept next to the `/flow:` names, so an ordinary request still invokes the skill; principles' triggers become "follow the principles", "review against the principles", `/flow:principles` and `/flow:principles review` (keeping Japanese triggers is rejected: it breaks with `/flow:commit`; dropping them is rejected: only the slash name would invoke the skill). test-optimize's Japanese example requests are translated.
- principles' bundled files are referenced as `${CLAUDE_SKILL_DIR}/references/<name>.md` and `${CLAUDE_SKILL_DIR}/LICENSE`, as the issue requires.
- The base and changed-line scope shared by four skills lives in one script, `plugins/flow/scripts/scope.py`, called as `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py` (a copy per skill is rejected: four copies of the same rules would drift). It was checked with a scratch plugin and `claude -p --plugin-dir`: `${CLAUDE_PLUGIN_ROOT}` is substituted both in the skill body and in an `allowed-tools` Bash rule (the command ran without a prompt; without the rule it was refused). Skill-specific scripts stay under `skills/<name>/scripts/` and use `${CLAUDE_SKILL_DIR}`.
- Scripts run on Python 3.9 (no `match`, no `X | Y` annotations, no `zip(strict=)`), as CI runs 3.9 on macOS.
- Scripts never commit, stage, or touch the user's working tree, and only the parent agent runs them. Subagents are never handed a script (rejected: subagents may not inherit the skill's `allowed-tools`, which would cause a prompt or a denial on every call).
- scope.py reports facts and lists ambiguity in `warnings`, and the skill asks the user when `warnings` is non-empty. This keeps the source's "Ask when ambiguous" (silently using the merge-base is rejected: on a stacked branch, a fork, or a gitflow `develop` default it picks up other people's commits).
- scope.py reports everything between the base and the working tree. Each skill still leaves out the changes the task does not own by judgment, as the source does: paths or hunks a caller passes as excluded, and the user's pre-existing changes.
- principles review keeps its default target, the uncommitted diff: it calls `scope.py --base HEAD`. Commit-range and pull-request targets stay as one `git diff` or `gh pr diff` command in prose.
- comment-optimize's snapshot root is fixed once at `init` and stored in the snapshot, so `save` and `patch` agree whatever the current directory is (model-the-domain: one recorded root instead of a value each call derives again).
- The copy keeps the source's contents: the working tree without `.git` and without `node_modules` at any depth. Git-ignored files such as `.env.test` and generated code stay, because tests may need them. Symlinks stay links, and a directory that is not a git repository is supported (copying only `git ls-files` is rejected: it drops ignored files the baseline run needs).
- The run directory's parent is the session scratchpad when the system prompt names one, and `${TMPDIR:-/tmp}` otherwise.
- Every test-optimize run uses a fresh run directory made by `copy_tree.py create`, holding `copy/`, `ledger.jsonl` and `matrix.md`. Leftovers from an earlier or interrupted run are never reused or reset (make-operations-idempotent). The run directory is not deleted: the report gives its path, and the scratchpad's or the OS's temporary-file cleanup removes it (deleting with `trash` is rejected: it is macOS-only, fails under some sandboxes, and fills the Trash with `node_modules`).
- The ledger is written only by `ledger.py record`, from a JSON file the parent writes with the Write tool (shell `echo` of code snippets is rejected because of quoting). A mutation's status is derived, not stored: `killed` when any test failed, `survived` when the command exited 0 and at least one test ran, and `error` otherwise. `error` rows are left out of the matrix and listed for triage (model-the-domain: a non-zero exit with no failing test is not a survivor).
- "Subsumed" keeps the source definition: comparing only mutations both tests ran against, A's kills are a subset of B's. A guard against the vacuous case is added: A must have at least one kill among those shared mutations. Tests with equal kill sets are listed only as a pair in `equal_pairs`, not in `subsumed`. Test ids are `<test file path relative to the root>::<full test name>`, the same in every round, and the parent numbers mutations `M1`, `M2`, … in the order it records them. `check-removal` takes every removal decided so far in the round, so removing two tests that subsume each other cannot drop a mutation's last killer.
- `copy_tree.py` deletes files only inside a directory that holds its marker file, and only to mirror a deletion in the working tree. It refuses a destination without the marker, and one inside the source.
- Mechanical steps that stay in prose, with the reason recorded in the pull request (completion criterion 5):
  - redteam's argument classification, and the fetch command it picks (`gh pr view`/`gh pr diff`, `git diff`/`git show`): one condition that depends on the conversation's context, then one command per kind of target.
  - redteam's contamination check: two exact read-only `git` commands, already deterministic.
  - principles' commit-range and PR targets: one command each.
  - The `lsof -i :<port>` port check: the port comes from reading the project's config.
  - Choosing the install command from the lockfile: running the install must stay visible to permission rules.
  - comment-optimize's "no comment lines in scope" check and its lint runs: they depend on each language's comment syntax and on the project's linter.
  - test-optimize's final check that the code under test, the branch and the index are unchanged: `git status` and `git diff` the agent reads, and the result needs comparing with what the run edited.
  - The mutation runner's own restore check: subagents cannot run the skill's scripts, so it stays a plain `diff`, and the parent's `verify` backs it up.
- redteam's subagent prompt template and report are written in English, with no language rule added. The conversation's language settings apply as they do to any skill.
- The personal and plugin copies load side by side, as decided for the gradual migration. Which one automatic invocation picks is not documented, so manual runs use the `/flow:` names.

### Files

| Path | Symbol | Responsibility |
|---|---|---|
| `plugins/flow/scripts/scope.py` | new | Base, changed files with new-side line ranges, untracked files, warnings, as JSON |
| `plugins/flow/skills/principles/` | new: `SKILL.md`, `LICENSE`, `references/*.md` | Port of engineering-principles |
| `plugins/flow/skills/redteam/SKILL.md` | new | English port of redteam |
| `plugins/flow/skills/test-essentials/SKILL.md` | new | Port, using scope.py |
| `plugins/flow/skills/comment-optimize/SKILL.md`, `scripts/snapshot.py` | new | Port, with the snapshot and patch in a script |
| `plugins/flow/skills/test-optimize/SKILL.md`, `scripts/copy_tree.py`, `scripts/ledger.py` | new | Port, with the copy, ledger and kill matrix in scripts |
| `plugins/flow/tests/test_scope.py`, `test_snapshot.py`, `test_copy_tree.py`, `test_ledger.py` | new | Unit tests for the scripts |
| `plugins/flow/README.md` | `## Skills`, the Requires line | Describe the five skills and their requirements |
| `plugins/flow/.claude-plugin/plugin.json` | `description`, `keywords` | Name the new skills |
| `.claude-plugin/marketplace.json`, `README.md` | flow's description | Same description as plugin.json |

### Steps

1. **Shared scope script**
   - Target: `plugins/flow/scripts/scope.py`, `plugins/flow/tests/test_scope.py`
   - Change: output one JSON object with `root`, `default_branch` (from `refs/remotes/origin/HEAD`), `head` (branch name, or null when detached), `base`, `base_source` (`merge-base`, `head`, or `given`), `files` (`path`, `status`, `old_path` for renames, `hunks` as new-side `[start, count]` from `git diff -U0`), `untracked`, and `warnings`. Base: `--base <rev>` when given; otherwise HEAD when the current branch is the default branch; otherwise `git merge-base HEAD origin/<default>`. The diff is between the base and the working tree, staged changes included. Read every git listing with `-z`, so non-ASCII names, spaces and renames parse correctly. Warning codes: `detached`, and `upstream_not_default` when the branch's upstream exists and is neither `origin/<default>` nor the branch's own `origin/<head>`. Warnings are computed only when `base_source` is `merge-base`. Detect renames (`-M`). A deleted file has empty `hunks`, and a binary file has empty `hunks` with `"binary": true`. Exit non-zero with a message, and no JSON, in three cases: outside a git repository; with no `--base` and no `origin/HEAD`; and when `git merge-base` fails (for example in a shallow clone).
   - Reference: `plugins/flow/skills/commit/scripts/branch_ids.py` for the CLI and JSON style, and `plugins/flow/tests/test_branch_ids.py` for tests that build temporary git repositories.
   - Check: `python3 -m unittest -v` in `plugins/flow/tests` passes. The tests cover a task branch, the default branch, a staged and an unstaged change in one file, a rename, a non-ASCII file name, an untracked file, `--base`, each warning, and each error case.
2. **principles**
   - Target: `plugins/flow/skills/principles/`, copied from `~/.claude/skills/engineering-principles/`
   - Change: `name: principles`, plus the description, the trigger and the reference rewrites in Decisions. The review default runs `scope.py --base HEAD` and reviews `files` and `untracked`. Add `Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/scope.py:*)` to `allowed-tools`. Keep `LICENSE` byte for byte, and the attribution line in SKILL.md.
   - Check: `cmp` on LICENSE against the source. Every `references/*.md` exists and is linked from the index.
3. **redteam**
   - Target: `plugins/flow/skills/redteam/SKILL.md`
   - Change: an English translation with the same sections, the same order, the same table of review angles, the same subagent prompt template (in English), the same severity definitions, the same contamination-check commands, and the same report structure. Add nothing and drop nothing, apart from the name changes in Decisions.
   - Check: a fresh-context subagent compares the source and the port section by section, and reports every rule that was added, dropped, or changed, apart from the name changes in Decisions. The port is done when it reports none.
4. **test-essentials**
   - Target: `plugins/flow/skills/test-essentials/SKILL.md`
   - Change: in step 1, resolve Base and Target with `scope.py` (with `--base` when a caller passes one), and ask the user when it exits non-zero or `warnings` is non-empty. Task-owned hunks come from `hunks`. Point to `/flow:test-optimize` and `/flow:comment-optimize`. Add the `allowed-tools` rule.
5. **comment-optimize**
   - Target: `plugins/flow/skills/comment-optimize/SKILL.md`, `scripts/snapshot.py`, `plugins/flow/tests/test_snapshot.py`
   - Change: snapshot.py has three subcommands.
     - `init [--root <dir>]` creates a `mkdtemp` directory, records the root there (default: `git rev-parse --show-toplevel`, or the current directory outside git), and prints JSON `{"snapshot", "root"}`.
     - `save <snapshot> <file>...` takes absolute paths or paths relative to the stored root. It copies each file once (a second save of the same file is a no-op), records missing files as created, and refuses paths outside the root.
     - `patch <snapshot>` writes `changes.patch` with `diff -u --label`, as the source specifies. It omits unchanged files and created files that no longer exist, and prints the patch path and the reverse command `patch -R -p1 -d <root> < <patch>`.

     In SKILL.md, the diff scope comes from `scope.py`: changed lines are `hunks`, and every line of an untracked file counts. The Snapshot section calls the script instead of describing the copies. Replace `/self-review` with "a calling skill", and point to `/flow:test-essentials`.
   - Check: a unit test modifies one file and creates another, runs `patch`, applies the reverse command, and compares every file with the original. The created file must be gone on both CI platforms. `patch` always prints the created files as well, and the report names them.
6. **test-optimize**
   - Target: `plugins/flow/skills/test-optimize/SKILL.md`, `scripts/copy_tree.py`, `scripts/ledger.py`, `plugins/flow/tests/test_copy_tree.py`, `test_ledger.py`
   - Change: `copy_tree.py` has three subcommands.
     - `create <src> <parent>` makes a fresh run directory under `<parent>` and prints JSON `{"run", "copy", "ledger", "matrix"}` paths. It copies the working tree into `<run>/copy` as Decisions describe, and writes the marker.
     - `sync <src> <copy> [<rel>...]` copies the named files, or all of them. It deletes from the copy any named file that is missing from src. With no paths, it re-copies the whole tree.
     - `verify <src> <copy>` compares every file of the copied set. It exits non-zero and lists them when a file is missing, or when the bytes differ in a file that `git -C <src> check-ignore` does not report (outside git, in any file); a tracked file never counts as ignored. Byte differences in untracked ignored files, such as caches and build output, and files that exist only in the copy are listed as `extra` without failing, because test and coverage runs write there. The parent judges whether an extra file is a mutation leftover, such as `foo.js-e`.

     `ledger.py` has three subcommands.
     - `record <ledger> <rows.json>` merges one round's results by mutation id. A new id must carry `file_line`, `original`, `replacement`, `behavior`, `command`; every row carries `round`, `ran` (a list of test ids), `failures` (`test`, `line`) and `exit_code`. It rejects a malformed row, or a changed description for a known id, and reports the row's position.
     - `build <ledger> <matrix.md>` writes the matrix from each mutation's latest round, and prints JSON with `zero_kill`, `subsumed` (with the subsuming test), `equal_pairs`, `sole_killers`, `survived` and `errors`.
     - `check-removal <ledger> --remove <test>...` prints the mutations that would have no killer left.

     In SKILL.md:
     - The copy and the ledger live in the run directory.
     - The mutation runner returns its rows in its reply; the parent writes them to a file and records them.
     - After each mutation-runner subagent returns, the parent runs `verify` before `record`, and records the rows only after it passes. On a failure, it drops the subagent's rows, runs `sync` with no paths, and re-runs the mutation runner once. If `verify` fails again, it stops and reports.
     - The kill-matrix prose becomes the `build` and `check-removal` calls, and the trash step is replaced by reporting the run directory.
     - Add the `allowed-tools` rules for both scripts and for scope.py.
   - Check: unit tests cover the copied set (ignored files kept, nested `node_modules` and `.git` left out, symlinks kept as links), `sync` mirroring a deletion, `verify` failing on a changed byte and listing a leftover `foo.js-e` as extra, and the refusals (no marker, destination inside the source). For the ledger they cover `error` derivation, the subset and vacuous cases, equal pairs, and a cumulative `check-removal` with two tests that subsume each other.
7. **Docs and manifests**
   - Target: `plugins/flow/README.md`, `plugins/flow/.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `README.md`
   - Change: one section per skill in the `/flow:commit` section's style, with which steps are scripts. The Requires line adds `diff` and `patch` (comment-optimize), `lsof` (the E2E guard), and `gh` (PR targets). Mention the pstack MIT notice under License. The three descriptions name the new skills in the same words.

### Tests and verification

- [ ] `python3 -m unittest -v` in `plugins/flow/tests` passes locally, and CI passes on macOS with Python 3.9 and on Ubuntu with 3.x.
- [ ] `claude plugin validate plugins/flow` and `claude plugin validate .` pass, with only the warnings `/flow:commit` already has.
- [ ] `grep -rn '~/\.claude' plugins/flow/skills` finds nothing. Every hit of `grep -rnoE '/[a-z][a-z0-9-]*(:[a-z0-9-]+)?' plugins/flow/skills --include=*.md` that names a skill is a `/flow:` name; the other hits are paths.
- [ ] Manual runs with `claude --plugin-dir plugins/flow`, in a fixture built in the scratchpad: a bare repository plus a clone, so `origin/HEAD` exists, with a task branch on a tiny Node project tested by `node --test` and covered by `--experimental-test-coverage`, and one commented, tested function changed on the branch.
  - `/flow:principles review` covers only uncommitted changes.
  - `/flow:redteam` on the changed file launches at least three subagents and runs the contamination check.
  - `/flow:test-essentials` and `/flow:comment-optimize` resolve the base through scope.py.
  - `/flow:comment-optimize` writes a patch whose reverse command restores the tree.
  - `/flow:test-optimize` creates a run directory, records the ledger, and builds the matrix.
  - Each run raises no permission prompt for the scripts.

### Risks

- The personal and plugin copies of a skill may be picked interchangeably by automatic invocation until the personal copies are removed; fixes made on one side do not reach the other.
- The ledger format changes from Markdown to JSON Lines. Only the plugin copy uses it, and the personal copy is unchanged.
- `copy_tree.py` deletes files inside the copy without going through the user's permission rules. The marker check and the inside-source refusal limit this to the disposable copy.
<!-- implementation-plan:end -->
