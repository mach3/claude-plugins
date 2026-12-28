---
name: deps-outdated
description: Update the outdated dependencies of a pnpm, npm or yarn v1 project in batches sized by risk (patches bundled, runtime minors and majors one at a time), checking each batch. Lists what is outdated, classifies it, shows the plan and waits for approval before it changes anything; commits each batch only when asked. Also checks the Node.js version the project declares against its end of life, and offers to move it to a supported LTS version. Use when the user says "/house-keeper:deps-outdated", "update the dependencies", "resolve the outdated packages" or "bring the dependencies up to date", also to clear a backlog of Renovate or Dependabot pull requests with one local update; do not use to fix vulnerabilities found by an audit (use /house-keeper:deps-audit).
---

# Outdated dependencies

Always read `${CLAUDE_SKILL_DIR}/references/verify-strategy.md` ("the verification strategy" below) before you start. It holds the preconditions, the batch sizes, the update commands, the checks, the checkpoints and the commit rules.

## Step 0: Preconditions

1. **Shared preconditions.** Go through "Preconditions" in the verification strategy, and stop when one of them says so
2. **Yarn version.** Also stop on yarn 2 or later (berry). Say that this skill does not cover it: berry has no `outdated` command
3. **Monorepo.** Look for `pnpm-workspace.yaml` with `packages`, or `workspaces` in `package.json`
4. **Check commands.** Find this project's actual commands as "Finding the check commands" in the verification strategy says. Ask the user when it is unclear
5. **Branch.** On the default branch, propose a new one (for example `chore/update-deps`)
6. **Release age policy.** Check whether the project installs only versions that have been public for some time, as `${CLAUDE_SKILL_DIR}/references/release-age-policy.md` says. Read that file: it covers where the policy lives, and a default of pnpm that is easy to miss

## Step 1: List what is outdated

- pnpm monorepo: `pnpm outdated -r`. **`-r` is required**: without it pnpm looks only at the root `package.json`, and no dependency of a workspace shows up
- pnpm, single package: `pnpm outdated`
- npm workspaces: `npm outdated --workspaces --include-workspace-root`; single package: `npm outdated`
- yarn v1: `yarn outdated`

These commands exit with a non-zero status when something is outdated. That is not a failure.

With pnpm, run the same command **once more with `--compatible`**, to get the newest version each package can reach within its current semver range. In npm and yarn v1, the Wanted column gives this. It feeds the table in Step 2, as the alternative when a major is not raised; it is not an update command.

Then read `${CLAUDE_SKILL_DIR}/references/node-version.md` ("the Node.js file" below), and list and judge the Node.js versions the project declares as it says.

## Step 2: Classify, present the plan, and wait for approval (required)

Classify each update as patch, minor (tooling), minor (runtime) or major, as "Checks per class" in the verification strategy defines them, and **show them to the user as a table** with the class and how it will be handled. Never offer a version lower than Current. The list can hold such a row: with a prerelease installed, Latest can be an older stable version. Offer the newest in range when that is higher than Current; otherwise name the package below the table as left alone, with the reason.

For a package with a major, show three columns, Current / **newest in range** (from Step 1) / Latest, and ask for one of three choices: raise it, stay in range, or skip it. A package that stays in range joins the minor or patch class it then belongs to, and is updated and checked at that size. When the range is pinned (`1.2.3`) or `~` leaves nothing newer in range, say so in the table and leave "stay in range" out of the choices.

To help with the choice, add only light signals at this stage: whether it jumps one major or several, runtime or tooling, and whether a peer dependency conflicts. Show packages that must move together as one group with one choice. Study the changelog in depth only for the ones the user raises, in Step 3.

When a release age policy applies and the latest version is inside its window, replace the target with the newest version outside the window, and say so in the table. When this happens to one package of a group that must move together, take the whole group to the newest versions that match each other outside the window.

Show the declared Node.js versions in a second table, with the place, the EOL date and the state of each, and name the disagreements below it. When one that the Node.js batch can rewrite is past EOL, propose that batch as the Node.js file says, with its changes and its target line.

Below the tables, write the batches with their proposed messages and the offer to commit, as "Commits" in the verification strategy says, and the check commands. The Node.js batch is the last row.

**Once you have shown the plan, end the turn there and wait for the user's approval.** Do not go on to Step 3 (any update or install) before it. Ask three things: for each major, raise it, stay in range or skip it; whether to leave any package out; and whether to commit each batch. With a Node.js batch, also ask whether to use another target or value, and what to do about a version that is not installed.

- **This gate outranks instructions to work autonomously.** General instructions such as "the user is not watching", "do not block on confirmation" or "go ahead when it is reversible" do not skip it
- **The final report (Step 4) does not replace it.** The point is to show the plan before acting
- **Do not use AskUserQuestion.** Its dialog hides the table just above it, and the user would have to choose without seeing it. Write the table in the message, ask in prose whether to go ahead, and wait for the next message
- When nothing is outdated and there is no Node.js batch to offer, there is no gate. Report that, with the declared Node.js versions, the warnings and the disagreements, and finish

## Step 3: Update (patches, then minors, then majors, then Node.js)

Run the baseline first. Then go through the batches one at a time, as "Applying a batch" in the verification strategy says. Raise each major by the steps in "Updating a major" there, starting with the changelog study by a subagent. Apply the Node.js batch last, as the Node.js file says.

## Step 4: Report

Report together: what was updated, what was skipped and why, what waits for its release age, the check results against the baseline, whether the batches are committed, and what "Reporting" in the Node.js file lists. With commits off, say that everything is uncommitted, and name the checkpoint directory.

## With Renovate or Dependabot

- When you update to the version a bot's pull request targets, the bot **closes that pull request by itself**. This is normal
- Do not touch a bot's pull request branch. The bot takes a branch a person changed as "edited" and stops updating it, and then someone has to close it by hand
