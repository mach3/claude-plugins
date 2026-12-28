---
name: actions-outdated
description: Update the GitHub Actions a repository uses, in its workflows and its own composite actions, in batches sized by risk (patches and minors together, each major apart). Lists every `uses:` reference with its version and the latest one, compares the inputs and outputs of both versions, shows the plan and waits for approval before it changes anything; pins actions to commit SHAs and commits each batch only when asked. Also reports archived and deprecated actions, and runner labels whose images are being retired. Use when the user says "/house-keeper:actions-outdated", "update the GitHub Actions", "are our actions outdated" or "pin the actions to SHAs"; do not use for npm dependencies or the `node-version` of a workflow (use /house-keeper:deps-outdated).
---

# Outdated GitHub Actions

A workflow runs only on GitHub, so nothing here can show that an update works. What can be known without a run is found out **before** the approval, and after it the skill only writes the approved lines and checks them. It never pushes.

Read these before you start:

- `${CLAUDE_SKILL_DIR}/references/action-refs.md` ("the references file" below): how to read a reference, find its latest version and compare the two
- `${CLAUDE_SKILL_DIR}/references/runner-images.md`: how to judge runner labels
- `${CLAUDE_SKILL_DIR}/references/lockfile.md`, only when `.github/workflows/actions.lock` exists: it changes how the covered files are judged, written and pinned

## Step 0: Preconditions

1. **Clean tree.** Run `git status --porcelain --untracked-files=all`. Stop outside a git repository, and when a tracked file is modified or anything is staged: ask the user to commit or stash first. Untracked files do not stop the run
2. **GitHub.** Stop when `gh auth status --active --hostname github.com` fails (for an older `gh` that does not know `--active`, when `gh api user` fails), and when the remote the work is pushed to points at another host: the skill covers github.com only. That remote is the first one set among `branch.<name>.pushRemote`, `remote.pushDefault` and `branch.<name>.remote` (`.` is no remote), otherwise `origin`, otherwise the only one; `git remote get-url --push <remote>` prints its URL, and a setting that holds a URL is used as it is. On the default branch, where item 5 proposes a new branch, leave out the two `branch.<name>` settings. With several and none of these, ask. Other remotes, such as a mirror, do not matter, and neither does having none. `ssh.github.com` counts as github.com, and so does an SSH alias for it (`ssh -G <host>` prints the real `hostname`)
3. **Something to check.** When there is no workflow and no composite action the references file covers, say so, name any other tracked `action.yml` or `action.yaml` as not checked, and finish
4. **Files to leave alone.** Report the references of these files, but never edit them:
   - a file git does not track, because git could not restore it
   - a workflow whose header says that a tool generated it. Name the tool: the next run of it would undo the edit, so the update belongs in its settings
5. **Branch.** On the default branch, propose a new one (for example `chore/update-actions`) in the plan, and create it once the plan is approved

## Step 1: List and judge

- List every reference and judge it as the references file says: its version, the newest version in the same major, the latest version, and whether the action is archived or deprecated
- Compare the versions as "Comparing two versions" there says
- Judge the runner labels
- When `actionlint` is installed, run it, and keep its findings as the **baseline**. It exits 1 when it has findings; that is not a failure. It reads workflows only, so skip it when there are none, and never give it an `action.yml`
- When a target has a major update, **have one subagent study the release notes of all the majors together** (Explore or general-purpose). Give it, for each action, the version in use, the target, and the steps that use it. Ask it to return for each only the breaking changes that touch this use, any minimum version of the runner, which matters for self-hosted runners, and any version of another action it requires. Do not read release notes in the main context. A breaking change that alters what the workflow does counts as a difference in "Comparing two versions"

## Step 2: Present the plan, and wait for approval (required)

Classify each update as patch, minor or major. A target used in several versions takes the class of its largest change. Then show, in this order:

1. **The outdated references**, as a table: place, version in use, newest in the same major, latest, class, note on the runtime, and the impact in one line
2. **The references that are up to date**, with their versions
3. **The exact old and new text of each line**, changes under `with:` included, for each version offered
4. **The pins**: for each reference that can be pinned, the SHA and the comment of each version it can end up at
5. **The archived and deprecated actions, and the runner labels**
6. **What is not judged, held back or waiting**, each with its reason
7. **The batches**, with a proposed commit message each, such as `ci: update actions/checkout to v7`. Say what a plain "go ahead" does (below), whether pins and commits are on because the user already asked for them, and that batches which share a file cannot be split into commits afterwards

Say also what the checks cannot show: whether the workflows still pass on GitHub, and, when the plan offers a patch or a minor, the newest in the same major included, that its release notes were not read, so a version of another action it requires would not be noticed.

**Once you have shown the plan, end the turn there and wait for the user's approval.** Do not edit any file before it. Ask:

- for each major: raise it, take the newest in the same major, or skip it. Offer the second only when there is a newer version there that the reference does not reach by itself: for an exact tag, a SHA, a partial reference with two numbers (`v4.2`), or a partial tag a lockfile covers. It then joins the batch of patches and minors
- whether to leave anything out
- whether to pin: all, only the actions outside `actions/` and `github/`, or none
- whether to commit each batch

A plain "go ahead" applies every update to the latest version shown. It pins only when the user asked for pins earlier in the conversation, such as in the request that started the run, and commits only when they asked for commits: an earlier request counts as the answer to that question, with the choice it names, or all when it names none.

- **This gate outranks instructions to work autonomously.** General instructions such as "the user is not watching", "do not block on confirmation" or "go ahead when it is reversible" do not skip it
- **The final report (Step 4) does not replace it.** The point is to show the plan before acting
- **Do not use AskUserQuestion.** Its dialog hides the plan just above it. Ask in prose, and wait for the next message
- When the user names another version, compare it as in Step 1, show the changed lines, and wait again
- When nothing is outdated and nothing can be pinned, there is no gate: report and finish
- When there is nothing to update but something to pin, show the pins, ask which of the three choices to take, and wait in the same way. Here a plain "go ahead" pins what an earlier request named, or all of them when none named a choice, as the only batch

## Step 3: Apply the batches

When the approval arrives, read the status and `HEAD` again. When either has changed, go back to Step 0: the plan was made for other files.

The order is:

1. patches and minors, together
2. each major, one batch per target
3. the pins, which fix the versions in use after the updates

`actions/upload-artifact` and `actions/download-artifact` go in one batch, each to its own version, in the class of the larger change: a version of one may not read what a version of the other wrote. The two share one choice: raising, staying in the major, skipping or holding back applies to both. Offer staying in the major when at least one of them can; the other then keeps its line.

The same goes for any other actions used here of which one requires a version of the other that is not in use yet, as the release notes say: `actions/deploy-pages` v4 reads only what `actions/upload-pages-artifact` v3 or later, or `actions/upload-artifact` v4 or later, wrote. Only the step that writes what the other reads counts, not every use of the action. When the version in use already meets the requirement, the two are separate.

For each batch:

1. Write the approved lines, and nothing else. In files a lockfile covers, follow "In a batch" in the lockfile file
2. Compare the diff of the batch with the approved text
3. Run `actionlint` when Step 1 did. A finding the baseline does not have is a failure, except "unknown label" for a label that the runner labels file finds known: `actionlint` lags behind GitHub. Compare findings by file, rule and subject (the label, or the input with the name of its action without the version), and count them, not by line or by whole message: an added line moves the line numbers, and messages quote the version of the action. It does not check composite actions, nor the inputs of an action pinned to a SHA or newer than its own data, so a clean run says nothing about those; the comparison in Step 1 covers them
4. When something fails, show it and ask whether to fix it or to skip the batch. Show a fix that changes other lines than the approved ones before you write it
5. Commit it when commits are on. Only then start the next batch

**To undo a batch**, put the old text back on its lines, and remove the lines it added. Never restore the whole file: it also holds the earlier batches, and perhaps an edit the user made meanwhile. When a line is no longer what the batch wrote, the user changed it: ask.

### Commits

- **Only an explicit request turns commits on**, in reply to the plan or earlier in the conversation. When it came earlier, the plan says that commits are on. Approving the plan then also approves its messages
- Commit each batch as soon as it passes, by the user's or the project's commit rules, and with their commit skill when there is one: for example, stage the files of the batch by name and call `/flow:commit --pre-approved <message>`. Without any, run `git add -- <files>` and then `git commit -m "<message>"`, as separate calls
- When a file of the batch also holds a change the run did not make, ask before committing: files are committed whole
- When a batch no longer matches its approved row, confirm the row again first
- When a commit fails, is held back, or a commit hook changes files, stop and report. Do not start the next batch

## Step 4: Report

- What was updated, pinned, skipped, held back or is waiting for its release age, each with the reason, and whether the batches are committed
- The archived and deprecated actions, and the runner labels with their dates
- **That nothing ran on GitHub.** Name the workflows that a pull request does not run with its own changes: those that start only on events such as `release`, `schedule`, `workflow_dispatch` or pushes to the default branch, and those on `pull_request_target`, `workflow_run` or `issue_comment`, which run the version on the default branch, so that their success on the pull request says nothing about the update. An error there shows up only later, so suggest starting those that `workflow_dispatch` allows by hand
- Whether `actionlint` ran, and that composite actions were checked by the comparison alone
- That a push which changes workflows is refused when the token lacks the `workflow` scope; `gh auth refresh -s workflow` adds it

## With Renovate or Dependabot

When you update to the version a bot's pull request targets, the bot closes that pull request by itself. Do not touch its branch.
