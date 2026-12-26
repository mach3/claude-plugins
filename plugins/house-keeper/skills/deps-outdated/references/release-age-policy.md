# Release age policies (against supply chain attacks)

A version published moments ago may be a malicious release from a hijacked account. So some projects install only versions that have been public for some days or minutes. Before updating dependencies, always check whether such a policy exists, and choose versions by it.

## Where the policy lives

Check these in order:

- **pnpm**: `minimumReleaseAge` in `pnpm-workspace.yaml` (minutes, pnpm 10.16 and later), and its exclusion list `minimumReleaseAgeExclude`. When the project does not set it, pnpm 11 and later apply 1440 minutes, and pnpm 10 applies nothing. `pnpm config get minimumReleaseAge` prints `undefined` for the default, so tell it from the pnpm version
- **npm**: `min-release-age` (days) in `.npmrc`, and its exclusion list `min-release-age-exclude`, in the npm versions that have them
- **Yarn 4**: `npmMinimalAgeGate` in `.yarnrc.yml`, and its exclusion list `npmPreapprovedPackages`. The default differs between versions, so read the value with `yarn config get npmMinimalAgeGate`
- **Renovate**: `minimumReleaseAge` (formerly `stabilityDays`) in `renovate.json`, `.renovaterc*` or the `renovate` field of `package.json`
- **Dependabot**: `cooldown` in `.github/dependabot.yml`
- **A written rule** in the project's CLAUDE.md, README or contributing guide

When only Renovate or Dependabot has it and the package manager does not, **the project most likely means the same standard for manual updates**. Ask the user whether to apply the n-day rule to manual updates too.

## Choosing versions

- `npm view <pkg> time --json` prints when each version was published, whichever package manager the project uses. The output can run to thousands of lines, so save it to a temporary file outside the repository and read only the dates of the candidate versions. When the latest version is inside the window (too new), update to **the newest version outside the window**. pnpm's default counts as a policy here
- When the project sets pnpm's `minimumReleaseAge` itself, pnpm refuses versions inside the window. **Do not get around this by naming an exact version or adding an exclusion**
- **pnpm's default does not refuse them.** When only a version inside the window satisfies a range, pnpm 11 and later install it and add it to `minimumReleaseAgeExclude` in `pnpm-workspace.yaml`, without failing. So:
  - check the publish date before you write an exact version, a range or an override
  - after each install, compare `pnpm-workspace.yaml` with the last checkpoint, also when the install has just created the file. When it holds an exclusion the user did not approve, undo the batch and ask the user
- Record a version you passed over because of the window in the final report as "waiting for release age", with roughly how many days remain

## When it clashes with a security fix

Sometimes the fix for a vulnerability exists only in a release inside the window. That is a trade-off between keeping the policy (waiting for the fix) and leaving a known vulnerability in place. **Do not settle it either way yourself; ask the user**, and give them:

- the severity, and whether the project's code can actually reach the vulnerability (or it stays within devDependencies, for example)
- how long ago the fix was released, and how many days until it leaves the window
- how to allow a single exception: `minimumReleaseAgeExclude` (pnpm), `min-release-age-exclude` (npm) or `npmPreapprovedPackages` (Yarn 4). This changes a policy file, so always get the user's consent
