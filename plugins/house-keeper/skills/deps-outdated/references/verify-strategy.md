# Risk-based verification strategy

How far to bundle dependency updates and how deeply to check them. Both `/house-keeper:deps-outdated` and `/house-keeper:deps-audit` follow this file. `/house-keeper:dead-code` uses the sections its `SKILL.md` names.

One sentence sums it up: **bundle what does readable, reversible damage when it breaks; isolate what could break for a reason nobody can find.**

## Preconditions

1. **Clean tree.** Run `git status --porcelain --untracked-files=all`, here and wherever this file says to read the status: without the option, git shows a whole untracked directory as one entry, and a file the run creates there cannot be told from the user's. Stop and ask the user to commit or stash first when a tracked file is modified or anything is staged: undoing or committing a batch would take those changes along. Other untracked files do not stop the run; record their names, and never touch or commit them. Also stop outside a git repository
2. **Package manager.** Tell it from the lockfile: `pnpm-lock.yaml` is pnpm, `package-lock.json` is npm, `yarn.lock` is yarn. Then print its version from inside the project (`pnpm --version` and so on), because settings and defaults differ between pnpm 9, 10 and 11, and between yarn v1 and yarn 2 or later (berry)
3. **Files git can restore.** Stop when there is no lockfile, or when a manifest, the lockfile or an existing `pnpm-workspace.yaml` is untracked or ignored. Before you edit any other settings file (`.npmrc`, `.yarnrc.yml`), check the same. When git cannot restore it, tell the user, and from then on keep a copy of that file in every checkpoint, with commits on too, starting with one from before the edit
4. **Installed dependencies.** When `node_modules` is missing or does not match the lockfile, install from the frozen lockfile (the commands are under "Checkpoints and undoing a batch"). In an npm workspaces project without it, `npm outdated` prints nothing and exits 0, which looks like "nothing is outdated". This install should change no tracked file, so it does not wait for the approval. Read the status again after it: when the install failed or a script of the project changed a tracked file, stop and tell the user

## Finding the check commands

"Typecheck", "unit test", "lint" and "e2e" below name kinds of checks. Find the actual commands for each project, in this order:

1. **The project's CLAUDE.md and similar documents.** When they state how to verify, follow them first
2. **A task runner's definition** (`turbo.json`, `nx.json` and the like). Prefer its pipeline tasks to the bare scripts: caching, the dependency graph and `--filter` work there
3. **`scripts` in `package.json`.** In a monorepo, look at the root and at each workspace
4. **The CI configuration** (`.github/workflows` and the like). Compare it with what you found: some checks exist only in CI

Notes:

- Checks that **depend on an environment** (e2e and integration tests that need a database, a browser, environment variables or a running service) may not run locally even when the command is known. Find out whether they can run. When they cannot, say so, cover for them with a build or similar, and write "e2e not run" in the final report
- Show the check commands to the user together with the update plan, so you agree on them before using them

## The baseline

**When the approval arrives, read the status again before anything else.** The user may have worked while the plan waited. When a tracked file is now modified or anything is staged, stop as in the first precondition. When `HEAD` is not the commit the plan was made on, go back to the preconditions and make the plan again. Add new untracked files to the recorded names.

Then run the full suite (lint, typecheck, unit tests, build, and any e2e that can run) once after the plan is approved and before the first batch. When it fails, stop, show the failures, and ask whether to go on. When the user fixes them instead, run the baseline again before the first batch, once they have committed the fix; the plan still holds as long as the manifests and the lockfile are the same. Read the status after the baseline, to know which files the checks write.

From then on, a batch **passes** when it has no failure the baseline did not have. That answers "did this fail before the update?" without taking the update back. Once a batch is applied, do not run the baseline again. When a failure of the baseline is gone in a batch that passes, take it off the baseline as you commit the batch or take the checkpoint: from then on it counts as a new one. Do the same when it is gone in the full suite after the last patch or minor batch. When the batch that fixed it is left out later, put it back.

## Edits the user makes during the run

The user can edit files while a command runs or a question waits, and the status alone does not show an edit to a file the run had already changed. So keep **comparison copies**: copies, outside the repository, of each file the run has changed and each file that holds an edit the user kept. Save them again each time the run itself has changed files (the update and code changes of a batch, a later fix, an undo), and once the user has decided about an edit.

- **Compare** the files with the last copies, and the status and `HEAD` with what they were: before the update of a batch, when the checks end, when the user replies, and right before you commit, take a checkpoint or undo a batch
- **After an update**, before you save the copies, look at what changed: the update or your own code changes must explain every changed line, in every file but the lockfile. Ask about the rest
- **A change is the checks' own only when the check is known to write that file** (build output, a report, a snapshot). Take any other change to a tracked file for the user's, during the baseline too, and ask when you are not sure. Add new untracked files to the recorded names
- **When you find an edit of the user's**, save it as a patch next to the copies, and ask what to do with it before you go on. Never lose it:
  - With commits off, it can stay in place, and every checkpoint taken from then on holds it
  - With commits on, files are committed whole. So when the edit is in a file the run changes, in any batch, ask the user to choose: let it go into that batch's commit, or keep it apart. To keep it apart, undo the batch, so that only the edit is left in the file, have them commit or stash it, and apply the batch again
  - Undoing a batch restores a file that both changed, and then applies the patch, unless the checkpoint's own copy of that file already holds the edit. When the patch does not apply, or the install fails with it, show the user the patch and ask

## Applying a batch

For each batch, in this order:

1. Update, with the commands below, and make the code changes it needs. When the update or an install fails, follow "When a batch fails its checks": it can leave the manifest changed and the lockfile not. Never force it through on your own, with `--force`, `--legacy-peer-deps` or the like
2. Check `pnpm-workspace.yaml` for an exclusion the user did not approve, as the release age policy file says
3. Compare the versions in the lockfile, and the ranges in the manifests, with the approved plan. When a range resolved to a newer version than approved, write the approved version exactly, install, put the range back, and install again: the lockfile then keeps the approved version. On yarn v1 the last install would move to the newest version again. So before it, also edit `yarn.lock`: take the key `<pkg>@<range>` off the entry that has it, if there is one (delete the entry only when it has no other key, because the other keys are the locks of other packages), and change the key `<pkg>@<version>` to `<pkg>@<range>`. Afterwards, check the version in `node_modules` too: with two entries under one key, yarn installs the newer one and gives no error. When it still differs from the plan, undo the batch and ask the user
4. Take the list of the batch's files (see "Checkpoints and undoing a batch"), and save the comparison copies
5. Run the checks for its class. When one fails, follow "When a batch fails its checks". Read the status after them, to know which files they wrote
6. Commit it, or take a checkpoint. Only then start the next batch

| | Within the semver range | Beyond it, majors included |
|---|---|---|
| pnpm | `pnpm update <pkg>` | `pnpm update <pkg> --latest`, or `pnpm add <pkg>@<version>` |
| npm | `npm update <pkg>` | `npm install <pkg>@<version>` |
| yarn v1 | `yarn upgrade <pkg>`; in workspaces, delete its entry from `yarn.lock` and run `yarn install` | `yarn add '<pkg>@<range>'`, with the range as it should stand in the manifest; when the approved version is not the newest in that range, add the exact version first and put the range back as step 3 says |
| yarn berry | `yarn up -R <pkg>` | `yarn up <pkg>@<version>` |

- For a direct dependency, when the target is not the newest version the command would pick, name the version, also within the range: a release age policy that lives only in Renovate, Dependabot or a written rule does not stop `npm update <pkg>` from taking a version inside the window. Never name a version for a transitive package with `npm install` or `pnpm add`: that adds it as a direct dependency. When the newest version in its range is inside the window, ask the user
- Keep the style of the range. `npm install <pkg>@<version>` turns a pin (`1.2.3`) or a `~` range into `^`: add `--save-exact` or `--save-prefix='~'`. With yarn berry, look at the manifest and correct the range by hand when it changed
- When a pnpm workspace declares the package as `catalog:`, do not name a version with `pnpm add`: it replaces the reference in that one manifest and leaves the catalog as it was. Change the version under `catalog` or `catalogs` in `pnpm-workspace.yaml` and run `pnpm install`; within the range, `pnpm update <pkg> -r` works too on pnpm 10 and later (pnpm 9 changes nothing and gives no error). Never update such a package with `--filter`: the catalog changes for every workspace, but the others stay locked to the old version. All the workspaces that use the entry are one batch
- Keep each package in the group it is in now (dependencies or devDependencies): `pnpm add`, `npm install` and `yarn add` need `-D` for the latter, and `-O` for optionalDependencies. At the root of a yarn v1 workspaces project, `yarn add` also needs `-W`. Do not use `yarn upgrade <pkg>@<version>` on v1: in a workspace it also adds a devDependency to `dependencies`. `yarn upgrade <pkg>` without a version changes nothing there, and gives no error
- In a pnpm monorepo, narrow the target with `--filter <workspace>`, and use `-r` for a patch bundle across all workspaces. In npm, use `-w <workspace>`. In yarn, run the command in the workspace's directory
- `pnpm update` also raises the range in `package.json` of a direct dependency; `npm update` changes only the lockfile. Both are expected

## Checks per class

Two rules come before the classes:

- **Packages that must move together count as one package.** These are packages tied by peer dependencies or released in step, such as `react`, `react-dom` and their `@types`, or a framework and its own plugins. Raise them in one batch, in the class of the largest change among them. Put in only the ones that cannot be raised alone. Do not rely on the package manager to stop a mismatch: npm can install one with only a warning
- **In 0.x, the first number that is not zero counts as the major.** 0.4 to 0.5 is a major, and so is 0.0.3 to 0.0.4, because semver ranges allow a breaking change there

### Patch (only x.y.Z goes up)

- The risk of a behavior change is close to nothing, so update them together, in a monorepo across all workspaces
- Checks: typecheck and unit tests, once for the bundle

### Minor (x.Y.z goes up)

Split by the nature of the dependency:

- **Tooling** (lint, format, code generation and other devDependencies that do not affect what runs): bundle them. Checks: lint, typecheck and tests, once for the bundle
- **Runtime** (the framework, state management, HTTP clients, loggers and anything else that acts at run time): one at a time, with typecheck and unit tests after each. Real behavior changes in a minor are not rare

When in doubt, treat it as runtime: err on the side of isolating.

### Major

- **Always one at a time** (one package, or one group that must move together). With two unrelated majors raised together, nobody can tell which one broke things. Never mix here
- Checks: the full suite

### After the last patch or minor batch

Patch and minor batches get lighter checks than majors. So run the full suite once more after the last of them: before the first major, or at the end when there is no major. Otherwise the first major gets the blame for something an earlier batch broke.

When that run fails, stop and ask the user to choose:

- fix it forward, as a batch of its own
- leave the batch at fault out: go back to the checkpoint before it, and apply the later batches again, each with its checks. With commits off, first delete the `complete` file of every later checkpoint, so that none of them is taken for the last one. With commits on, going back means `git revert` of the commits from the newest down to the faulty one, and then an install from the frozen lockfile; say so when you ask

After either choice, repeat the full suite. Start the first major, or finish, only once it passes.

## Updating a major

1. **Delegate the changelog study to a subagent** (Explore or general-purpose). For example: "Study the breaking changes and migration steps of `<pkg>` from v`<current>` to v`<target>`, and return a bulleted summary of only the items that could affect this project. Also check where the repository uses the package (the main files that import it)." Do not read through release notes in the main context
2. Judge the impact from the summary, and show the user the code changes you expect before updating. Go on without waiting for a reply, unless the update changes how the project itself behaves, its public API or its supported environments, needs another dependency, or makes you rewrite code rather than adjust the calls: then ask first
3. Update, change the code, run the full suite
4. When it passes, take a checkpoint or commit, one major at a time

## Checkpoints and undoing a batch

Several uncommitted batches can sit in the same manifest and lockfile. So a batch is undone to the last checkpoint, never with `git stash` or a checkout of the whole tree: those would take the earlier batches along.

**The files of a batch** are what the status shows as changed since the last checkpoint, once the update and the code changes are made and before the checks run. Take the list again before each re-run when you made more fixes. Do not assume it is one manifest and the lockfile: a major changes source files, and an install can change `pnpm-workspace.yaml`. Files that only the checks write (build output, reports) are not part of any batch: read the status after the baseline and after each batch's checks too, and leave what appeared or changed there out of the next list, unless the next batch itself changes the file.

**The checkpoint** is the state after the last batch that passed:

- With commits on, it is `HEAD`, plus copies of any settings file git cannot restore (see the preconditions)
- With commits off, it is `HEAD` plus copies. After each batch passes, make a new numbered directory under one temporary directory outside the repository, and copy into it every file the run has changed or created so far and every file that holds an edit the user kept, with its path, a list of the files the run deleted, and the recorded names of the user's untracked files, and the commit `HEAD` is at. Write an empty file named `complete` last: a directory without it was cut off or dropped, and is not a checkpoint. Name the directory in your message when you make it, and in the final report

**After an interrupted run** with commits off, the tree holds its batches, and the next run stops at the first precondition. When the user can name the checkpoint directory of that run, offer to go back to its last checkpoint (the highest number with a `complete` file) by the steps below, so that they can commit or stash the batches that passed. Do it only when `HEAD` is still the commit the checkpoint names. You cannot tell the changes of that run from what the user did afterwards, so first list every file that would be overwritten or removed, and wait for the user to confirm. When no directory has a `complete` file, there is no checkpoint to go back to: say so, and leave the changes in the tree to the user.

**To undo a batch**, bring every file that differs now, and every file in the checkpoint, back to its state at the checkpoint. Leave out a file whose change came from neither the run nor its checks: it is the user's, so ask about it instead of restoring it. For a file that both the batch and the user changed, see "Edits the user makes during the run".

1. The checkpoint holds a copy: copy it back
2. The checkpoint lists it as deleted: remove it
3. Otherwise, `HEAD` has it: `git restore --source=HEAD --staged --worktree -- <file>`, naming each file
4. Otherwise the batch created it: remove it, but only when its name is not among the recorded names of untracked files, including those added after a wait. Those belong to the user

Then install from the frozen lockfile, so that `node_modules` matches it: `pnpm install --frozen-lockfile`, `npm ci`, `yarn install --frozen-lockfile` (v1) or `yarn install --immutable` (berry).

## When a batch fails its checks

1. Compare with the baseline to confirm that the update caused the failure. When the update or an install itself failed, look at what it has already changed, save the comparison copies, and read the error:
   - The package caused it (a peer dependency conflict, a failing install script): go on with item 2
   - It has nothing to do with the package (no network): tell the user what the batch has already changed, and ask whether to try again or to undo it. After undoing it, stop, and report this batch and the remaining ones as not done
2. If it did, estimate the cost of the fix and ask the user: fix it now, or skip this package?
3. When the update is the cause, undo only after the user chooses to skip. Undo the batch, then apply it again without that package, with its checks, when it held others. Record "skipped", with the reason, in the final report
4. Do not go on to the next update while the cause is unknown

## Commits

These skills have no commit procedure of their own. They commit only when the user asks for it.

1. **The approval gate offers it.** Show the batches as a table with `#`, type, target (packages and files) and a proposed commit message. One row is one batch by the rules above: the patch bundle, the tooling minor bundle, one runtime minor, or one major, where packages that must move together count as one. In an audit, each override added, raised or removed is also a row, and so are, together, the audit exclusions to add and the obsolete ones to remove. An exclusion that goes because its vulnerability is now fixed belongs to the row of that fix. Then say in the text that you will commit each batch if the user asks for it, that a plain "go ahead" leaves everything uncommitted, and that uncommitted batches cannot be split into commits later, because they all rewrite the same manifest and lockfile
2. **Only an explicit request turns commits on**, in reply to the gate or earlier in the conversation. When it came earlier, the gate says that commits are on. With commits on, approving the plan also approves the messages in the table
3. **Commit each batch as soon as it passes, before starting the next one.** Follow the user's or the project's commit rules, and their commit skill when there is one: for example, stage the files of the batch by name and call `/flow:commit --pre-approved <message>`. Without any, run `git add -- <files>` and then `git commit -m "<message>"`, as separate calls. Never add files that are not part of the batch
4. **Confirm that the commit succeeded before the next batch.** When it fails, is held back, or a commit hook changes files, stop: keep the files, report the state of the index, and do not start the next batch. Its changes would mix into the same files
5. **When a batch no longer matches its approved row** (a package was skipped, or its contents changed), confirm that row again before committing it
6. **With commits off**, take a checkpoint instead, go on to the next batch, and leave everything uncommitted at the end
