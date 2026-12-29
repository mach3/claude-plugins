---
name: dead-code
description: Find the unused files, exports and dependencies of a pnpm, npm or yarn project with knip, and remove them in batches by kind (files, then exports, then dependencies), checking each batch. Checks every finding of knip against the repository, keeps what is still used and what only a kept file uses, shows the plan and waits for approval before it changes anything; removes doubtful findings, such as files that may be loaded dynamically, only when they are named, and commits each batch only when asked. Runs knip without installing it when the project does not have it. Use when the user says "/house-keeper:dead-code", "remove the dead code", "find unused exports", "remove unused dependencies" or "run knip"; do not use to update dependencies (use /house-keeper:deps-outdated) or to refactor code that is in use.
---

# Unused files, exports and dependencies

A check that passes does not prove that a removal was right: a file loaded only at run time is missed by every check that does not load it. So most of the work comes before the approval, in telling what is unused from what knip cannot follow.

Always read these before you start:

- `${CLAUDE_SKILL_DIR}/references/knip.md` ("the knip file" below): which knip to run, how to read its result, and the temporary config
- `${CLAUDE_SKILL_DIR}/references/findings.md` ("the findings file" below): the states of a finding, and how to remove one
- `${CLAUDE_PLUGIN_ROOT}/skills/deps-outdated/references/verify-strategy.md` ("the verification strategy" below), shared with `/house-keeper:deps-outdated`. This skill uses "Preconditions", "Finding the check commands", "The baseline", "Edits the user makes during the run", "Checkpoints and undoing a batch", "When a batch fails its checks" and "Commits", and steps 4 to 6 of "Applying a batch". Where it speaks of an update or a package, read a removal or a finding. Its update commands and "Checks per class" do not apply: **every batch here gets the full suite**

## Step 0: Preconditions

1. **Shared preconditions.** Go through "Preconditions" in the verification strategy, and stop when one of them says so. With Plug'n'Play there is no `node_modules`, so the one about installed dependencies does not apply
2. **Check commands.** Find this project's actual commands as "Finding the check commands" in the verification strategy says. Ask the user when it is unclear. Note which of typecheck, tests and build the project does not have
3. **Branch.** On the default branch, propose a new one (for example `chore/remove-dead-code`) in the plan, and create it once the plan is approved
4. **Release age policy**, when the project does not have knip: `${CLAUDE_PLUGIN_ROOT}/skills/deps-outdated/references/release-age-policy.md` says where it lives. It decides which version of knip to run

## Step 1: Find and judge

Run knip as the knip file says, and read its configuration hints as it says there, for the plan.

**When knip reports more than half of the source files of a workspace**, it most likely does not know where that workspace starts. Do not judge these findings one by one. Show the user the count, what seems to start the workspace and where you read that (a script, a framework, a Dockerfile), and the entries you propose, and wait for the answer. The files can also really be unused.

Then judge every finding as the findings file says, and run knip again with the files that stay as entries, until nothing changes. For each export to remove, decide between the word and the declaration.

## Step 2: Present the plan, and wait for approval (required)

Show, in this order:

1. **The counts**, by kind and state
2. **The removable findings**, each row with an ID (`F1`, `E1`, `D1`): the files grouped by directory; the exports with one row per file, each name marked "word only" or "declaration", with what goes along; the dependencies by manifest
3. **The doubtful findings**, grouped by reason. Each group has an ID, its evidence, and what else becomes removable when it goes: run knip without the files of that group as entries to find out
4. **What is in use although knip reports it**, with the place that uses it, marked "never removed" when it also fits "report only", and the mentions in documents and comments that a removal makes wrong
5. **What is only reported**, with the reason, and the configuration hints
6. **The batches**, with a proposed commit message each, such as `chore: remove unused files`, the check commands, and which of typecheck, tests and build is missing: a wrong removal would then go unnoticed
7. **What a plain "go ahead" does**: it removes the removable findings, commits nothing unless the user already asked for commits, and saves no configuration

When a list has more than about 50 rows, write it in full to a file outside the repository, name the file, and show the counts by directory or manifest instead. Say then that the file holds what the approval covers.

**Once you have shown the plan, end the turn there and wait for the user's approval.** Do not change any file of the repository before it. Ask:

- whether to leave anything out
- which doubtful findings or groups to remove
- whether to commit each batch
- whether to save the entries in the project's knip settings, when there are files in use that knip reports

The gate:

- **This gate outranks instructions to work autonomously.** General instructions such as "the user is not watching", "do not block on confirmation" or "go ahead when it is reversible" do not skip it
- **The final report (Step 4) does not replace it.** The point is to show the plan before acting
- **Do not use AskUserQuestion.** Its dialog hides the plan just above it. Ask in prose, and wait for the next message
- **Only what the plan showed can be removed.** When the user names a doubtful finding or leaves a removable one out, run knip again with the files that now stay, and repeat the search for what they use in a way knip does not follow. For an export left out, judge again what only it used, as "Other forms" in the findings file says. When the choice would remove something the plan did not show with it, show it and wait again
- **A finding shown as in use goes only after a second approval.** When the user names one, show what uses it, what stops working without it, and everything that would go with it, and wait again. Change the code or the tests that use it only when the user agrees to that too. One that also fits "report only" is never removed: say so, with the reason it is report only
- When nothing is removable or doubtful, there is no gate: report and finish. When the user then names a finding shown as in use, the rule above applies. Show with it what the plan would have held: the branch, the batches with their messages, the check commands and the missing ones, and whether to commit. Go on with Step 3 after the approval

## Step 3: Remove in batches (files, then exports, then dependencies)

The order matters: an unused file can still import an unused export or package, so the other way round the checks would fail. Each kind is one batch, and a kind without approved findings has none. Saving the settings, when the user asked for it, is the last batch.

Run the baseline first, as "The baseline" in the verification strategy says. Its sentence that the plan still holds while the manifests and the lockfile are the same is not true here, because the plan depends on every source file.

For each batch:

1. **Run knip again**, with the files that stay as entries. The batch is the approved findings it still reports. Never add a finding the plan did not have. When a file changed that the run did not change, such as a fix the user made after the baseline, or when a file that was to go now stays, also repeat the search of the findings file for the approved findings, and leave out what has come into use. For the approved exports, also decide again between the word and the declaration, and what goes along. Never remove more than the plan showed
2. **Remove them** as the findings file says. Take the batch's files and save the comparison copies, as step 4 of "Applying a batch" says
3. **Run the full suite, and knip once more.** A failure the baseline did not have is a failed batch, and so is an `unlisted` or `unresolved` finding that was not there before the batch
4. **Commit it or take a checkpoint.** Only then start the next batch

### When a batch fails

- **The error names the finding at fault**: go on as "When a batch fails its checks" says, and ask whether to fix it or to leave the finding out
- **It does not**: undo the batch, and apply it again in parts, one directory or manifest after another, with only the check that failed. A file goes in the same part as the approved files that import it, and an export in the same part as its approved re-exports: apart from them, a harmless finding would fail. When a part fails, halve it and go on in the same way, until one finding, or one group that belongs together, is left. The parts are a trial, so commit none of them. Undo it, show the finding at fault and ask

When the user chooses to leave the finding out, undo the batch, unless that is done, and **start it again from item 1 above**. A file left out is one that stays, so it is an entry in that run already, and the files, exports and packages it uses drop out of this batch and the later ones. After a fix, go through item 3 again, the full suite and knip; when a trial had undone the batch, start it again from item 1 as well. For an export left out, judge again what only it used, as "Other forms" in the findings file says. A package left out simply stays.

**When a finding of an earlier batch turns out to be needed** after that batch passed: go back to the checkpoint before that batch, and go through it and the later ones again without the finding, each from item 1 above. Bringing back a file alone would leave it without the files, exports and packages it uses. Tell the user first, and ask before you go back. Undo the batch in progress, when there is one, as "Checkpoints and undoing a batch" says. Then:

- With commits on, `git revert --no-edit <commit>` for each batch, from the newest down to the one that held the finding. When one stops on a conflict, a later commit of the user's touched the same lines: run `git revert --abort`, show the files, and ask
- With commits off, delete the `complete` file of every later checkpoint, so that none of them is taken for the last one, and then undo to the checkpoint that is left, as "Checkpoints and undoing a batch" says. Without one, that is `HEAD`

Then install from the frozen lockfile, as the same section says.

### Commits

As "Commits" in the verification strategy says, with one difference: the reason why uncommitted batches cannot be split later is that one file can hold changes of several batches. A deleted file is staged by its name like any other.

## Step 4: Report

- What was removed, by kind, and what was kept, with the reason
- The doubtful findings and those only reported that are left
- The result of a last run of knip. Findings the plan did not have are work for another run: name them, and do not remove them
- That what only tests use was not looked for, because knip counts a test as a use
- The check results against the baseline, and which checks the project does not have
- Whether the batches are committed. With commits on, say that they have to be reverted from the newest down; with commits off, that everything is uncommitted, and name the checkpoint directory
- Whether the settings were saved
