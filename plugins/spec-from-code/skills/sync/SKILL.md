---
name: sync
description: Bring the specifications written by /spec-from-code:clarify up to date with code that changed since, for one feature or all of them. Lists what the changes affect, reads those items again and updates them, and moves a document to the newer commit only when all of them are handled; asks the user when newer code breaks a confirmed property or changes what a decision was made on, and names new features that no document describes. Works inside one pull request and after several were merged. Use when the user says "/spec-from-code:sync", "update the specs to the current code", "are the specs still right" or "sync the spec of this feature"; do not use to write a new specification or only record an answer (use /spec-from-code:clarify), to refresh the feature list (use /spec-from-code:map), or to change the source code.
argument-hint: "[feature]"
allowed-tools: Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py:*), Read, Grep, Glob
---

# Sync

Move specifications to the code as it is now, without losing what people decided. Never change the source code, never commit, and never file an issue: the only file you edit is the draft in a run directory, and only `finish` writes into the project.

Three rules hold in every step:

- A document moves as a whole. While anything in it is unhandled, or a question about a confirmed property is open, it stays at its old commit, and nothing about the newer code is saved in it but that question.
- Only a person decides whether the code is wrong or a property should change. Write a `Decision:`, an `Answer:`, or `confirmed` / `rejected` only from what the user states or has answered, and stamp only those.
- Never copy the value of a secret (key, token, password, personal data) into a document; name where it is read.

Run each `python3` command in this skill exactly as written, as a Bash call of its own, with no variables, `&&`, `;`, pipes or redirection: the plugin's hook lets only that form run without a permission prompt in later turns. On exit 2 of any of them, report stderr as the cause and stop, unless a step says otherwise.

Read `${CLAUDE_PLUGIN_ROOT}/skills/clarify/format.md` first; it defines the document.

## 1. See what changed

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py status
```

With an argument, work on the document whose slug or title it names, and ask when none or several match. Without one, work on all. When the documents are in several directories, pass the directory of each one's `path` with `--dir` to every `prepare` below.

`target` is the newer commit. Each document has a `state`:

- `current`: it describes `target` or a newer commit.
- `unaffected`: no change reaches what it cites.
- `detached`: the same, but its commit is not in the history of `target`, for example after a squash merge.
- `behind`: it has items in `affected`, each with its `reasons`, or citations that only moved. The reasons are `citation` (cited lines changed or are gone), `file` (the cited file changed elsewhere), `searched` (something changed where its `Searched:` looked), `linked` (it names an item whose citation changed, directly or through the `Related:` of one or more `U` items) and `question` (a sync question about it is in the document). `citations` holds those that are not unchanged, and `commits` the commits that changed each cited file, with the merge that brought each one in; it is null in a shallow clone, where git cannot tell which commit changed a file. Say that then, and name no commits.
- `unavailable`: its commit is not in this clone. Run `git fetch origin <commit>` once, which asks the user for permission, and `status` again. When it is still unavailable, go on: `prepare` then marks every `B` and `I` item to be read again. Say so in the report.

Skip a document with an `error`, and name it in the report.

## 2. Look for what the citations do not show

For each document that is `behind`, `unaffected` or `detached`, list the files that changed since its own commit:

```bash
git diff --name-status <commit> <target>
```

Read each file's change once, with `git diff <commit> <target> -- ':(top,literal)<path>'` and, for an added file, `git show <target>:<path>`. The `top` is needed because the listed paths start at the git top level: without it, git prints nothing when the session is in a subdirectory. Do not read it from the working tree, which may hold uncommitted changes. Note:

- each change that looks like a feature no document describes, also when it is inside a file that a document cites;
- for each document, each change since its own commit that concerns it although no affected item shows it, such as a new writer of a state or a new caller of an operation it describes. Such a change belongs to that document and is not a new feature.

When there are too many files to read, take the added ones first, and name in the report those you did not read.

## 3. Choose what to do with each document

- **`current`**: leave it.
- **`unaffected`**: leave it, unless a change from step 2 concerns it. Then go on with step 4.
- **`detached`**: when a change from step 2 concerns it, go on with step 4. Otherwise prepare it as in step 4, and run `check` and `finish` without other edits: moving it is free now, and its commit may disappear later.
- **`behind`** or **`unavailable`**: go on with step 4.

Take the documents one at a time through steps 4 to 8.

## 4. Prepare

Pass the session's scratchpad directory as an absolute path:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py prepare <scratchpad> <slug> --sync
```

The draft is already at the newer commit, with the citations that only moved corrected and their decisions still valid. Where cited lines changed, the draft names the lines that took their place, as far as the diff shows them. The stamp of a decision on such an item no longer matches: step 5 says how to open that decision again. It prints `run`, `draft`, `commit` (the newer one), `source_root`, where to read the code at it, and `uncommitted` and `not_compared`, local files that are not in it; name those that belong to the feature in the report. `from` is the document's old commit, and `affected`, `citations` and `commits` are as in step 1.

`questions` holds the questions an earlier sync left in this document, each with its `property`, its `result` and whether it is `answered`. When one is unanswered, first evaluate, in the code under `source_root`, each confirmed property in `affected` and each one with an unanswered question:

- **One of them needs an answer** (see step 6) that no answered question gives: go to step 6 now. The other updates would be thrown away.
- **None does**, for example because the code was fixed: go on, and add `Withdrawn: <reason>` to the unanswered questions in the draft.

## 5. Update the items

Read only under `source_root`. For each item in `affected`:

- Correct what the code no longer shows, and set each `Evidence:` that `citations` calls `changed`, `gone` or `unknown` to the lines that show it now, also when the draft already names new ones. When the behavior is gone, add `Withdrawn: <reason>`.
- When everything in it is still right, its citations included, leave it as it is and record that you read it:

  ```bash
  python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py reread <run> <ID>...
  ```

  Never record an item you have not read against the code: nothing would report it again.

Also:

- For a change that step 2 found for this document, add new `B` items, and update the items it makes incomplete, such as the `Transitions:` of a state or the `Based on:` of a property, although they are not in `affected`. Bring `scope` and `coverage` up to date with them.
- Keep every ID. New items continue after the highest number, but use the IDs that an answered question gives to new behavior, for that behavior only.
- Read the `none` lines of `coverage` against the changed files, and correct them.
- Evaluate every property anew, and set its `Current code:`. Mark the code that breaks one with `Suspected bug:` on its `B` item. A confirmed property whose title, statement and `Based on:` stay as they are remains confirmed, also when its result got better; one that got worse goes to step 6.
- When you correct an item after you evaluated a property that rests on it, evaluate that property again, and record it again when you had recorded it. `check` notices a recorded property, but not one you edited. The same goes for an answer and the items it names.
- Any other decision is no longer confirmed when its item changed, or when it is an answer or an intent and the behavior it was about changed, although its own text is the same. This does not apply to the answer to a sync question. Set `Stamp: pending` on a `Decision:` or `Answer:`, and keep its text. Set a `Status:` back to `inferred` or `candidate`, remove its `By:`, `On:` and `Stamp:`, and add a `U` item that quotes what it said, asks whether it stands, and names the item in `Related:`. Do the same with a confirmed property when its `Based on:` has to change and it did not get worse.

## 6. A confirmed property that needs an answer

A confirmed property needs an answer when one of these holds:

- its `Current code:` got worse: it becomes `unknown` or `violated by <IDs>`, and the new list is not just a part of the old one;
- it would have to be withdrawn.

A change to `holds`, or to fewer violating items, needs none: name it in the report.

Evaluate the statement as it is in the document, also when an answer already says that it should change. Before you ask, read everything at the newer commit that could break the property, not only the first violation you find: an answer counts only for the result in the question, so a violation found later means asking again. The rest of step 5 can wait, since a run that is not finished is thrown away.

An answered question in `questions` with the same property and the same result gives the answer: act on it as in step 7. So does one whose result is `withdrawn`, whatever the property's new result is. Otherwise do not finish this run. Leave its directory, and prepare an ordinary one, at the old commit:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py prepare <scratchpad> <slug>
```

In its draft, and changing nothing else, leave each such property with exactly one open question. Keep an unanswered one with the same result, and add `Withdrawn: <reason>` to any other unanswered one, also for a property that needs no answer now. Where none is left, add a `U` item:

- its statement says what the code did at the old commit and what it does now, with the commits that changed it, and what each ID in the result that this document does not have stands for; for the result `withdrawn`, also which `Current code:` the property would have if it stays; then it asks whether the code is wrong or the property should change;
- the statement ends with this line of its own, with the property's new `Current code:` value, or `withdrawn`, and the first 12 characters of the old commit:

  ```markdown
  Sync question: <P-ID>, <result>, from <old commit>
  ```

- `Ask:` is the person in the property's `By:`, and `Related:` names the property.

When you changed something, run `check` and `finish` on this run. The document now waits for the answer. Go on with the next document.

## 7. Act on an answer

- **The code is wrong**: leave the property as it is, with its new `Current code:`. Draft an issue for the report: what the property says, what the code does with `path:line`, and the commits that changed it.
- **The property should change**: put the statement the answer records into the property, and the title when it records one, with the answer's `By:` and `On:`, and evaluate its `Current code:` anew. Only this answer allows a new title or statement. When the new statement does not hold either, do not ask again: name it in the report, with an issue draft as above.
- **The property should go**, recorded in a question whose result is `withdrawn`: add `Withdrawn: <reason>` to the property.

For the first two, also bring `Based on:` up to date when the property rests on other items now, for example because one was withdrawn or a new operation can break it: the answer upholds the property for the new code, so use the answer's `By:` and `On:`.

Leave the question and its answer as they are: they no longer count once the document has moved. Then stamp the properties this changed, and no others:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py stamp <run> <ID>...
```

## 8. Check, verify and save

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py check <run>
```

Exit 1 means `errors` is not empty. Fix the draft and check again until it exits 0. An item that is "neither edited nor recorded" still has to be read, as in step 5. A property that "needs an answer" goes to step 6: never edit it to make the error go away. A decision whose stamp is missing or does not match is treated as in step 5.

Then verify the items in `to_verify`, unless it is empty. Print the code they cite, which also saves it as `<run>/excerpts.txt`:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py excerpts <run> <ID>...
```

Launch one `spec-from-code:verifier` agent in the foreground. Its prompt holds `source_root`, the path of the draft, the IDs in `to_verify`, and the path `<run>/excerpts.txt`, not its text. Do not add what you expect it to find. Act on its reply, and verify once more what that changes, by the list in step 6 of `${CLAUDE_PLUGIN_ROOT}/skills/clarify/SKILL.md`; read that list before you act. When it changes the result of a confirmed property, step 6 here applies.

When `check` exits 0 again, save:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/spec_doc.py finish <run>
```

When it exits 2 because the document changed after `prepare`, prepare again and carry your changes over.

## 9. Report and ask

When all documents are done, report once, in the user's language:

1. For each document: its path, whether it moved to the new commit, was left because nothing affects it, or waits for an answer; what was changed, by ID, counting only what was saved; for one that waits, that its other affected items are not updated yet; the properties that got better; the questions that were withdrawn because they no longer matter; the items that had no independent check; any warning `finish` printed. Say that nothing is committed.
2. The issue drafts from step 7, which you do not file.
3. The possible new features from step 2, each with its files. Suggest `/spec-from-code:clarify <feature>` for one, and `/spec-from-code:map` for several.
4. The other files in `uncited`, the added ones first and grouped by directory, with the `count` when it is higher than the number of paths.
5. Each file in `map_outdated`, with the advice to run `/spec-from-code:map` again, and the files you did not read in step 2.

Then ask, in the same message:

- every sync question that is open, in full, with what the code did before and does now. Ask whether the code is wrong or the property should change, and for the second what it should say;
- every decision this run set to pending or back, each with the full text of its item, and whether it still stands.

When you asked something, end with how to go on: reply here, or run `/spec-from-code:clarify <slug>` later with the answers.

Record a reply with `/spec-from-code:clarify <slug>`, and then run this skill again for each document that was waiting. No reply about an item is not a yes: it stays open.
