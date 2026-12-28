# Repositories with an actions lockfile

What changes for `/house-keeper:actions-outdated` when `.github/workflows/actions.lock` exists. This file records the exact commit of each action a workflow uses, and GitHub runs that commit. The `gh actions-lock` extension writes it. A workflow whose `uses:` no longer matches the lockfile fails, so the two always change together.

## What is covered

The workflows listed under `workflows` in the lockfile, and the composite actions they reach by `$/`. Two things in them are not covered, and follow `action-refs.md` as usual:

- calls of reusable workflows of other repositories: the lockfile does not record them
- composite actions reached by `./`

## Before the plan

Run `gh extension list`.

- **Without `gh actions-lock`**, hold back every covered reference: report it with its versions, change nothing, and give the command that installs the extension, `gh extension install github/gh-actions-lock`. Never install it yourself
- **With it**, run `gh actions-lock --verify --json`. It changes no file. Judge by the findings in the JSON, not by the exit code: it is 1 when any finding is an error, also one about a workflow the lockfile does not list, and 0 with warnings alone
  - Look only at the findings about covered workflows. The skill does not add workflows to the lockfile
  - When the only errors among them are of category `local-action`, run it again with `--ignore-local-actions`. When they are gone, add this flag to every later run too
  - Hold back each covered workflow that still has a finding of severity `error`, and each composite action it reaches by `$/`, and show the finding. When the finding is `retryable`, GitHub did not answer: say that a later run can succeed
  - Exit code 2 means that the tool itself failed: hold back everything covered, with the message

## Judging a covered reference

- The version in use is the `commit` of its entry under `dependencies` in the lockfile (`sha1-` and the SHA), also for a partial tag: under a lockfile, `v4` does not move by itself
- So a covered partial reference is outdated whenever a newer exact version is outside the release age window, also within its own major. Its new value is always an exact tag
- The extension only notes a release that is too recent (`fresh-tag`) and does not hold it back. The skill does, as `action-refs.md` says
- **Do not offer to pin it.** GitHub says that the lockfile supersedes pinning to a SHA

**A `repo-renamed` finding** is a warning about an action whose repository has a new name. Whenever the extension writes to a workflow, it also puts the new name in such `uses:` lines, keeps the locked commit, and drops the comment at the end of the line.

- **Leave the new name to the extension.** With the new name written by hand, it finds no entry for it and locks the newest commit of the reference, also for an action the user chose not to update
- Show the renaming in the plan as a change of its own, with the old and new line. It happens in the first batch that runs the extension on the file, whichever that turns out to be. Say that it comes with any update of that workflow: a user who does not want it has to leave out all of them
- An update of the renamed action itself is written with the name the line has at that moment: the old one when no batch has run the extension on the file yet, and the new one afterwards. The approved text and an undo follow the line in the same way
- When the old name is only in a composite action of another repository, there is no line to change: report it, with the action that uses it
- The extension never edits composite actions. There, write the new name only together with an approved update of that action; otherwise report it

## In a batch

1. Copy the lockfile to a place outside the repository
2. Write the approved lines. Then copy the workflows of step 3 there too, in the state they are in now
3. Run `gh actions-lock --no-narrow <paths>`. The paths are the covered workflows the batch edited, and those that reach a composite action the batch edited by `$/`. Skip this step when there is none: without a path, the extension would run on every workflow. Without `--no-narrow`, it can rewrite partial tags the user did not approve
4. Compare the workflows with their copies. Only renamed `uses:` lines the plan shows may differ: put back the comment they lost
5. Compare the lockfile with its copy. Only the entries of the updated and the renamed actions, and of the actions those use, may differ, and a renamed action that was not updated keeps its commit. The first run can also reorder the file or add a header

When the command fails, or anything else differs, undo the batch and report it. **To undo it**, also put back the lines the extension rewrote, by comparing with the copies, and restore the lockfile from its copy.

The lockfile is one of the files of the batch, for undoing and for committing.

**Never** pass `--relock`, `--accept-moved` or `--migrate-local-actions`: each accepts or rewrites more than the approved lines. Never edit the lockfile by hand, and never delete it.

## Repositories without one

The skill never creates a lockfile. When the user asks for one, point to `https://docs.github.com/en/actions/how-tos/secure-your-work/lock-workflow-dependencies`.
