# Document format

The documents `/spec-from-code:map`, `/spec-from-code:clarify` and `/spec-from-code:sync` write. `scripts/spec_doc.py check` enforces it. Paths are relative to the git top level.

Write section headings, titles and prose in the user's language. Keep section keys, field names and the fixed field values in the English given here, and dates as `YYYY-MM-DD`.

## Shape

````markdown
---
spec-from-code: feature
format: 1
commit: <full SHA>
feature: checkout
---

# Checkout

(A legend of a few lines in the user's language: what B, I, U and P mean, that keep / change / drop and confirmed / rejected are people's decisions, and that Stamp ties a decision to the text it was made on. Say that anyone may edit the file by hand, and that a hand-written answer or decision is confirmed on the next run of /spec-from-code:clarify.)

## Scope <!-- scope -->

What the feature covers, what it leaves out, and its entry points.

## Operations <!-- operations -->

### B-004: Charge the card

Charges the order's total and marks the order as paid.

- Actor: the checkout API, called by the buyer's browser
- Precondition: the order is `pending`
- Steps:
  1. Reads `orders.status`; no lock is taken, so another request can pass the same check here
  2. Calls the payment gateway, outside any transaction
  3. In one transaction, writes `orders.status = paid` and inserts into `payments`
- Failures: a gateway error leaves the order `pending`; an error in step 3 leaves a charge without a payment row
- Retries: none here; the browser may send the request again
- Concurrency: two requests can both reach step 2
- Evidence: `src/checkout/charge.ts:18-52`
- Suspected bug: two concurrent requests charge twice
````

- `prepare` writes the frontmatter. Do not change it. A document describes one commit, and only `/spec-from-code:sync` moves it to a newer one.
- A section is `## <heading> <!-- <key> -->`. Every key below appears exactly once; a section may be empty.
- An item is `### <ID>: <title>`, a statement, then its fields as `- <Name>: <value>`, one line each. Nothing but the numbered list of `Steps:` follows the first field. In the statement, do not start a line with `- Word:`, which reads as a field.

## Sections of a feature document

| Key | Holds |
|---|---|
| `scope` | Prose: what the feature covers and leaves out, and its entry points |
| `assumptions` | `B` items: the participants and how many there are, how they communicate, time, and the failures the code expects |
| `states` | `B` items, one per stored state, each with `Initial:` and `Transitions:` |
| `operations` | `B` items, one per operation, each with `Actor:`, `Precondition:`, `Steps:`, `Failures:`, `Retries:` and `Concurrency:` |
| `contracts` | `B` items visible from outside: screens, APIs, database schema, batches, integrations |
| `rules` | `B` items: calculations, permissions, and other behavior that fits nowhere above |
| `intent` | `I` items |
| `unknowns` | `U` items |
| `properties` | `P` items |
| `coverage` | One line per topic: `- <topic>: <IDs>` or `- <topic>: none (<where you looked>)` |

The coverage topics are `states`, `operations`, `transactions`, `failures`, `retries`, `concurrency`, `screens`, `apis`, `database`, `batches` and `integrations`, all required. A topic cannot name only withdrawn items: add the item that describes it now, or write `none`.

Except in `scope` and `coverage`, a section holds nothing but items, so that no fact goes without evidence.

## Items

IDs are the kind and at least three digits. New ones continue after the highest number of that kind.

| ID | Meaning | Required fields | Fields a person's decision adds |
|---|---|---|---|
| `B-001` | Current behavior | `Evidence:` | `Decision:` `keep`, `change` or `drop`; `Target:` (what it becomes) with `change` only; optionally `Reason:` |
| `I-001` | Inferred intent | `Evidence:`; `Status:` `inferred`, `confirmed` or `rejected` | `Status:` `confirmed` or `rejected` |
| `U-001` | Unknown or contradiction | `Ask:` a person, a role, or `unknown`; `Related:` IDs, or `none` | `Answer:` |
| `P-001` | Property that must hold | `Based on:` IDs; `Kind:`; `Tool:`; `Current code:` `holds`, `violated by <IDs>`, or `unknown`; `Status:` `candidate`, `confirmed` or `rejected` | `Status:` `confirmed` or `rejected` |

- **`Evidence:`** is `` `path:12-20` `` or `` `path:12` ``, one citation per line; repeat the field for more. For an `I` item it can also be a commit's SHA in backticks. Submodules and symlinks cannot be cited.
- **`Searched:`** (`B` and `I`, optional): a claim that something is absent cites the code where it would be, and names here the patterns and the files or directories searched, as `` `retry`, `attempt` in `src/checkout`, `src/jobs` ``: each pattern and path in backticks, `, ` between them, one ` in `, paths from the git top level, `.` for the whole repository, and nothing else. `sync` reads such an item again only when something in those paths changed. Any other text is valid too, but then every change in the source counts.
- **`Steps:`** has no value on its own line. Each step says what it reads and writes, and marks transaction and lock boundaries and the points where another actor can intervene.
- **`Suspected bug:`** (`B`, optional) says why the behavior looks wrong. Record the behavior itself as it is.
- **`Based on:`** lists every item the property rests on, including the operations that could break it and the answered `U` items it takes facts from.
- **`Tool:`** names what suits the **`Kind:`**. Use the one below unless the project already has another that does the same job; `check` does not compare the two:

| `Kind:` | `Tool:` |
|---|---|
| `state-ordering` | Quint |
| `calculation` | property-based testing |
| `data-permission` | database constraints or authorization tests |
| `coding-rule` | a lint rule |

- **`Withdrawn: <reason>`** retires an item. Once an item is in the saved document, never delete or renumber it. An item that is new in the current draft can simply be removed.

## Decisions

A decision is a `Decision:`, an `Answer:`, or a `Status:` of `confirmed` or `rejected`. Only a person makes one. It needs:

- `By:` the person who decided, not the one recording it;
- `On:` the date;
- `Stamp:` written by `spec_doc.py stamp`, never by hand. It is a digest of the decision and the item's text, so `check` fails when either changes. Only `Tool:`, `Current code:` and `Related:` can change without a new confirmation.

`Stamp: pending` keeps a `Decision:` or `Answer:` that somebody typed and nobody has confirmed. What was typed may be incomplete then, such as `change` without `Target:` or no `By:` and `On:`, and the item counts as undecided. A `Status:` cannot be pending.

A fact that only a person knows stays in the answered `U` item. Do not copy it into a `B` item, which needs code to cite.

### Sync questions

When newer code makes a confirmed property worse, `/spec-from-code:sync` leaves the document at its commit and adds a `U` item that asks whether the code is wrong or the property should change. Its statement has this line of its own:

```markdown
Sync question: P-003, violated by B-004, from 0123456789ab
```

It names the property, its new `Current code:` value, or `withdrawn`, and the first 12 characters of the document's commit. The value can name items the document does not have yet: a new item never takes such an ID, unless it is the behavior the question gives it to. An answer counts only for that result and that commit, so never change the line: withdraw the item and add a new one.

## map.md

The frontmatter has `spec-from-code: map` and no `feature:`. It has a title, a legend, and the single section `features`, whose items are `### <slug>: <feature name>`, with an optional statement and these fields:

- `Status:` `present`, or `removed` when the feature is gone from the code
- `Reason:` why it has this place in the order, or why it was removed
- `Entry:` for a present feature, one per entry point: `screen`, `api`, `batch` or `integration`, a name, and a citation, such as ``api POST /orders `src/routes/orders.ts:12` ``
- `Order:` for a present feature: a number from 1, the first to specify, used once

A slug is lowercase words of `a-z0-9` joined by hyphens, and never `map` or `readme`.
