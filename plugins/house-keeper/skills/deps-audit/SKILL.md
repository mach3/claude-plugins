---
name: deps-audit
description: Resolve the vulnerable dependencies that pnpm audit, npm audit or yarn audit reports, by risk. Checks which old overrides are no longer needed, classifies each vulnerability by severity and by whether the project's code reaches it, shows the plan and waits for approval before it changes anything, then fixes in verified batches; commits each batch only when asked. Use when the user says "/house-keeper:deps-audit", "fix the audit", "fix the vulnerabilities", "clear the audit warnings" or "handle the security alerts", also for GitHub's Dependabot alerts; do not use for routine updates (use /house-keeper:deps-outdated) or to review the project's own code for vulnerabilities.
---

# Vulnerable dependencies

Work through the vulnerabilities an audit reports, in the order their impact and the way to fix them give.

Always read `${CLAUDE_PLUGIN_ROOT}/skills/deps-outdated/references/verify-strategy.md` ("the verification strategy" below) before you start. It holds the preconditions, the batch sizes, the update commands, the checks, the checkpoints and the commit rules, and is shared with `/house-keeper:deps-outdated`.

## Step 0: Preconditions

1. **Shared preconditions.** Go through "Preconditions" in the verification strategy, and stop when one of them says so
2. **Check commands.** Find this project's actual commands as "Finding the check commands" in the verification strategy says. Ask the user when it is unclear
3. **Branch.** On the default branch, propose a new one (for example `fix/audit-vulnerabilities`)
4. **Release age policy.** Check whether the project installs only versions that have been public for some time, as `${CLAUDE_PLUGIN_ROOT}/skills/deps-outdated/references/release-age-policy.md` says. Read that file: it covers where the policy lives, and a default of pnpm that is easy to miss

## Step 1: List the vulnerabilities

- pnpm: `pnpm audit` (`--json` to process it). It reads the lockfile, so in a monorepo **one run at the root covers everything**; unlike `outdated`, it needs no `-r`
- npm: `npm audit` (`--json` works too)
- yarn v1: `yarn audit`
- yarn berry: `yarn npm audit --all --recursive`. Without `--recursive` it leaves out transitive dependencies

## Step 2: Take inventory of existing overrides and exclusions

A version pinned for an old vulnerability may no longer be needed, because upstream has released a fix.

1. **List the existing pins and audit exclusions**

   | | Overrides | Audit exclusions |
   |---|---|---|
   | pnpm 11 and later | `overrides` in `pnpm-workspace.yaml` only | `auditConfig.ignoreGhsas` or `audit.ignore` in `pnpm-workspace.yaml` |
   | pnpm 10 | `pnpm.overrides` and `resolutions` in `package.json`, and `overrides` in `pnpm-workspace.yaml`; when `package.json` has any, the ones in `pnpm-workspace.yaml` have no effect | `auditConfig` in either file |
   | pnpm 9 and earlier | `pnpm.overrides` in `package.json` | `pnpm.auditConfig` in `package.json` |
   | npm | `overrides` in `package.json` | none |
   | yarn | `resolutions` in `package.json` | berry: `npmAuditIgnoreAdvisories` and `npmAuditExcludePackages` in `.yarnrc.yml` |

   pnpm 11 and later ignore the `pnpm` field and `resolutions` of `package.json`, and ignore `ignoreCves`: only GHSA IDs work. Entries left in either place have no effect, like the `pnpm-workspace.yaml` overrides on pnpm 10 when `package.json` has some too. List entries without effect apart from the rest, do not try them in item 3, and ask the user what to do with each: a pin that was meant to hold is not holding. On pnpm 10, settle this before you try or remove the last override in `package.json`, because the ones in `pnpm-workspace.yaml` come into force once it has none
2. **Find where each came from.** Use git log, git blame, comments and the linked advisory to learn why the entry was added. **One added for any reason other than a vulnerability (a bug, compatibility) is never a candidate for removal.** When you cannot tell, ask the user
3. **Judge whether it is still needed** (pnpm and npm). For **one candidate at a time**: remove the override, resolve the lockfile only (`pnpm install --lockfile-only` or `npm install --package-lock-only`), read the resolved version **from the lockfile**, and run the audit again. Do not read it from `pnpm why` or `npm ls`: they can show the installed tree, which has not changed. When no vulnerable version comes back, the override is obsolete; when one does, it is still needed. On yarn, do not try removals: list the `resolutions` with their origin as "not judged"
4. **Undo each trial as soon as you have judged it**: `git restore -- <file>`, naming every tracked file the trial changed, manifest and `pnpm-workspace.yaml` included, and remove a file the trial created. The trial did not touch `node_modules`, so no install is needed. The tree must be clean again at the gate
5. **Settle the candidates.** List the obsolete ones in the table of Step 3 as "override that can go". **Remove them only after the approval in Step 3**, like everything in Step 4: one at a time, each as a batch with an install and the checks for the size of the version change it causes (patch, minor or major)

**Do this investigation (1 to 4) before Step 3.** Fossilized overrides distort both the audit result and how versions resolve.

## Step 3: Classify, prioritize, and wait for approval (required)

### 3-1. Classify

Classify each vulnerability by:

- **Severity**: critical, high, moderate or low
- **Kind of dependency**: direct or transitive. For a transitive one, name the direct dependency it comes from
- **dependencies or devDependencies**: one confined to devDependencies carries little risk in production
- **Reachability from the project's code**: does it actually call the vulnerable feature? Search for uses of the API or option. This, not the severity label, decides the real priority
- **Fix**: is a fixed version released? Give the version and its publish date
- **Expected route**: which of routes 1 to 4 in Step 4 applies. **Mark every one that needs an override (route 3), with your judgment, and its evidence, of whether it meets that route's exception (serious and reachable).** When it does not, propose accepting it (as in route 4) instead of an override

### 3-2. Show the table, end the turn, and wait

Put all this in **one table**, and write below it:

- the route for each item and the order of work
- the batches with their proposed messages and the offer to commit, as "Commits" in the verification strategy says, and the check commands
- the overrides that Step 2 found can go, as part of the work
- wherever the decision could go either way (override or accept, a clash with the release age policy), both your recommendation and the alternative

**Once you have shown it, end the turn there and wait for the user's approval.** Do not go on to Step 4 (updating, installing, adding or removing overrides or exclusions) before it.

About this gate:

- **It outranks instructions to work autonomously.** General instructions such as "the user is not watching", "do not block on confirmation" or "go ahead when it is reversible" do not skip it. Here the user decides whether to take on a risk in their own project, and that is not yours to decide for them
- **The final report (Step 5) does not replace it.** The point is to show the plan before acting. The report's table of results is a different table, and showing it does not count as having shown this one
- **Do not use AskUserQuestion.** Its dialog hides the table just above it. Write the table in the message, ask in prose whether to go ahead, and wait for the next message
- With no vulnerability, no override that can go and no entry without effect, there is no gate. Report that all is well and finish

## Step 4: Fix (try the routes in this order)

**Start only after the approval in Step 3**, with the baseline. Then go through the batches one at a time, as "Applying a batch" in the verification strategy says. When you have to leave the approved plan (a route does not fix it, a check fails, another vulnerability appears), do not switch routes on your own: stop there and ask the user again.

1. **An update within the semver range fixes it.** For a direct dependency, use the in-range command under "Applying a batch". For a transitive package: `pnpm update <pkg> -r`, `npm update <pkg>`, or `yarn up -R <pkg>` on berry; only the lockfile should change. yarn v1 has no such command: go on to the next route
2. **A direct dependency has to go up.** Follow the sizes in the verification strategy: bundle patches, and raise **majors one at a time**. A major is the same work as in `/house-keeper:deps-outdated`: follow "Updating a major" there, including the changelog study by a subagent
3. **It is transitive, and updating the parent does not fix it.** **As a rule, do not use overrides.** An override forces a combination the parent package does not vouch for, and often only trades a security risk for a compatibility risk. Propose one only when **both** of these hold:
   - **Serious**: the severity is critical or high (moderate and below do not qualify)
   - **Reachable**: the search in Step 3 showed that the project's code can actually get to the vulnerable feature or API. "I could not confirm that it is unused" does not prove it; show the concrete path

   When either is missing, treat it as accepted, as in route 4: write the grounds (severity and reachability) in the table of Step 3, and propose waiting for the parent package, with an audit exclusion if one is needed.

   To add an approved override, write it by hand:
   - **The entry** is `<pkg>@<vulnerable range>` with the value `^<first fixed version>`. In yarn's `resolutions`, the bare package name as the key changes every copy in the tree. When the lockfile holds more than one major of the package, narrow it to the vulnerable one: `**/<parent>/<pkg>` on v1, or `<pkg>@npm:<range the parent asks for>` on berry
   - **The place** is the one the table in Step 2 gives for this package manager and version. On pnpm 10, use `pnpm.overrides` in `package.json` when it already has overrides or `resolutions`, otherwise `pnpm-workspace.yaml`
   - Check the publish date of the fixed version against the release age policy first
   - Install, then confirm that the lockfile resolves to the fixed version, and that copies outside the vulnerable range kept theirs. In pnpm, also confirm that the entry is under `overrides:` in `pnpm-lock.yaml`: an override in a place this version does not read changes nothing and gives no error
   - Always check with typecheck and tests
4. **No fix is released.** Ask the user. The choices: (a) accept it and wait, with an audit exclusion for that advisory where there is one; (b) look for a replacement package; (c) check where the feature is used, and only record the risk assessment

**Adding an approved audit exclusion.** Make the approved exclusions a batch of their own, checked by running the audit again: the excluded advisories must be gone from it, and no others. On pnpm 11 and later, use `pnpm audit --ignore <GHSA ID>`: it writes the setting its version reads. On pnpm 10 and earlier, add the GHSA ID by hand to `auditConfig.ignoreGhsas`, in the `pnpm` field of `package.json`, or in `pnpm-workspace.yaml` when an `auditConfig` there is already in effect: `--ignore` on those versions writes to `ignoreCves`, where a GHSA ID matches nothing. In yarn berry, add the advisory ID to `npmAuditIgnoreAdvisories`. npm and yarn v1 have no such setting: record the acceptance in the report only.

**When the fix exists only inside the release age window**, do not settle it either way yourself; ask the user, as "When it clashes with a security fix" in the release age file says.

**Do not use `pnpm audit --fix` in any form, or `npm audit fix`.** They act on every advisory they can fix, not only on the ones the user approved, and pnpm's also adds the fixed versions to `minimumReleaseAgeExclude`, past the release age policy. **`npm audit fix --force` is worst of all**: it raises majors unasked, and what it breaks cannot be traced. When a major is needed, handle it openly as route 2.

## Step 5: Check and report

- Run the audit again at the end and confirm how many remain
- Put the results in one table: vulnerabilities fixed / overrides removed in the inventory / held off with an override (and when it can go) / remaining (the reason, and the decision to accept). For any override you added, say that it is **a temporary measure, to be removed once upstream has the fix**; the next run's Step 2 will look at it
- List **every departure from the plan approved in Step 3**, with the reason
- Say whether the batches are committed. With commits off, say that everything is uncommitted, and name the checkpoint directory
