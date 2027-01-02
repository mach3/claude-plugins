---
name: clarify
description: Write the specification of one feature from its existing code, with current behavior (file and line), inferred intent and unknowns kept apart, and record in it what people answer and decide. A first run writes the document; later runs add answers for a handover, keep / change / drop for a replacement, or confirmed properties for verification, without changing any ID. Use when the user says "/spec-from-code:clarify <feature>", "write the spec of this feature from the code", "document how this feature behaves now", or answers questions such a document left open; do not use to specify something not built yet, to list features (use /spec-from-code:map), to bring a document up to date with newer code (use /spec-from-code:sync), or to change the source code.
argument-hint: "<feature> [handover | replacement | verification]"
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py:*), Read, Grep, Glob
---

# Clarify

Turn one feature's code into a specification people can review, then settle its unknowns with them. Never change the source code, not even to fix a bug you find: the only file you edit is the draft in the run directory, and only `finish` writes into the project. Never commit.

Three rules hold in every step:

- A fact about the code is a `B` item with its lines. A guess is an `I` item. What the code cannot tell is a `U` item. Never fill an unknown in with something plausible.
- Only a person decides. Write a `Decision:`, an `Answer:`, or `confirmed` / `rejected` only from what the user states or passes on from somebody else, and stamp only those, in the run they were said.
- Never copy the value of a secret (key, token, password, personal data) into the document; name where it is read.

Run each `python3` command in this skill exactly as written, as a Bash call of its own, with no variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a permission prompt in later turns. On exit 2 of any of them, report stderr as the cause and stop, unless a step says otherwise.

Read `${CLAUDE_PLUGIN_ROOT}/skills/clarify/format.md` first; it defines the document.

## 1. Settle the feature and the directory

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py find
```

**Feature.** Match the whole argument against the slugs and names in `documents` and `features`.

- One matches: use its slug.
- Several match: ask which.
- A document has an `error`: say so in the report, and go on when it is another feature's.
- None matches, and the last word is `handover`, `replacement` or `verification`: that word is the purpose, and the rest names the feature. When the rest matches nothing either, ask which reading is meant.
- None matches otherwise: choose a slug from the argument, say so, and go on. `map.md` is not needed.
- No argument: when the user is answering an open question or deciding on an item, use the document it belongs to. Otherwise list the features and documents and ask which.

**Directory.**

- **One entry in `directories`**: use it, without asking.
- **Several**: use the one that holds the matched feature, or ask, and pass it with `--dir`.
- **None**: use `default`. But when `default_has_markdown` is true or `candidates` is not empty, the project already keeps specifications of its own: ask once where to save, offering `default` and the candidates, and pass the answer with `--dir`. When `not_downloaded_count` is above 0, git has not downloaded that many Markdown files a sparse checkout leaves out, and `not_downloaded` holds the first 50: a document of this plugin among them is not listed, so ask whether there is one, and where, before you use `default`.

## 2. Prepare

Pass the session's scratchpad directory as an absolute path, and add `--dir <dir>` when step 1 chose one:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py prepare <scratchpad> <slug>
```

It prints:

- `new`: true on a first run. Go to step 3. Otherwise go to step 4.
- `run` and `draft`: the run directory, and the file to edit in it.
- `commit`: the commit the document describes. Only `/spec-from-code:sync` moves a document to a newer one.
- `source_root`: where to read the code. Read only there, because the project's own files may be at another version.
- `commit_available`: when false, `source_root` is null. Answers and decisions can be recorded, but no `B` or `I` item can be added or changed. Say so in the report.
- `uncommitted`: files with uncommitted changes, which are not in the document, and `not_compared`: files git was told not to compare, whose local edits, if any, are not in it either. Each holds the first 50, with the total in its `_count`. Name those that belong to the feature in the report.
- `changed_since`: cited files that have changed since `commit`. Name them in the report, say that the document still describes `commit`, and suggest `/spec-from-code:sync <slug>`.

When it exits 2 because the file exists and is not this plugin's, ask for another slug or directory.

## 3. Write the first draft

Read the feature from its entry points down, then widen: for each stored state, find every place that writes it, and for each operation, every caller. A batch or an admin screen that writes the same state belongs to the document.

Fill every section of the format:

- Work through each operation's failures, retries, concurrency, and transaction and lock boundaries, even when the code does nothing about them. "Nothing retries this" is behavior too, and needs `Searched:`.
- State the assumptions a reader without the code would need: how many participants act at once, how they communicate, whether messages can repeat or arrive out of order, and what is assumed about time. What the code does not show is a `U` item.
- Record behavior that looks wrong as it is, with `Suspected bug:`.
- Propose, as `P` candidates, the properties the feature seems to rely on. `Based on:` lists every operation that could break the property, not only the one that upholds it.
- For `Ask:`, suggest the people git names for the related lines, followed by `(suggested from git history)`, or a role. Write `unknown` rather than inventing one. `<path>` is relative to the current directory, not to the repository:

  ```bash
  git log -5 -s --format=%an -L '<first>,<last>:<path>' <commit>
  ```

- In `coverage`, point each topic at the items that describe it, or say where you looked.

Then go to step 5.

## 4. Record what people said

Read the draft. When the user's message already answers or decides something, record it now; the questions come in step 8.

- **Answer**: fill `Answer:` of the `U` item. When it reveals behavior of the code the document lacks, read that code under `source_root`, add it as `B` items, and name them in the item's `Related:`. Update what they affect too: the transitions of a state, `coverage`, and the `Based on:` of a property they could break. When the code at `commit` does not show what the answer says, record the answer as given and add the contradiction as a new `U` item. When the commit is gone, change nothing but the `U` item: the behavior stays in the answer.
- **Answer to a sync question**, a `U` item whose statement has a `Sync question:` line: it asks about code newer than `commit`, so none of the rest of this step applies to it. Fill and stamp only its `Answer:`, and leave that line as it is. Change no property, and add no contradiction or behavior. The answer says that the code is wrong, or that the property should change. For the second, show the exact new statement, and the new title when the old one no longer fits, get an explicit yes for them, and write them into the answer. Until that yes, keep what was said as the `Answer:` with `Stamp: pending`, and ask for the yes in step 8. An answer counts only for the result in the line. So when the property should go and that result is not `withdrawn`, or it should stay and the result is `withdrawn`, add `Withdrawn: <reason>` to this item, and record the answer in a new `U` item that has the same text, but in its line the result the answer is about: `withdrawn`, or the `Current code:` the question names for a property that stays. Then suggest `/spec-from-code:sync <slug>`, which acts on the answer.
- **Keep, change or drop**: fill `Decision:`, and `Target:` for `change`; ask what it should become when the user did not say. One statement may cover many items ("keep all except B-012"): run `check` as in step 5, apply it to the IDs in `open.undecided_behavior` that are not in `open.pending` (they are printed even when `check` exits 1), and list the resulting IDs in the reply. Replace an existing `Decision:`, stamped or typed by hand, only when the user names that item; otherwise leave it, and say which ones were left.
- **Properties and intent**: before you set `confirmed`, show the item's exact statement and get an explicit yes for it. A general "looks good" to the document confirms nothing; one yes covers several items only when all their statements were shown. When the person corrects the wording, change the statement and show it again. When step 5 of an earlier run set this item's `Status:` back and added a `U` item asking whether it stands, the same reply settles that `U` item: fill its `Answer:` with what the person said, and stamp it too, also when the reply leaves the first item's `Status:` as it is and there is nothing to stamp there.

`By:` is the person who decided. When the user passes on somebody else's answer, it is that person. Never take the name from git settings. When it is not clear, set `Stamp: pending` on the `Decision:` or `Answer:` instead of stamping it, leave a `Status:` as it was, and ask in step 8. `On:` is the day they decided, or today.

Correcting an item is allowed; deleting or renumbering one that is already saved is not. Retire it with `Withdrawn:`.

Then stamp these items, and no others. `stamp` needs `By:` and `On:`, and replaces a `pending`:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py stamp <run> <ID>...
```

## 5. Check

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py check <run>
```

Exit 1 means `errors` is not empty. Fix the draft and check again until it exits 0. These are not yours to settle:

- **A decision without its stamp, or whose text changed after it was stamped**: somebody edited the file by hand, or this run changed the text under a decision. Set `Stamp: pending` on a `Decision:` or `Answer:`, and keep what was typed, even when it is incomplete, such as `change` without a `Target:`. A `Status:` cannot be pending: set it back to `inferred` or `candidate`, remove its `By:`, `On:` and `Stamp:`, and add a `U` item that quotes what it said, asks whether it stands, and names the item in `Related:`, so that the claim is not lost. Step 8 asks the user about both.
- **A decision in `lost_decisions`**, which `check` prints beside `errors`: it was stamped before this run and is not any more. Put it back as it was, unless step 4 changed it because of what the user said, or this step set it to pending or back. Name those in the report.
- **An ID that `check` reports as missing from the draft or used twice**: restore the missing item from the project's file or its committed version. For a duplicate, ask the user which item keeps the number.

## 6. Verify the facts

Skip this step when `changed_items`, which holds only `B` and `I` items, is empty. Otherwise print the code those items cite, which also saves it as `<run>/excerpts.txt`:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py excerpts <run> <ID>...
```

Launch one `spec-from-code:verifier` agent in the foreground. Its prompt holds `source_root`, the path of the draft, the IDs in `changed_items`, and the path `<run>/excerpts.txt`, not its text: a long copy loses lines. Do not add what you expect it to find.

Act on its reply as follows. Check an unsupported, unclear or missing point against the code first.

- **`CANNOT READ` for the draft or `excerpts.txt`**: launch it again with the items' full text pasted in place of those two paths. Start there for the second verifier below too.
- **`CANNOT READ` for `source_root`**: do its checks yourself, following its instructions in `${CLAUDE_PLUGIN_ROOT}/agents/verifier.md`.
- **unread**: check the item yourself in the same way. When you cannot read its evidence either, treat it as unclear.
- **unsupported**: correct the item. When it cannot be corrected, remove it if it is new in this draft, or add `Withdrawn:`.
- **unclear**: put the open part into a `U` item, and cut the original down to what the code shows, or retire it as above when nothing is left.
- **missing**: add the behavior.

Run `check` again, run `excerpts` for only the items this changed, and send those to a new verifier in the same way. Act on its reply by the same list, except that an item it calls unsupported or gives no verdict is treated as unclear. Do not verify what this second round changes, and run `check` again. Name in the report the items that had no independent check, including those the second round added or changed.

## 7. Save

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py finish <run>
```

Save before you ask anything in step 8: the user may answer days later or never, and what this run recorded must not be lost with it.

When it exits 2 because the document changed after `prepare`, prepare again and carry your changes over.

## 8. Report and ask

The purpose is `handover`, `replacement` or `verification`: from the argument, or from what the user said they need the document for. Report, in the user's language:

1. The path of the document, that it is not committed, the commit it describes, and any warning `finish` printed.
2. What was added or changed, by ID, and what the verifier made you correct.
3. Every item in `stamped`, with the decision and whose it is, so that a wrong record is noticed.
4. The open items for the purpose, those that block most others first:
   - **handover**: the unanswered questions grouped by `Ask:`, each group written so that it can be pasted into a message to that person;
   - **replacement**: the suspected bugs, then the other undecided behavior, and that one reply such as "keep all except B-012" settles many;
   - **verification**: the candidate properties with what they rest on, and the confirmed ones that rest on an open unknown (`confirmed_on_open_unknowns`);
   - **no purpose given**: the number of open items for each of the three. Do not ask which one it is.

Then ask, in the same message:

- **Unknowns**: the first ones in `open.unanswered` that are not in `open.pending`. It lists those that block most other items first; ask at most four. Give each its ID, the question, and what depends on it, so that it can be answered without opening the document. Skip one step 5 added for a set-back `Status:`, asked below, and one the user already said they cannot answer in this session, and take the next. "I don't know" leaves an item open.
- **Decisions to confirm**: besides those four, every item in `open.pending`, and every `U` item step 5 added for a `Status:` it set back, each with the full text of the item it is about. Ask whether the decision stands and whose it is, and for what an incomplete one lacks.

End with how to go on: reply here, or run `/spec-from-code:clarify <slug>` later with the answers or decisions.

A reply is a new run: start again at step 2 with the same slug, and record it in step 4. No reply about an item is not a yes: it stays open. After recording a reply, report what is left, naming any decision this run set to pending or set back, without asking again.
