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

Neither skill changes the source code or commits anything.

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

- A document describes one commit for its whole life. When the code has changed since, a run says which cited files changed but does not update the document. When that commit no longer exists, answers and decisions can still be recorded, but no new facts.
- To make that rare, the recorded commit is the one the branch shares with the default branch, unless commits on the branch have changed the source. Uncommitted changes are never in a document; the report names them.
- A stamp shows that a decision's text has not changed, not that a person made it. The report lists every decision recorded in a run, so check that list.
- A git repository with at least one commit is required. Files in submodules and behind symlinks cannot be cited. A document that a sparse checkout leaves out has to be checked out before a run can continue it.

## Script

`scripts/spec_doc.py` does what does not need judgment: `find` and `prepare` locate the documents and the source at the right commit, `check` enforces the format, `excerpts` prints cited code and saves it to a file for the checking agent, `stamp` ties a decision to its text, and `finish` replaces the document only when `check` passes. The plugin's PreToolUse hook lets the skills run it without a permission prompt in later turns.

## License

MIT
