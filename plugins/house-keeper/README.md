# house-keeper

Skills for the periodic upkeep of a project: work that comes around on its own, not tied to a code change.

## Install

```sh
claude plugin marketplace add mach3/claude-plugins
claude plugin install house-keeper@mach3
```

Requires `git` and the project's own package manager. `npm` is also used to look up when a version was published, and `gh` to read Dependabot alerts when you ask about them. deps-outdated reads the end-of-life dates and the releases of Node.js from the Node.js project over the network. It depends on no other plugin.

## Skills

| | pnpm | npm | yarn v1 | yarn 2 or later |
|---|---|---|---|---|
| `/house-keeper:deps-audit` | yes | yes | yes, without judging old `resolutions` | yes, without judging old `resolutions` or audit exclusions |
| `/house-keeper:deps-outdated` | yes | yes | yes | no |

Both skills work the same way:

- They start only from a clean git tree. With uncommitted changes to tracked files, they stop and ask you to commit or stash first, so that undoing a batch never touches your work
- They show the whole plan and wait for your approval before they change any tracked file. Two things happen before that: when `node_modules` is missing or stale, they install from the lockfile, and deps-audit tries removing old overrides and audit exclusions, one at a time and then together, undoing each trial at once
- They check each batch with the project's own checks, against a baseline taken before the first batch. How much runs depends on the size of the update: a patch or minor gets typecheck and tests (with lint for tooling), a major the full suite with lint and build, and the full suite also runs once after the last patch or minor batch. deps-audit runs the audit again too, and only the audit when a batch changes nothing but audit exclusions. When a batch fails, they ask whether to fix it or skip the package, and skipping undoes only that batch
- They respect a release age policy (install only versions that have been public for some time), pnpm's default one included

### `/house-keeper:deps-outdated`

Updates outdated dependencies in batches sized by risk: patches together, minor updates of tooling together, minor updates of runtime packages one at a time, and majors one at a time with the full suite. Packages that must move together, such as `react` and `react-dom`, count as one. For each major you choose to raise it, stay within the current range, or skip it. A subagent studies a major's changelog before it is raised.

It also checks the Node.js version the project declares against its end of life (EOL):

- It reads `.nvmrc`, `.node-version`, `.tool-versions`, `engines.node` and `node-version` in the workflows, and reports each with its EOL date, and where they disagree. A version within six months of its EOL gets a warning only
- For a version past EOL, it offers an update as a batch of its own, after the dependencies. You choose among the supported LTS versions newer than the one it replaces. `engines.node` is raised to the oldest supported LTS version, in published packages too, where the plan says that this is a breaking change
- It runs the full suite on the new versions, and only on ones you have installed. It never installs Node.js: when one is missing, it asks whether you install it, choose another, or skip the update. After the update, `node_modules` is built for the Node.js you were using when the versions declared outside the workflows allow it, and otherwise for the new version
- Versions in a Dockerfile, a container image of a workflow or a Compose file, `volta`, `devEngines`, `engines.runtime`, pnpm's `useNodeVersion`, `mise.toml` or a composite action are only reported, for you to change by hand

### `/house-keeper:deps-audit`

Resolves what `pnpm audit`, `npm audit` or `yarn audit` reports. It first checks which overrides and audit exclusions from earlier runs are no longer needed. Then it classifies each vulnerability by severity and by whether your code reaches the vulnerable feature, and fixes it by the mildest route that works: an update in range, a newer direct dependency, and a new override only for a serious and reachable vulnerability. An old override that holds a vulnerable version can be raised. What it does not fix, it reports with the reason.

It never runs `pnpm audit --fix` or `npm audit fix`, which change more than the items you approved.

### Commits

The skills commit only when you ask for it, in your request or when you approve the plan. Then each batch becomes one commit, made by your own commit rules or commit skill, such as `/flow:commit` from the [flow](../flow) plugin, or with plain `git commit` when you have none.

Otherwise all batches stay uncommitted. They cannot be split into commits afterwards, because they all rewrite the same `package.json` and lockfile.

## License

MIT
