---
name: map
description: List the features of an existing codebase with their entry points (screens, APIs, batches, external integrations), suggest which one to specify first and why, and save the list as map.md in the project's specs directory. A rerun refreshes the list at the current commit and keeps each feature's slug. Use when the user says "/spec-from-code:map", "list the features of this codebase", "what does this system do" or "where should I start specifying this"; do not use to write a feature's specification (use /spec-from-code:clarify), or to change the source code.
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py:*), Read, Grep, Glob
---

# Map

List the features of the codebase, wide and shallow. Reading a feature in depth is `/spec-from-code:clarify`'s job. Never change the source code: the only file you edit is the draft in the run directory, and only `finish` writes into the project.

Run each `python3` command in this skill exactly as written, as a Bash call of its own, with no variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a permission prompt in later turns. On exit 2 of any of them, report stderr as the cause and stop, unless a step says otherwise.

Read `${CLAUDE_PLUGIN_ROOT}/skills/clarify/format.md` first; it defines `map.md`.

## 1. Find the directory

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py find
```

- **One entry in `directories`**: use it, without asking.
- **Several**: ask which part of the repository to map, and pass its directory with `--dir`.
- **None**: use `default`. But when `default_has_markdown` is true or `candidates` is not empty, the project already keeps specifications of its own: ask once where to save, offering `default` and the candidates, and pass the answer with `--dir`. When `not_downloaded_count` is above 0, git has not downloaded that many Markdown files a sparse checkout leaves out, and `not_downloaded` holds the first 50: a document of this plugin among them is not listed, so ask whether there is one, and where, before you use `default`.

## 2. Prepare

Pass the session's scratchpad directory as an absolute path, and add `--dir <dir>` when step 1 chose one:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py prepare <scratchpad> map
```

It prints `run`, `draft`, `commit`, `source_root`, `new`, `uncommitted` and `not_compared`. When it exits 2 because `map.md` exists and is not this plugin's, ask for another directory and prepare again with `--dir`.

## 3. List the features

Read only under `source_root`: it holds the code at `commit`, while the project's own files may have uncommitted changes.

Collect the entry points from where the project registers them (routes, pages, commands, schedulers, queue consumers, webhooks, clients of external services), then group them into features by what a user or another system gets done, not by directory. A feature is small enough to specify in one run; split one that has several independent states or purposes.

Write the draft in the format's `map.md` shape. A feature that is not in `map.md` yet but already has a document in the same directory (`documents` in what `find` printed) takes that document's slug.

On a rerun, derive every entry again from the code instead of trusting the old lines, since the commit has moved. Keep the slug of every feature already listed, even when its name changes, and set `Status: removed` on one that is gone. When a listed feature has a document under another slug, keep both as they are and name the pair in the report.

Set `Order:` by, first, how much other features depend on it, then the damage when it is misunderstood (money, permissions, data loss, external effects), then the number of its entry points. `Reason:` names which of these decided its place.

## 4. Check

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py check <run>
```

Exit 1 means `errors` is not empty. Fix the draft and check again until it exits 0. Then print the cited code and compare every `Entry:` with it, since `check` knows only that the lines exist:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py excerpts <run>
```

Correct each entry whose lines do not define it, and check again.

## 5. Finish

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py finish <run>
```

When it exits 2 because the document changed after `prepare`, prepare again and carry your changes over.

Report, in the user's language:

1. The features in order, each with its entry points and reason, and the ones that already have a document: run `find` again now, and read `document` of each feature. Name every document with an `error`: it could not be read, so do not call its feature undocumented.
2. On a rerun, what was added, renamed or removed.
3. Parts of the codebase you did not look into, so that they are not read as "no features there".
4. The path of `map.md`, that it is not committed, the files in `uncommitted` and `not_compared` (the first 50 of each) that belong to a feature, since local changes in them were not read, and any warning `finish` printed.
5. The next step: `/spec-from-code:clarify <slug>` for the first feature without a document.
