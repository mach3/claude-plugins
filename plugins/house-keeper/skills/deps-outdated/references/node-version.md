# The declared Node.js version

How `/house-keeper:deps-outdated` checks the Node.js version a project declares against its end of life (EOL), and moves it to a supported version. That change is one batch, the **Node.js batch**, and it is the last one of the run. Always call it that: in `verify-strategy.md`, "runtime" means the runtime dependencies, which get lighter checks.

`verify-strategy.md` holds for this batch too, except where this file says otherwise.

## Reading the declarations

List every declaration at the root and in each workspace directory:

- **The batch can rewrite**: `.nvmrc`, `.node-version`, the `nodejs` or `node` entry of `.tool-versions`, `engines.node` in `package.json`, and `node-version` in `.github/workflows/*.yml` and `*.yaml`
- **Report only**: `FROM node` in Dockerfiles, `node` images in Compose files and in `container` and `services` of the workflows, `volta.node`, `devEngines.runtime`, `engines.runtime`, `useNodeVersion` in `pnpm-workspace.yaml` or `use-node-version` in `.npmrc` (pnpm 10 and older), `mise.toml`, and `node-version` in composite actions under `.github/actions/`. Never rewrite these: the project's local checks would not show whether the change works. The same goes for a declaration of the first kind in a file git does not track, because git could not restore it

Read each one by the form of its value, not by its file:

| Form | Examples | Read as | EOL date to show |
|---|---|---|---|
| One line | `18`, `v18`, `18.x`, `18.20`, `18.20.4`, `^18`, `~18.20`, `lts/hydrogen` (by codename) | that line | that line's |
| Follows releases | `lts/*`, `lts/-1`, `node`, `latest`, `current`, `stable`, a Docker image without a tag | the line it means today, so an old `lts/-n` can be past EOL | that line's |
| List | a workflow matrix | each entry by its own form | each entry's |
| Range in `engines.node` | `>=18`, `^18 \|\| ^20`, `>=18 <23` | past EOL when its lower bound, an alternative it names, or every line it allows is past EOL | its lower bound's |
| Range in a workflow's `node-version` | `>=18`, `>=18 <23` | past EOL only when every line it allows is past EOL; with `check-latest: true`, read it as a range elsewhere | the newest released line's it allows |
| Range elsewhere | `>=18 <23` in `devEngines.runtime` | the newest released line it allows | that line's |
| Anything else | an input that another file sets, a line the schedule does not list | "not judged", with the reason | none |

- Drop the variant of a Docker tag first: `18-alpine` is `18`
- Of several versions on one line of `.tool-versions`, read the first
- Resolve `${{ matrix.* }}`, `${{ env.* }}` and the default of an input when the same workflow file defines them
- Read an unquoted YAML number as YAML does: `22.10` is 22.1
- `node-version-file` points at another declaration and is not one itself
- An `engines.node` with no lower bound that also allows supported lines, such as `*`, is not past EOL. Say in the report that it sets no limit
- When the newest released line that a workflow range without `check-latest: true` allows is past EOL but an older one is still supported, such as 25 and 24 in `>=22 <26`, report the range with a warning, but offer no update for it: `setup-node` first takes a version the runner already has, so the job can run on either
- Lines past EOL in the middle of an open range, such as 23 and 25 in `>=22`, do not make it past EOL

## Judging them

Read the Node.js project's own schedule, `https://raw.githubusercontent.com/nodejs/Release/main/schedule.json`. Its keys are lines (`v22`), with `start`, `lts` and `end` dates and, for LTS lines, a `codename`. Do not judge from memory, nor by odd and even numbers: from Node.js 27 on, every line becomes LTS.

- **Past EOL**: today is later than `end`
- **Close to EOL**: `end` is within six months. Report it with a warning, but offer no update for it
- **Supported LTS line**: `lts` is today or earlier, and the line is not past EOL

When the schedule cannot be read, still list and compare the declarations, say that EOL was not checked, and offer no Node.js batch.

Then report where the declarations disagree. A disagreement alone never makes a batch.

- Two single lines that differ at the precision both state: 22 and 22.3.0 agree, 22.1.0 and 22.3.0 do not
- A matrix without the line that another file pins
- A range that allows no version of a pinned line, of a matrix entry, or of the line a release-following value means today
- Two ranges with nothing in common

Never say that all versions are supported while one is not judged, while a report-only one is past EOL, or while a workflow range has the warning above.

## Proposing the batch

Offer the Node.js batch only when a declaration it can rewrite is past EOL. It is one row of the batch table, the last one, with one proposed message such as `chore: move to Node.js 24`. Show every change it makes as the old value and the exact new value, and later write exactly what was approved. Do not change supported declarations, except as "The target line" says.

### The target line

A target line is needed only when the batch replaces a single line, an `lts/-n` or a workflow range that is past EOL, outside `engines.node`, or when a matrix has no supported line left. When only `engines.node`, in any form, or some entries of a matrix are past EOL, do not ask for one.

List the supported LTS lines that are newer than every line the target replaces, newest first, each with its EOL date, a mark when it is close to EOL, and whether it is installed: with `.nvmrc` `25` and a matrix `[24, 25]`, 24 is not one of them. **Recommend the newest one that agrees with every declaration that is not past EOL**, report-only ones included. A matrix counts through its supported entries, and agrees with a target that is one of them. When no line agrees with all of them, recommend the newest. Name the disagreements that would remain after the batch.

When an `engines.node` that is not past EOL does not allow the target, recommended or chosen by the user, such as `>=22 <26` with 26, package managers can refuse to run on the target. Propose a new range for it that also allows the target, as one more change of the batch, and say why. Keep its lower bound and its alternatives as they are: the bound is then not a new one, and adds no check line. This is the one supported declaration the batch can change.

Node.js no longer ships Corepack from 25 on. When the target is 25 or later, look for calls of `corepack` in the workflows and scripts, and name those that will run on the target: they fail there unless Corepack is installed first, and the local checks do not show it. For a call in a Dockerfile, say that it fails on an image of 25 or later. Do not rewrite any of them.

### The new values

- **One line**, outside `engines.node`: the target in the same form (`18.x` to `24.x`, `^18` to `^24`, a codename to a codename; an `lts/-n` past EOL to the target's codename). An exact or minor version becomes that of the newest installed release of the line, because the checks run on it. When `https://nodejs.org/dist/index.json` lists a newer release of the line, name it, and say when a release in between is marked `security`, so that the user can install it first. Save that file to a temporary file outside the repository and read only the releases of the line: it is hundreds of kilobytes long. In YAML, quote a value with a minor version
- **A workflow range** past EOL (`>=18 <19`): the target as a single line
- **A matrix with an entry past EOL**: without those entries. Add the target, in the form of the other entries, when there is one and the matrix lacks it. Look for every other use of a removed value in the workflow (`if:`, `include`, `exclude`, job names) and show each as a change of its own: the oldest line left in the matrix in its place, or an `include` or `exclude` entry removed when it is then a duplicate. When a `container` or `services` image takes its version from the matrix, name that image in the plan as changed too. Say that the names of required checks on GitHub may change
- **`engines.node`**, in every form: the lower bound raised to the oldest supported LTS line, whatever the target is, and the alternatives past EOL dropped. A higher bound would cut off users on lines that are still supported. Never lower the bound: take the oldest supported LTS line above it (`>=23.6` to `>=24`, not `>=22`). A single line becomes that line in the same form (`18.x` to `22.x`), an exact or minor version by the installed release, as above. When the result allows nothing, crosses an upper bound, or excludes the target or a supported line declared elsewhere, propose a complete new range and say why. A declared line below the old lower bound is no reason to lower it: name it as a disagreement that remains. When `package.json` has no `"private": true`, say that this is a breaking change for the package's users

When the run offers this batch, and the `engines.node` of a major's target version does not allow a line the project declares, say so in that major's row, and recommend leaving that major for a later run, after the Node.js batch.

### The lines the checks run on

The full suite runs on each **check line**: the target, and the new lower bound of `engines.node` when that is another line. When the batch has neither, because it only removes entries or alternatives, the check line is the newest installed line that the changed declarations still allow.

The checks use only versions that are already installed. Find each one, and confirm it before you show the plan, as "Running on another version" below says. When a check line is missing, name what is missing in the plan and ask: install it, choose another value, or skip the Node.js batch. An exact or minor version has no exact new value until then: say that it will be the release the user installs.

### What the reply means

- A plain "go ahead" accepts the recommended target and all the values shown
- When the user names another target or value, show the changed rows again and wait for the approval
- When the user has installed a missing version, confirm it as below. When that settles a value the plan could not show exactly, show the changed rows again and wait for the approval
- When a check line is missing and the reply does not say what to do about it, skip the Node.js batch, apply the rest, and report it

## Running on another version

Find the directory of the version without a command that installs. Start with the Node.js in use (`node -p process.execPath`) and any other `node` on `PATH` that is not a shim, which covers Homebrew and system installs. Then ask the version managers: `mise where node@24`, `nvm which 24`, or the version directories of fnm, asdf or volta. Put its `bin` directory first in `PATH` for each command. Never use `mise exec`, `volta run` or a shim for this: they can download a version that is missing. For every confirmation, rebuild and check of this batch, also when the Node.js in use is the check line, set:

- `COREPACK_ENABLE_NETWORK=0`, so that Corepack does not download a package manager
- `pnpm_config_verify_deps_before_run=false`, so that pnpm does not install by itself

Then confirm two things with that `PATH`:

- The package manager runs that Node.js: `pnpm exec node --version`, `npm exec --no -c 'node --version'` (without `-c`, npm can look for a package named `node`) or `yarn node --version`. When another one answers, or npm stops with `EBADDEVENGINES`, a setting of the project such as `devEngines.runtime` stands in the way: do not offer the batch, and name the setting for the user to change by hand
- pnpm or yarn has the version found in the preconditions. When it is missing or has another version, the check line counts as not installed. npm may differ, because it comes with Node.js

For the checks of this batch, also set `TURBO_FORCE=true` and `NX_SKIP_NX_CACHE=true`. A task runner can otherwise replay the results of another Node.js version: Turborepo uses the same cache key on 22 and 24.

None of these settings, nor the changed `PATH`, applies to the other batches.

## Applying the batch

Before the first batch of the run, record the path of the Node.js in use: `node -p process.execPath`. Every install that resolves versions runs on that one, also in this batch. Each Node.js brings its own npm, and an older npm ignores `min-release-age` without a warning.

The full suite after the last patch or minor batch comes before this batch. Then, in place of the steps of "Applying a batch":

1. Read the declarations again. When one differs from the plan, confirm the row again
2. Write the approved values. In an npm project whose `engines.node` changed, run `npm install --package-lock-only --engine-strict=false` on the recorded Node.js: `package-lock.json` holds a copy, and `npm ci` does not notice a difference. The lockfiles of pnpm and yarn v1 hold none
3. Take the list of the batch's files, and save the comparison copies. Tell the user how to recover if the run is cut off, since `node_modules` then stays built for another version: restore the files of the batch first, then run the rebuild command of step 4 on the recorded path. With pnpm, an install from the lockfile does not repair it
4. On each check line, with the target last, confirm the version as above, rebuild the native modules (`pnpm rebuild`, with `-r` in a monorepo, because it otherwise skips the workspaces and says nothing; `npm rebuild`; or `yarn install --frozen-lockfile --force` on yarn v1), and run the full suite. When the confirmation fails now, because of the `engines.node` just written, undo the batch, skip it, and name the setting. When the lockfile changes in this step, the batch fails
5. Commit it, or take a checkpoint. Commit with the `PATH` and the settings of the last check line, so that commit hooks run on the version `node_modules` is built for

"Updating a major", with its changelog study and its second question, does not apply: the approval of the plan already covers the change of environment.

**When it passes**: only when the full suite passes on every check line. The baseline may have run on one of these lines already, so a failure it had too does not pass by itself.

- After a failure the baseline did not have, the user chooses to fix it or to skip the batch
- After one the baseline had too, show it with the Node.js version of both runs. The user chooses to fix it, to skip the batch, or to accept it as older than the batch. Only an accepted failure lets the batch pass
- After a fix, take the list of files and the comparison copies again, and repeat step 4 on **every** check line: a fix for one version can break another. When the fix changes a dependency, confirm the row again first, and install it on the recorded Node.js with `engine-strict` off; when that is not possible, as on yarn v1, ask the user

**After a batch that passed**, and after its commit or checkpoint, look at the recorded Node.js. When it agrees with every declaration the batch can rewrite outside the workflows, as they are now, rebuild on it, with the same command as in step 4: the user keeps working on that one. When it does not agree, leave `node_modules` built for the last check line: yarn v1, and npm with `engine-strict`, refuse to install on a version the new `engines.node` does not allow. When the rebuild on the recorded one fails, keep the batch, say so, and give the command to the user. When it changes a tracked file, restore that file from the commit or the checkpoint, and say so. **After an undo**, rebuild on the recorded one, with the same command as in step 4.

## Reporting

- Each declaration with its place, its EOL date and its state, the warnings, and the disagreements that are left
- Whether the Node.js batch was applied, or why not, and on which versions the checks ran
- The report-only places past EOL, as places to change by hand
- After a batch that passed, the Node.js version `node_modules` is built for, and the command that rebuilds it for another
