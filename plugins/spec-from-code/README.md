# spec-from-code

Skills that recover specifications from existing code, for taking over a codebase, replacing a system, or preparing it for verification. The code shows how a system behaves now, not how it should behave. So the documents keep three things apart: facts with their file and line, guesses about intent, and unknowns only a person can settle.

## Install

```sh
claude plugin marketplace add mach3/claude-plugins
claude plugin install spec-from-code@mach3
```

Requires `git` and Python 3.9 or later (standard library only).

## Skills

### `/spec-from-code:map`

Lists the features of the codebase with their entry points (screens, APIs, batches, external integrations), suggests an order to specify them in, with the reason, and saves the list as `map.md`. A rerun reads the code again at the current commit and keeps each feature's slug.

### `/spec-from-code:clarify <feature> [purpose]`

Writes the specification of one feature. `map` is not required first.

On the first run it reads the code, writes the document, has a read-only agent check every item against the code and look for what is missing, and asks you up to four of the open questions. Later runs record what people say, and leave every ID as it was. The purpose decides which open items the report lists:

| Purpose | What people add | What the report lists |
|---|---|---|
| `handover` | Answers to the unknowns | Open questions grouped by whom to ask, ready to paste into a message |
| `replacement` | `keep`, `change` or `drop` for each behavior | Suspected bugs and undecided behavior |
| `verification` | Confirmed properties | Candidate properties and what they rest on |

Each property names the kind of tool that suits it: Quint for state and ordering, property-based testing for calculations, database constraints or authorization tests for data relations and permissions, a lint rule for coding rules. The plugin does not run these tools or generate their input.

### `/spec-from-code:sync [feature]`

Brings one document, or all of them, up to date with code that changed since. A script compares the commit each document describes with the newer one, corrects the citations that only moved, and lists the items to read again. The skill updates those items, has the read-only agent check them, and moves the document to the newer commit only when every one of them has been handled.

- When newer code makes a confirmed property worse, the document stays where it is and gets a question: is the code wrong, or should the property change? Answer it in the reply, or later with `clarify`, and run `sync` again.
- Every other decision whose item changed goes back to unconfirmed, and you are asked whether it still stands.
- It also names new features that no document describes, and files that no document cites. It does not specify them: run `clarify` or `map`.
- `map.md` is not synced. When it is outdated, the report says so; run `map` again.

No skill here changes the source code, commits anything or files an issue.

## Documents

Documents are Markdown in `docs/specs/`: `map.md`, and `<feature>.md` for each feature. When the project already keeps other specifications, the first run asks where to save; later runs find the directory by themselves.

| ID | Item |
|---|---|
| `B-001` | Current behavior, with the file and lines. Behavior that looks like a bug is recorded as it is and marked |
| `I-001` | Inferred intent, with what it was inferred from |
| `U-001` | An unknown or a contradiction, with whom to ask |
| `P-001` | A property that must hold, with the items it rests on |

The full format is in [`skills/clarify/format.md`](skills/clarify/format.md).

**Editing by hand** is fine. An answer or decision typed into the file has no stamp, so the next run asks you to confirm it; until then it is kept and counts as open. A fact changed by hand is not checked against the code again. A stamp is a digest of the decision and the item's text. When either changes later, the decision has to be confirmed again.

## Limits

- A document describes one commit, and only `sync` moves it to a newer one. When the code has changed since, a `clarify` run says which cited files changed but does not update the document. When that commit no longer exists, `clarify` can still record answers and decisions, but no new facts; `sync` then reads every item again.
- To make that rare, the recorded commit is the one the branch shares with the default branch, unless commits on the branch have changed the source. Uncommitted changes are never in a document; the report names them.
- `sync` finds new features, and changes that concern a document without touching what it cites, by reading the changes. That is a judgment: it can miss some, and `status` does not count them.
- A `Searched:` field that is not in the form `format.md` gives makes its item one to read again after any change in the source.
- A stamp shows that a decision's text has not changed, not that a person made it. The report lists every decision recorded in a run, so check that list.
- A git repository with at least one commit is required. Files in submodules and behind symlinks cannot be cited. A document that a sparse checkout leaves out has to be checked out before a run can continue it.

## Script

`scripts/spec_doc.py` does what does not need judgment: `find` and `prepare` locate the documents and the source at the right commit, `check` enforces the format, `excerpts` prints cited code and saves it to a file for the checking agent, `status` tells how far each document is behind, `reread` records that an item is still right, `stamp` ties a decision to its text, and `finish` replaces the document only when `check` passes. The plugin's PreToolUse hook lets the skills run it without a permission prompt in later turns.

To show in CI how far the documents are behind, run it from a checkout of this repository, in a clone of your project with its full history (`fetch-depth: 0` for `actions/checkout`). It prints one line for each document and exits with 0 also when some are behind:

```sh
python3 <claude-plugins>/plugins/spec-from-code/scripts/spec_doc.py status --summary
```

## License

MIT
