# house-keeper

Skills for the periodic upkeep of a project: work that comes around on its own, not tied to a code change.

## Install

```sh
claude plugin marketplace add mach3/claude-plugins
claude plugin install house-keeper@mach3
```

Requires `git`. It depends on no other plugin.

- deps-audit and deps-outdated need the project's own package manager. `npm` is also used to look up when a version was published, and `gh` to read Dependabot alerts when you ask about them. deps-outdated reads the end-of-life dates and the releases of Node.js from the Node.js project over the network
- dead-code needs the project's own package manager, and runs [`knip`](https://knip.dev). When the project does not have it, it is downloaded for the run and not installed, and `npm` is used to choose its version
- actions-outdated needs `gh`, logged in to github.com. It also uses [`actionlint`](https://github.com/rhysd/actionlint) when it is installed, and needs the [`gh actions-lock`](https://github.com/github/gh-actions-lock) extension to update a repository that has an actions lockfile

## Skills

- `/house-keeper:deps-audit` and `/house-keeper:deps-outdated` keep the dependencies of a project up to date
- `/house-keeper:dead-code` removes its unused files, exports and dependencies
- `/house-keeper:actions-outdated` keeps its GitHub Actions workflows up to date, whatever the language of the project

All of them start only from a clean git tree: with uncommitted changes to tracked files, they stop and ask you to commit or stash first. They show the whole plan and wait for your approval before they change any tracked file.

The skills for pnpm, npm and yarn cover these package managers:

| | pnpm | npm | yarn v1 | yarn 2 or later |
|---|---|---|---|---|
| `/house-keeper:deps-audit` | yes | yes | yes, without judging old `resolutions` | yes, without judging old `resolutions` or audit exclusions |
| `/house-keeper:deps-outdated` | yes | yes | yes | no |
| `/house-keeper:dead-code` | yes | yes | yes | yes; with Plug'n'Play, a dependency is removed only when you name it |

The two deps skills work the same way:

- Two things happen before the approval: when `node_modules` is missing or stale, they install from the lockfile, and deps-audit tries removing old overrides and audit exclusions, one at a time and then together, undoing each trial at once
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

### `/house-keeper:dead-code`

Finds unused files, exports and dependencies with `knip`, checks each finding against the repository, and removes the approved ones in three batches: files, then exports, then dependencies. Each batch gets the full suite, against a baseline taken before the first one.

- **Removed when you approve the plan**: findings for which the repository shows no use. An unused export that its own file still uses loses only the word `export`; otherwise its declaration goes too
- **Removed only when you name them**: doubtful findings, such as a file that a template string or a glob may load, a test, a declaration that does something when it runs, a peer dependency of this or another package, and files and exports that others can import from a published package by path
- **Only reported**: CommonJS exports, a statement that also exports a name in use (`export const { a, b } = o`), enum members, duplicate exports, files git does not track or a tool generated, and packages that are used but not declared
- **Kept with everything they use**: a file that stays also keeps the exports and packages only it uses

No check shows that a file loaded only at run time is missing, so look at the plan closely when the project has few tests. The plan says which checks are missing. When a list has more than about 50 rows, the plan shows the counts by directory or manifest and names a file outside the repository that holds the full list. Your approval covers that list.

Something shown as in use stays unless you name it and confirm once more, after seeing what would stop working.

`knip` executes config files of the project, such as `vite.config.ts`, to read them. Settings against false reports live in a temporary config outside the repository, and are saved in the project's own `knip` settings only when you ask. What only tests use is not found.

### `/house-keeper:actions-outdated`

Updates the actions in `.github/workflows/` and in the repository's own composite actions. It lists every `uses:` reference with its version and the latest one, and updates patches and minors together and each major apart. For a major you choose to raise it, take the newest version of the same major where there is one, or skip it. A version it writes in full must have been public for the release age of the project's policy, or for 3 days. A tag such as `v7` follows its newest release by itself, whatever its age, unless a lockfile covers it.

A workflow cannot run locally, so the skill compares the inputs and outputs of both versions of an action with the steps that use it, and shows the result before you approve. After each batch it also runs `actionlint` when it is installed. **It never pushes: whether the workflows pass on GitHub shows only when you do.**

- **Pinning**: it offers to pin the actions to commit SHAs, with the version as a comment. It pins only when you choose to, in your request or in reply to the plan; when pinning is all there is to do, approving the plan is that choice, for all of them unless you named some
- **Lockfile**: when the repository has `.github/workflows/actions.lock`, it regenerates the file with each update. Without the `gh actions-lock` extension, it only reports the actions the lockfile covers. It never creates a lockfile
- **Archived and deprecated actions**: it reports them and never replaces one by another action. A newer version of the same action, or a pin, is offered as for any other
- **Only reported**: runner labels whose images are being retired, workflows that a tool generated, and references that name no version, such as `@main`

### Commits

The skills commit only when you ask for it, in your request or when you approve the plan. Then each batch becomes one commit, made by your own commit rules or commit skill, such as `/flow:commit` from the [flow](../flow) plugin, or with plain `git commit` when you have none.

Otherwise all batches stay uncommitted. They cannot be split into commits afterwards where they rewrite the same files: `package.json` and the lockfile in the deps skills, a shared workflow in actions-outdated, a source file with changes of two batches in dead-code.

## License

MIT
