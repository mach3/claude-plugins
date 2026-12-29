# Judging and removing findings

What knip reports is only a candidate: it does not follow every way a file, an export or a package can be used. This file says which state each finding is in, and how to remove one. "Reported" below means reported by knip.

| State | What happens |
|---|---|
| **in use** | kept, and shown with the place that uses it. Removed only when the user names it and confirms what would break, and never when it also fits "report only" |
| **report only** | never removed by this skill |
| **doubtful** | removed only when the user names it, or the group it is in |
| **removable** | removed once the plan is approved |

When more than one state fits, the first in this table counts.

## What counts as a use

Search the tracked files and the untracked ones git does not ignore, without the lockfiles.

- **Only a use in a file that stays counts.** Reported files that import each other are not in use because of that
- A mention in prose or in a comment is no use. Name it in the plan, so that the text can be corrected
- An `unresolved` import means that knip could not follow something. Treat a finding it could point to as doubtful

**Every reported file that stays is an entry in the temporary config**, whatever the reason: in use, doubtful, report only, or left out by the user. So once the files are judged, run knip with them as entries, and judge again what it still reports, until nothing changes. The packages and exports that only a kept file uses are then no longer reported. Without this, the kept file would stop working.

**A package others can import by path**: one without `"private": true` in its `package.json`, and either without an `exports` field or with a pattern in it such as `"./*"`. Its files and exports are doubtful, because nothing in the repository shows who uses them. Do not repeat this for each finding: make one group per package, and ask one question.

**A published package whose entry point is build output**: one without `"private": true` where `exports`, `main`, `module`, `types` or `bin` names a file that does not exist or that git ignores, such as `./dist/main.js`. knip cannot always tell which source file it is built from, and then reports the source of the whole package as unused. When such a source file is reported, find it (the build config, `tsconfig.json`, a file of the same name in the source directory). It is in use, with the field of the manifest as the place that uses it, so it becomes an entry. When you cannot tell which one it is, the reported files and exports of the package are doubtful, as one group. When more than half of the files are reported, Step 1 of the skill comes first: propose this entry there, and wait.

## Files

| State | When |
|---|---|
| in use | a file that stays names it by a path that leads to it: an import knip did not follow, `<script src>`, a config file, a script, CI, a Dockerfile; or it is the source of a published package's entry point (above) |
| report only | git does not track it, or its header says that a tool generated it |
| doubtful | a template string, a glob or a directory scan in a file that stays can reach it; it declares global types (see below); it looks like a test, a migration or a story, or lies where an installed tool looks by convention; its package can be imported by path, or its entry point could not be traced to a source file (above) |
| removable | none of these |

Only a glob that loads files when the program runs or is built counts. `include` in a `tsconfig.json`, and the globs of a linter, a formatter or a coverage report, reach every file and show no use. One kind of file does work through `include` alone: a TypeScript file (`.ts` or `.d.ts`) with `declare global` or `declare module`, or one that declares something and has no import or export. Nothing imports it, and without it other files no longer typecheck.

A deleted test makes no check fail, and a file found by convention is named nowhere. That is why both are doubtful.

**To remove a file**, delete it with the command the user's rules name, or else with `rm -- <file>`, naming each file. Do not use `git rm`: it also changes the index.

## Exports

These are the findings under `exports` and `types`.

| State | When |
|---|---|
| in use | a file that stays reads it from this module in a way knip does not follow, such as `mod.name` on a dynamic import |
| report only | see the list below |
| doubtful | a file that stays takes the whole module (a dynamic import, `import * as`, `require`) and reads it by a computed key, goes through its names or passes it on; an installed tool or framework may read a name like this from a file like this by convention; its declaration does something when it runs (a call, `new`, `await`, a decorator, a static block); its package can be imported by path, or its entry point could not be traced to a source file (above) |
| removable | none of these |

Report only:

- CommonJS exports: knip reports `exports.a` also when another file reads it as `c.a`
- a statement that also exports a name in use, such as `export const { a, b } = o` or `export const a = 1, b = 2`: without the word `export`, both names are gone
- an overloaded function, and a name declared more than once in the file, such as two `interface` blocks, or a `const` and a `type` of one name: knip gives one finding, but the declarations have to change together
- an anonymous default export
- an export of a file that is report only
- `nsExports`, `nsTypes`, enum members and namespace members
- `duplicates`. A name in it that `exports` or `types` lists too is judged there
- every other kind of finding this file does not name, such as class members or cycles

### Word or declaration

For each export to remove, decide whether only the word `export` goes or the whole declaration. Run knip once more with `ignoreExportsUsedInFile: true` added to the temporary config, and search the file for the name of the declaration:

- **The file uses the name elsewhere**: drop only the word `export`. `export default f;` and `export { f as g }` are such uses while that export stays, although knip can report `f` in both runs
- **It does not, and the second run reports it too**: delete the declaration
- **The two disagree in any other way**: drop only the word

A use inside the declaration itself, such as a function that calls itself, or inside a declaration or an export statement this plan removes, is no use. knip can count it as one, so there the search alone decides.

When the project itself sets `ignoreExportsUsedInFile`, keep its value in the ordinary runs. Exports used in their own file are then not reported, and stay.

### Other forms

- `export { a, b }`, with or without `from`, loses the name; the statement goes when no name is left. `export default Foo;` goes as a whole. `export default function Foo() {}` and `export default class Foo {}` lose both words, `export default`; knip reports them as `default`, so search for `Foo`. A declaration in the same file that is still exported under another name stays as it is; any other is judged as above
- While a re-export of a name stays, the export it takes the name from stays too
- **When an export is left out**, by the user or after a failed batch, judge again every export, declaration and import that was to go because only this export used it. knip still reports them, but the code that stays needs them: at most the word `export` goes

### What goes along

- **Imports and declarations in the same file that only the deleted code used** go with it. List them in the plan
- **A module that is no longer loaded.** When this takes away the last import or re-export of a module in the file, leave `import '<module>';` in its place: loading a module can register something or change a global. Leave it out only when another file that stays loads the module, or when the module holds nothing but declarations. An import of types alone just goes
- **A file without any import or export left** gets `export {};`, so that it stays a module

## Dependencies

These are the findings under `dependencies` and `devDependencies`.

| State | When |
|---|---|
| in use | a config file, a script, CI, a Dockerfile or a source file that stays, and that gets the package from this manifest, uses the package or a command it provides |
| report only | `optionalPeerDependencies`, `catalog`, `catalogReferences` |
| doubtful | see the list below |
| removable | none of these |

**A finding under `devDependencies` that the same manifest also lists under `dependencies`** is a duplicate line: it is removable whatever uses the package, because the other line stays.

Two kinds of text name a package without using it:

- **Another workspace that declares the package itself.** For a finding in the manifest of a workspace, look at the files of that workspace, at the scripts, CI files and Dockerfiles that run something in it, and at the workspaces that use the package without declaring it: npm and yarn can still resolve it for them, and `unlisted` names them. For a finding in the root manifest, leave out only the workspaces that declare the package
- **Settings that only manage its version**: the dependency lists of a manifest, `catalog` entries, `overrides` and `resolutions`, release age exclusions, and rules for Renovate or Dependabot. An override that refers to the dependency as `$<name>` does use it: `pnpm remove` still succeeds then, but the next `pnpm install` fails. Report those that are left over after the removal

Doubtful:

- an installed package lists it as a peer dependency, an optional one included. Look at every installed package, not only the direct dependencies: search the lockfile for the name under `peerDependencies`. The lockfile of yarn v1 and an npm lockfile with `lockfileVersion` 1 do not hold them, so search the `package.json` files in `node_modules` there
- the same manifest also lists it under `peerDependencies`: the package asks its own users to install it
- it provides a command that nothing names: someone may run it by hand
- it is a plugin or preset that a tool can load by its name
- the project uses Plug'n'Play: there is no `node_modules` for knip to read, so this holds for every dependency

**To remove them**, run one command per manifest, with all its approved packages: `pnpm remove`, `npm uninstall` or `yarn remove`. For a workspace, narrow it as "Applying a batch" in the verification strategy says. At the root of a yarn v1 workspaces project, add `-W`.

These commands delete the package from every list of that manifest. So when it is in another one too, such as `peerDependencies`, or `dependencies` for a finding under `devDependencies`, do not use them for it: delete only the line knip reported, and run `pnpm install`, `npm install` or `yarn install`.

Afterwards, compare the lockfile with the last checkpoint. **A package version that was not there before is a failed check.** Changed flags (npm adds `"dev": true` to a package that only a dev dependency still needs) and changed peer suffixes in keys (pnpm) are normal. A catalog entry that nothing uses any more stays, and is reported.

## Only reported

- `unlisted`, `unresolved` and `binaries`: they are missing declarations, not unused code
