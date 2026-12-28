# Running knip

How `/house-keeper:dead-code` runs `knip`, reads its result, and configures it without touching the project. Every run goes through this file, from the root of the repository's package (in a monorepo, the root of the monorepo).

## Which knip

- **The project has it** (`knip` in the root `package.json`): use that version, with `pnpm exec knip`, `npx --no-install knip` or `yarn knip`
- **It does not**: run it without installing it. `package.json`, the lockfile and `node_modules` stay as they are
  - pnpm: `pnpm dlx knip@<version>`
  - npm and yarn v1: `npx --yes knip@<version>`
  - yarn 2 or later: `yarn dlx knip@<version>`. When it fails because a peer package is missing, which knip 5 has and knip 6 does not, stop and ask the user

`<version>` is always an exact version: the newest one that is outside the project's release age, as the release age policy file says, and whose `engines.node` allows the Node.js in use (`npm view knip@<version> engines.node`). Use the same version for the whole run.

Before the first run, tell the user which version runs, that it is downloaded but not installed when the project does not have it, and that knip executes config files of the project, such as `vite.config.ts`, to read them. Do not wait for a reply.

## A run and its result

Run it with `--reporter json --no-progress`, and `-c <temporary config>` once there is one.

- When `--help` lists `--output-file`, add `--output-file <path>` (knip 6 has it, knip 5 does not). Otherwise take the JSON object that has an `issues` key from stdout: the project's config files can print there too, even other JSON
- Write each result to a **new** path outside the repository. A run that fails leaves an older file as it was, and it would be read as the new result

**Only exit 0 or 1 together with such an object is a result.** The object tells whether there are findings, not the exit code: with `rules` set to `warn`, knip lists findings and exits 0, and an unknown option exits 1. Exit 2 is a failure, also when findings were printed.

On a failure, read the error:

- A config file of the project misses an environment variable: set a placeholder for this one command, and run it again
- Anything else, or it still fails: show the error, stop and ask

Never turn off the plugin that reads the file (`"vite": false`). That also removes the entries it supplies, and the config file and its packages then look unused.

Unused files are listed as `files` of each entry of `issues` in knip 6, and as `files` at the top level in knip 5. The other kinds are under each entry of `issues`, next to the `file` they belong to, mostly as lists. `suppressed`, when it is there, holds what the project chose to accept: report the count, and leave it.

The JSON does not hold the **configuration hints**. To read them, run knip once more without `--reporter`, with the same `-c`, and read stderr too: that is where they are printed. They tell, for example, that an entry pattern matches no file, which causes false findings.

## The temporary config

A file outside the repository, passed with `-c`. Its patterns still count from the project's root. It starts from the project's own settings and adds to them, because with `-c` knip does not read the project's config file.

- **Where the project's settings are**: the first of `knip.json`, `knip.jsonc`, `.knip.json`, `.knip.jsonc`, `knip.ts`, `knip.js`, `knip.config.ts`, `knip.config.js`, or `knip` in `package.json`. The last stays in force with `-c`, but a key in the temporary config replaces the same key there as a whole
- **JSON, or `package.json`**: copy the settings, and add to the copy
- **TypeScript or JavaScript**: write a `.ts` file that takes the project's settings over. They can be a function, and spreading a function gives nothing, without an error:

  ```ts
  import base from '/absolute/path/to/knip.ts';
  export default async (options: any) => {
    const own: any = typeof base === 'function' ? await (base as any)(options) : base;
    return { ...own, entry: [own.entry ?? defaults, 'src/plugins/a.js'].flat() };
  };
  ```

  `defaults` stands for the `entry` of `knip` in `package.json` when it has one, and otherwise for the two default patterns below, written out. `entry` can also be a single string, which `flat()` covers and a spread would split into characters

  knip then reports the project's own config file as unused. Ignore that finding

### Adding an entry

An entry is a file knip takes as used, together with what it imports. **`entry` replaces the defaults**, so an `entry` with only the added file makes the real entry points look unused.

- The project sets `entry`: keep its value, and add the file
- It does not: write the defaults first, `{index,cli,main}.{js,mjs,cjs,jsx,ts,tsx,mts,cts}` and `src/{index,cli,main}.{js,mjs,cjs,jsx,ts,tsx,mts,cts}`. A hint that one of them is redundant is harmless
- In a monorepo, the entry of a workspace goes under `workspaces["<directory>"]`, with patterns that count from that directory:
  - Only the most specific key applies to a workspace; keys are not merged. So a new key starts as a copy of the one that applied before, such as `packages/*`
  - Once there is a `workspaces` key, `entry`, `project` and `paths` at the top level no longer apply. When you add the first one, also add `"."` with their values

**Check each addition**, in two ways:

- No file you added is still reported. When one is, its pattern does not match, and what it uses would be removed: `entry` holds glob patterns, and knip 5 reads the brackets of a path such as `src/(admin)/a.js` or `src/[[...slug]]/a.js` as part of the pattern. Put `\` before each bracket, which is `\\` in JSON, as in `src/\\(admin\\)/a.js`
- The run reports no file and no dependency that the run before did not. When it does, the config lost a setting: correct it before you go on

New unused exports, and new `unlisted` or `unresolved` findings, are normal, because knip now reads files it did not read before.

## Saving the settings

Only when the user asks for it, as the last batch.

- Save the entries of the files that are **in use**. Leave out the files that are only doubtful or that the user chose to keep: a saved entry would hide them from every later run
- The project has settings: add the entries there, by the rules above, and show the text before you write it
- It has none: write `knip.json`. **Never put a `knip.json` next to another config file**: knip would read it instead

The batch passes when a run without `-c` reports none of the files whose entries were saved.
