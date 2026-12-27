import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from helpers import git, output, read, run, script, write

sys.path.insert(0, script("scripts"))

import spec_doc  # noqa: E402

SPEC_DOC = script("scripts", "spec_doc.py")
TOPICS = ("states", "operations", "transactions", "failures", "retries", "concurrency",
          "screens", "apis", "database", "batches", "integrations")
CODE = "".join("line %d\n" % n for n in range(1, 21))

FEATURE = """
# Checkout

B is behavior.

## Scope <!-- scope -->

- Covers: the charge.

## 前提 <!-- assumptions -->

## States <!-- states -->

### B-001: Order status

Holds `pending` or `paid`.

- Initial: pending
- Transitions: pending to paid
- Evidence: `src/a.ts:1-3`

## Operations <!-- operations -->

### B-002: Charge

Charges the card.

```
## not a heading
- Evidence: not a field
```

- Actor: buyer
- Precondition: pending
- Steps:
  1. Reads the status
  2. Writes the status
- Failures: stays pending
- Retries: none
- Concurrency: two requests can interleave
- Evidence: `src/a.ts:4`
- Evidence: `src/a.ts:5-6`
- Suspected bug: charges twice

## Contracts <!-- contracts -->

## Rules <!-- rules -->

## Intent <!-- intent -->

### I-001: One charge

Meant to charge once.

- Evidence: `src/a.ts:7`
- Status: inferred

## Unknowns <!-- unknowns -->

### U-001: Gateway

Does the gateway deduplicate?

- Ask: unknown
- Related: B-002

## Properties <!-- properties -->

### P-001: Charged at most once

An order is charged at most once.

- Based on: B-002, U-001
- Kind: state-ordering
- Tool: Quint
- Current code: violated by B-002
- Status: candidate

## Coverage <!-- coverage -->

- states: B-001
- operations: B-002
""" + "".join("- %s: none (src/)\n" % t for t in TOPICS[2:])

MAP = """
# Features

A legend.

## Features <!-- features -->

### checkout: Checkout

- Status: present
- Reason: money
- Entry: api GET|POST /orders `src/a.ts:2`
- Order: 1

### login: Login

- Status: present
- Reason: others need it
- Entry: screen Login form `src/a.ts:9`
- Order: 2
"""


GIT_VERSION = tuple(int(n) for n in re.findall(r"\d+", git(".", "version"))[:2])


class SpecDocTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.repo = os.path.join(self.tmp, "repo")
        self.scratch = os.path.join(self.tmp, "scratch")
        os.makedirs(self.repo)
        os.makedirs(self.scratch)
        git(self.repo, "init", "-q")
        self.write("src/a.ts", CODE)
        self.commit("init")

    def path(self, rel):
        return os.path.join(self.repo, *rel.split("/"))

    def write(self, rel, content):
        write(self.path(rel), content)

    def commit(self, message="change"):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", message)
        return git(self.repo, "rev-parse", "HEAD")

    def call(self, *args, code=0, cwd=None):
        result = run(SPEC_DOC, *args, cwd=cwd or self.repo)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return output(result) if code != 2 else result.stderr

    def prepare(self, slug="checkout", *args, **kwargs):
        return self.call("prepare", self.scratch, slug, *args, **kwargs)

    def edit(self, prepared, *replacements):
        text = read(prepared["draft"])
        for old, new in replacements:
            self.assertIn(old, text)
            text = text.replace(old, new, 1)
        write(prepared["draft"], text)

    def fill(self, prepared, *replacements):
        head = re.match(r"---\n.*?\n---\n", read(prepared["draft"]), re.S).group(0)
        write(prepared["draft"], head + (MAP if prepared["kind"] == "map" else FEATURE))
        self.edit(prepared, *replacements)

    def draft(self, *replacements, slug="checkout"):
        prepared = self.prepare(slug)
        self.fill(prepared, *replacements)
        return prepared

    def saved(self, *replacements, slug="checkout"):
        prepared = self.draft(*replacements, slug=slug)
        self.call("finish", prepared["run"])
        return prepared

    def errors(self, *replacements, slug="checkout"):
        prepared = self.draft(*replacements, slug=slug)
        return self.check_errors(prepared)

    def check_errors(self, prepared):
        result = run(SPEC_DOC, "check", prepared["run"], cwd=self.repo)
        self.assertIn(result.returncode, (0, 1), result.stderr)
        errors = output(result)["errors"]
        self.assertEqual(result.returncode, 1 if errors else 0)
        return [e["message"] for e in errors]

    def assertError(self, pattern, *replacements, slug="checkout"):
        messages = self.errors(*replacements, slug=slug)
        self.assertTrue(any(re.search(pattern, m) for m in messages), messages)

    def test_valid_documents(self):
        for slug in ("checkout", "map"):
            with self.subTest(slug=slug):
                self.assertEqual(self.errors(slug=slug), [])

    def test_a_line_that_starts_with_inline_code_is_not_a_fence(self):
        self.assertEqual(self.errors(("Charges the card.", "```x``` charges the card.")), [])

    def test_new_skeleton_is_not_a_finished_document(self):
        prepared = self.prepare()
        self.assertTrue(read(prepared["draft"]).startswith(
            "---\nspec-from-code: feature\nformat: 1\ncommit: %s\nfeature: checkout\n---\n"
            % prepared["commit"]))
        messages = self.check_errors(prepared)
        self.assertIn("the document has no `# ` title", messages)
        self.assertEqual([m for m in messages if "section" in m], [])

    def test_errors_in_a_feature_document(self):
        cases = {
            "section contracts is missing": ("## Contracts <!-- contracts -->\n", ""),
            "unknown section extra": ("## Contracts", "## X <!-- extra -->\n\n## Contracts"),
            "without its <!-- key -->": (" <!-- contracts -->", ""),
            "section rules appears twice": ("<!-- contracts -->", "<!-- rules -->"),
            "I-001 does not belong in section contracts":
                ("<!-- contracts -->\n", "<!-- contracts -->\n\n### I-001: x\n"),
            "U-009 does not belong in section contracts":
                ("<!-- contracts -->\n", "<!-- contracts -->\n\n### U-009: x\n"),
            "text outside an item in section contracts":
                ("<!-- contracts -->\n", "<!-- contracts -->\n\nA fact.\n"),
            "text after the fields": ("- Transitions: pending to paid\n",
                                      "- Transitions: pending to paid\nMore.\n"),
            "item heading is not": ("### B-001: Order status", "### Order status"),
            "B-001 has no Evidence:": ("- Evidence: `src/a.ts:1-3`\n", ""),
            "I-001 has no Evidence:": ("- Evidence: `src/a.ts:7`\n", ""),
            "I-001 has no Status:": ("- Status: inferred\n", ""),
            "U-001 has no Ask:": ("- Ask: unknown\n", ""),
            "U-001 has no Related:": ("- Related: B-002\n", ""),
            "P-001 has no Based on:": ("- Based on: B-002, U-001\n", ""),
            "P-001 has no Kind:": ("- Kind: state-ordering\n", ""),
            "P-001 has no Tool:": ("- Tool: Quint\n", ""),
            "P-001 has no Current code:": ("- Current code: violated by B-002\n", ""),
            "P-001 has no Status:": ("- Status: candidate\n", ""),
            "B-001 has no Initial:": ("- Initial: pending\n", ""),
            "B-002 has no Steps:":
                ("- Steps:\n  1. Reads the status\n  2. Writes the status\n", ""),
            "Steps: takes an indented numbered list":
                ("  1. Reads the status\n  2. Writes the status\n", ""),
            "B-001 has no statement": ("Holds `pending` or `paid`.\n", ""),
            "unknown field Notes:": ("- Initial: pending\n", "- Initial: pending\n- Notes: x\n"),
            "Initial: appears twice": ("- Initial: pending\n", "- Initial: a\n- Initial: b\n"),
            "Retries: is empty": ("- Retries: none", "- Retries:"),
            "B-001 is used twice": ("### B-002", "### B-001"),
            "Related: names B-009": ("- Related: B-002", "- Related: B-009"),
            "Related: must be": ("- Related: B-002", "- Related: the charge"),
            "Based on: names B-009": ("- Based on: B-002, U-001", "- Based on: B-002, B-009"),
            "Current code: names B-009": ("violated by B-002", "violated by B-009"),
            "Based on: must be": ("- Based on: B-002, U-001", "- Based on: nothing"),
            "Current code: must be": ("- Current code: violated by B-002", "- Current code: bad"),
            "Kind: must be": ("- Kind: state-ordering", "- Kind: other"),
            "Decision: must be": ("- Suspected bug: charges twice", "- Decision: maybe"),
            "Status: must be candidate": ("- Status: candidate", "- Status: holds"),
            "Status: must be inferred": ("- Status: inferred", "- Status: maybe"),
            "coverage topic retries is missing": ("- retries: none (src/)\n", ""),
            "unknown coverage topic x": ("- retries: none (src/)\n",
                                         "- retries: none (src/)\n- x: none (src/)\n"),
            "coverage of states names B-009": ("- states: B-001", "- states: B-009"),
            "coverage of states must be IDs": ("- states: B-001", "- states: none"),
            "has no legend": ("B is behavior.\n", ""),
            "a code fence is not closed": ("- Evidence: not a field\n```", "- Evidence: x"),
        }
        for pattern, replacement in cases.items():
            with self.subTest(pattern=pattern):
                self.assertError(re.escape(pattern), replacement)

    def test_errors_in_a_map(self):
        cases = {
            "is not a usable slug": ("### login:", "### Log_In:"),
            "map is not a usable slug": ("### login:", "### map:"),
            "Order: 1 is used twice": ("- Order: 2", "- Order: 1"),
            "Order: must be a number": ("- Order: 2", "- Order: 0"),
            "login has no Reason:": ("- Reason: others need it\n", ""),
            "login has no Entry:": ("- Entry: screen Login form `src/a.ts:9`\n", ""),
            "login has no Order:": ("- Order: 2\n", ""),
            "Entry: is not": ("- Entry: screen Login form", "- Entry: page Login form"),
            "a removed feature has no Entry:": ("- Status: present", "- Status: removed"),
            "Status: must be present or removed": ("- Status: present", "- Status: gone"),
        }
        for pattern, replacement in cases.items():
            with self.subTest(pattern=pattern):
                self.assertError(re.escape(pattern), replacement, slug="map")

    def test_a_map_can_list_batches_and_integrations(self):
        for kind in ("batch", "integration"):
            with self.subTest(kind=kind):
                self.assertEqual(self.errors(("- Entry: screen Login", "- Entry: %s Login" % kind),
                                             slug="map"), [])

    def test_an_error_names_its_line_and_the_draft_stays_as_it_is(self):
        prepared = self.draft(("- Retries: none", "- Retries:"))
        text = read(prepared["draft"])
        error = self.call("check", prepared["run"], code=1)["errors"][0]
        self.assertEqual(read(prepared["draft"]), text)
        lines = text.split("\n")
        self.assertEqual((lines[error["line"] - 1], error["id"]), ("- Retries:", "B-002"))

    def test_the_frontmatter_must_stay(self):
        head = git(self.repo, "rev-parse", "HEAD")
        for replacement in ((head, "0" * 40), ("format: 1", "format: 2"),
                            ("feature: checkout", "feature: other")):
            with self.subTest(replacement=replacement):
                self.assertError("frontmatter .* must be", replacement)

    def test_citations_that_cannot_be_checked_out(self):
        os.symlink("a.ts", self.path("src/link.ts"))
        sub = os.path.join(self.tmp, "sub")
        os.makedirs(sub)
        git(sub, "init", "-q")
        write(os.path.join(sub, "s.ts"), "x\n")
        git(sub, "add", "-A")
        git(sub, "commit", "-q", "-m", "sub")
        git(self.repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", sub, "lib")
        self.commit()
        cases = {
            "has 20 lines, so 20-21": "src/a.ts:20-21",
            "has 20 lines, so 5-4": "src/a.ts:5-4",
            "has 20 lines, so 0-0": "src/a.ts:0",
            "is not a file at commit": "src/missing.ts:1",
            "src is not a file": "src:1",
            "behind a symlink": "src/link.ts:1",
            "in a submodule": "lib/s.ts:1",
        }
        for pattern, citation in cases.items():
            with self.subTest(citation=citation):
                self.assertError(pattern, ("`src/a.ts:1-3`", "`%s`" % citation))
        self.assertError("in backticks", ("`src/a.ts:1-3`", "src/a.ts:1-3"))
        self.assertEqual(self.errors(("`src/a.ts:1-3`", "`src/a.ts:20`")), [])

    def test_only_intent_can_cite_a_commit_and_only_from_the_history(self):
        older = git(self.repo, "rev-parse", "HEAD")
        head = self.commit()
        self.assertEqual(self.errors(("`src/a.ts:7`", "`%s`" % older)), [])
        git(self.repo, "switch", "-q", "-c", "side")
        side = self.commit("side")
        git(self.repo, "switch", "-q", "main")
        self.assertEqual(self.errors(("`src/a.ts:7`", "`%s`" % head[:10])), [])
        self.assertError("is not in the history", ("`src/a.ts:7`", "`%s`" % side))
        self.assertError("does not exist", ("`src/a.ts:7`", "`%s`" % ("0" * 40)))
        self.assertError("in backticks", ("`src/a.ts:1-3`", "`%s`" % head))

    def test_ids_in_the_saved_or_committed_document_must_stay(self):
        self.saved()
        gone = ("### U-001: Gateway\n\nDoes the gateway deduplicate?\n\n- Ask: unknown\n"
                "- Related: B-002\n", "")
        prepared = self.prepare()
        self.edit(prepared, gone, ("B-002, U-001", "B-002"))
        self.assertTrue(any("U-001 is in the document" in m for m in self.check_errors(prepared)))

        self.commit()
        path = self.path("docs/specs/checkout.md")
        write(path, read(path).replace(*gone).replace("B-002, U-001", "B-002"))
        self.assertTrue(any("U-001 is in the committed document" in m
                            for m in self.check_errors(self.prepare())))

    def test_map_slugs_must_stay_and_a_removed_feature_needs_no_entry(self):
        self.saved(slug="map")
        prepared = self.prepare("map")
        body = ("- Status: present\n- Reason: others need it\n"
                "- Entry: screen Login form `src/a.ts:9`\n- Order: 2\n")
        self.edit(prepared, ("### login: Login\n\n" + body, ""))
        self.assertTrue(any("login is in the document" in m for m in self.check_errors(prepared)))
        prepared = self.prepare("map")
        self.edit(prepared, (body, "- Status: removed\n- Reason: deleted\n"))
        self.assertEqual(self.check_errors(prepared), [])

    def test_an_item_new_in_the_draft_can_be_removed(self):
        self.saved()
        prepared = self.prepare()
        text = read(prepared["draft"])
        new = ("## Rules <!-- rules -->\n",
               "## Rules <!-- rules -->\n\n### B-003: x\n\nx\n\n- Evidence: `src/a.ts:1`\n")
        self.edit(prepared, new)
        self.assertEqual(self.call("check", prepared["run"])["changed_items"], ["B-003"])
        write(prepared["draft"], text)
        self.assertEqual(self.check_errors(prepared), [])

    def test_changed_items_ignore_decisions(self):
        self.saved()
        prepared = self.prepare()
        self.edit(prepared,
                  ("- Evidence: `src/a.ts:1-3`\n",
                   "- Evidence: `src/a.ts:1-3`\n- Decision: keep\n- By: Ann\n- On: 2026-01-02\n"),
                  ("Meant to charge once.", "Meant to charge only once."),
                  ("- Tool: Quint", "- Tool: Quint or TLA+"))
        self.call("stamp", prepared["run"], "B-001")
        result = self.call("check", prepared["run"])
        self.assertEqual((result["changed_items"], result["stamped"]), (["I-001"], ["B-001"]))

    def decide(self, *replacements):
        return self.draft(
            ("- Status: candidate", "- Status: confirmed\n- By: Ann\n- On: 2026-01-02"),
            *replacements)

    def test_a_decision_needs_a_stamp(self):
        prepared = self.decide()
        self.assertEqual(self.check_errors(prepared), ["Status: confirmed without Stamp:"])
        self.call("stamp", prepared["run"], "P-001")
        self.assertEqual(self.check_errors(prepared), [])

    def test_each_kind_of_decision_settles_its_item(self):
        self.saved()
        bug, inferred = "- Suspected bug: charges twice", "- Status: inferred"
        for ident, old, new, undecided in (
                ("B-002", bug, "- Decision: keep", "undecided_behavior"),
                ("B-002", bug, "- Decision: drop", "undecided_behavior"),
                ("B-002", bug, "- Decision: change\n- Target: charge once", "undecided_behavior"),
                ("I-001", inferred, "- Status: confirmed", "undecided_intent"),
                ("I-001", inferred, "- Status: rejected", "undecided_intent"),
                ("P-001", "- Status: candidate", "- Status: rejected", "candidate_properties")):
            with self.subTest(ident=ident, decision=new):
                prepared = self.prepare()
                self.edit(prepared, (old, new + "\n- By: Ann\n- On: 2026-01-02"))
                self.call("stamp", prepared["run"], ident)
                result = self.call("check", prepared["run"])
                self.assertEqual(result["stamped"], [ident])
                self.assertNotIn(ident, result["open"][undecided])

    def test_a_decision_needs_a_person_and_a_date(self):
        self.assertError("confirmed without By:, On:, Stamp:",
                         ("- Status: candidate", "- Status: confirmed"))
        self.assertError("On: must be a date",
                         ("- Status: candidate", "- Status: confirmed\n- On: 2026-02-30"))
        self.assertError("By: without a decision",
                         ("- Status: candidate", "- Status: candidate\n- By: Ann"))
        self.assertError("Target: without a decision",
                         ("- Suspected bug: charges twice", "- Target: charge once"))
        prepared = self.draft(("- Status: candidate", "- Status: confirmed\n- By: Ann"))
        self.assertIn("P-001 has no decision", self.call("stamp", prepared["run"], "P-001", code=2))
        self.edit(prepared, ("- By: Ann", "- On: 2026-01-02"))
        self.assertIn("P-001 has no decision", self.call("stamp", prepared["run"], "P-001", code=2))
        self.edit(prepared, ("- Status: confirmed", "- Status: candidate\n- By: Ann"))
        self.assertIn("P-001 has no decision", self.call("stamp", prepared["run"], "P-001", code=2))

    def test_changing_the_text_of_a_decision_breaks_its_stamp(self):
        changes = {
            "statement": ("charged at most once.", "charged at least once."),
            "title": ("P-001: Charged at most once", "P-001: Charged once"),
            "basis": ("- Based on: B-002, U-001", "- Based on: B-002"),
            "date": ("- On: 2026-01-02", "- On: 2026-01-03"),
            "person": ("- By: Ann", "- By: Bob"),
            "status": ("- Status: confirmed", "- Status: rejected"),
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                prepared = self.decide()
                self.call("stamp", prepared["run"], "P-001")
                self.edit(prepared, change)
                self.assertEqual(self.check_errors(prepared),
                                 ["the text changed after the decision was stamped"])
                self.call("stamp", prepared["run"], "P-001")
                self.assertEqual(self.check_errors(prepared), [])

    def test_changing_a_step_or_what_was_decided_breaks_the_stamp(self):
        for change in (("  2. Writes the status", "  2. Writes nothing"),
                       ("- Target: charge once", "- Target: refund"),
                       ("- Reason: complaints", "- Reason: none given"),
                       ("- Answer: no", "- Answer: yes")):
            with self.subTest(change=change):
                by = "\n- By: Ann\n- On: 2026-01-02"
                prepared = self.draft(
                    ("- Suspected bug: charges twice", "- Decision: change\n- Target: charge once\n"
                                                       "- Reason: complaints" + by),
                    ("- Related: B-002", "- Related: B-002\n- Answer: no" + by))
                self.call("stamp", prepared["run"], "B-002", "U-001")
                self.assertEqual(self.check_errors(prepared), [])
                self.edit(prepared, change)
                self.assertEqual(self.check_errors(prepared),
                                 ["the text changed after the decision was stamped"])

    def test_line_endings_and_surrounding_spaces_do_not_break_a_stamp(self):
        prepared = self.decide(("at most once.\n\n- Based", "at most once.\nAlways.\n\n- Based"))
        self.call("stamp", prepared["run"], "P-001")
        text = read(prepared["draft"]).replace("- By: Ann", "- By: Ann  ")
        text = text.replace("Always.", "  Always.  ")
        write(prepared["draft"], text.replace("\n", "\r\n"))
        self.assertEqual(self.check_errors(prepared), [])

    def test_tool_current_code_and_related_do_not_break_a_stamp(self):
        prepared = self.decide(("- Related: B-002",
                                "- Related: B-002\n- Answer: no\n- By: Ann\n- On: 2026-01-02"))
        self.call("stamp", prepared["run"], "P-001", "U-001")
        self.edit(prepared, ("- Tool: Quint", "- Tool: TLA+"),
                  ("- Current code: violated by B-002", "- Current code: unknown"),
                  ("- Related: B-002", "- Related: B-001, B-002"))
        self.assertEqual(self.check_errors(prepared), [])

    def test_withdrawing_a_decided_item_does_not_break_its_stamp(self):
        prepared = self.decide()
        self.call("stamp", prepared["run"], "P-001")
        self.edit(prepared, ("- Status: confirmed", "- Withdrawn: merged\n- Status: confirmed"))
        self.assertEqual(self.check_errors(prepared), [])

    def test_a_malformed_draft_is_reported_not_a_crash(self):
        prepared = self.prepare()
        for text in ("", "---", "---\nfeature", "## \n### \n- \n", "```\n", "\0\r\n- A:",
                     "## X <!-- operations -->\n### B-001: x\n- Steps:\n  1.\n- Steps: x"):
            with self.subTest(text=text):
                write(prepared["draft"], text)
                self.assertNotEqual(self.check_errors(prepared), [])

    def test_pending_keeps_typed_text_and_counts_as_undecided(self):
        prepared = self.draft(
            ("- Related: B-002", "- Related: B-002\n- Answer: yes, by key\n- Stamp: pending"))
        result = self.call("check", prepared["run"])
        self.assertEqual([q["id"] for q in result["open"]["unanswered"]], ["U-001"])
        self.assertEqual(result["open"]["pending"], ["U-001"])
        prepared = self.draft(("- Suspected bug: charges twice", "- Decision: keep\n- Stamp: pending"))
        opened = self.call("check", prepared["run"])["open"]
        self.assertEqual((opened["undecided_behavior"], opened["pending"]),
                         (["B-001", "B-002"], ["B-002"]))
        self.assertError("Status: cannot be pending",
                         ("- Status: candidate", "- Status: confirmed\n- Stamp: pending"))

    def test_pending_keeps_an_incomplete_decision_until_it_is_stamped(self):
        bug = "- Suspected bug: charges twice"
        for typed, error in (("- Decision: change", "Target: goes with"),
                             ("- Decision: fix later", "Decision: must be keep or change or drop"),
                             ("- Decision: keep\n- Target: x", "Target: goes with"),
                             ("- Decision: keep\n- By: Ann\n- On: last week",
                              "On: must be a date")):
            with self.subTest(typed=typed):
                self.assertError(error, (bug, typed))
                prepared = self.draft((bug, typed + "\n- Stamp: pending"))
                self.assertEqual(self.check_errors(prepared), [])
        prepared = self.draft((bug, "- Decision: change\n- By: Ann\n- On: 2026-01-02\n"
                                    "- Stamp: pending"))
        self.call("stamp", prepared["run"], "B-002")
        self.assertEqual(self.check_errors(prepared),
                         ["Target: goes with Decision: change, and only with it"])

    def test_target_goes_with_change(self):
        decided = "- By: Ann\n- On: 2026-01-02\n"
        evidence = "- Evidence: `src/a.ts:1-3`\n"
        self.assertError("Target: goes with",
                         (evidence, evidence + "- Decision: change\n" + decided))
        self.assertError("Target: goes with",
                         (evidence, evidence + "- Decision: keep\n- Target: x\n" + decided))

    def test_a_confirmed_property_cannot_rest_on_a_withdrawn_item(self):
        withdrawn = (("- Suspected bug: charges twice", "- Withdrawn: misread"),
                     ("- operations: B-002", "- operations: none (src/)"))
        prepared = self.decide(*withdrawn)
        self.call("stamp", prepared["run"], "P-001")
        self.assertEqual(self.check_errors(prepared), ["confirmed, but based on withdrawn B-002"])
        self.assertEqual(self.errors(*withdrawn), [])

    def test_coverage_cannot_rest_on_withdrawn_items_only(self):
        withdrawn = ("- Suspected bug: charges twice", "- Withdrawn: misread")
        self.assertEqual(self.errors(withdrawn),
                         ["coverage of operations names only withdrawn items"])
        self.assertEqual(self.errors(withdrawn, ("- operations: B-002",
                                                 "- operations: B-001, B-002")), [])

    def test_a_decision_that_lost_its_stamp_is_named(self):
        answer = "\n- Answer: no\n- By: Ann\n- On: 2026-01-02"
        prepared = self.draft(("- Related: B-002", "- Related: B-002" + answer))
        self.call("stamp", prepared["run"], "U-001")
        self.call("finish", prepared["run"])
        saved = read(self.path("docs/specs/checkout.md"))
        stamp = re.search(r"\n- Stamp: \w+", saved).group(0)
        for name, change, expected in (("kept", ("", ""), []),
                                       ("dropped", (answer + stamp, ""), ["U-001"]),
                                       ("pending", (stamp, "\n- Stamp: pending"), ["U-001"])):
            with self.subTest(name=name):
                prepared = self.prepare()
                self.edit(prepared, change)
                result = self.call("check", prepared["run"])
                self.assertEqual(result["lost_decisions"], expected)
                finished = run(SPEC_DOC, "finish", prepared["run"], cwd=self.repo)
                self.assertEqual("no longer stamped" in finished.stderr, bool(expected))
                self.assertEqual("U-001" in finished.stderr, bool(expected))
                self.write("docs/specs/checkout.md", saved)
        prepared = self.prepare()
        text = read(prepared["draft"])
        item = re.search(r"### U-001.*?(?=## Properties)", text, re.S).group(0)
        self.edit(prepared, (item, ""), ("B-002, U-001", "B-002"))
        result = self.call("check", prepared["run"], code=1)
        self.assertEqual(result["lost_decisions"], ["U-001"])
        self.assertEqual([e["message"][:24] for e in result["errors"]], ["U-001 is in the document"])

    def test_stamp_changes_only_the_stamp_lines(self):
        prepared = self.decide()
        text = read(prepared["draft"]).replace("\n", "\r\n")
        write(prepared["draft"], text)
        self.call("stamp", prepared["run"], "P-001")
        after = read(prepared["draft"])
        self.assertEqual(re.sub(r"- Stamp: [0-9a-f]{12}\r\n", "", after), text)
        self.assertNotEqual(after, text)
        self.assertEqual(self.check_errors(prepared), [])

    def test_open_items(self):
        prepared = self.decide(
            ("## Properties", "### U-002: Refund\n\nWho refunds?\n\n- Ask: Bob\n- Related: none\n\n"
                              "## Properties"))
        self.call("stamp", prepared["run"], "P-001")
        self.assertEqual(self.call("check", prepared["run"])["open"], {
            "unanswered": [{"id": "U-001", "ask": "unknown", "blocks": ["B-002", "P-001"]},
                           {"id": "U-002", "ask": "Bob", "blocks": []}],
            "pending": [],
            "undecided_behavior": ["B-001", "B-002"],
            "suspected_bugs": ["B-002"],
            "undecided_intent": ["I-001"],
            "candidate_properties": [],
            "confirmed_on_open_unknowns": [{"id": "P-001", "unknowns": ["U-001"]}],
        })

    def test_a_confirmed_property_rests_on_unknowns_directly_or_through_their_items(self):
        answered = ("- Related: B-002",
                    "- Related: B-002\n- Answer: no\n- By: Ann\n- On: 2026-01-02")
        resting = [{"id": "P-001", "unknowns": ["U-001"]}]
        for basis, answer, expected in (("B-001, U-001", None, resting), ("B-002", None, resting),
                                        ("B-001", None, []), ("B-002, U-001", answered, [])):
            with self.subTest(basis=basis, answered=bool(answer)):
                prepared = self.decide(("- Based on: B-002, U-001", "- Based on: " + basis),
                                       *([answer] if answer else []))
                self.call("stamp", prepared["run"], "P-001", *(["U-001"] if answer else []))
                opened = self.call("check", prepared["run"])["open"]
                self.assertEqual(opened["confirmed_on_open_unknowns"], expected)

    def test_find_lists_documents_and_features(self):
        self.saved(slug="map")
        self.saved()
        found = self.call("find", cwd=self.path("src"))
        self.assertEqual(found["directories"], ["docs/specs"])
        head = git(self.repo, "rev-parse", "HEAD")
        self.assertEqual([(d["kind"], d["slug"], d["title"], d["commit"])
                          for d in found["documents"]],
                         [("feature", "checkout", "Checkout", head),
                          ("map", None, "Features", head)])
        self.assertEqual([(f["slug"], f["document"]) for f in found["features"]],
                         [("checkout", "docs/specs/checkout.md"), ("login", None)])

    def test_find_offers_other_spec_directories(self):
        self.write("specs/001/plan.md", "# x\n")
        self.write("docs/specs/old.md", "# x\n")
        self.write("spec/a_spec.rb", "x\n")
        found = self.call("find")
        self.assertEqual((found["directories"], found["default_has_markdown"],
                          found["candidates"]), ([], True, ["specs"]))

    def test_documents_in_a_nested_worktree_are_not_found(self):
        self.saved()
        self.commit()
        git(self.repo, "rm", "-q", "docs/specs/checkout.md")
        git(self.repo, "worktree", "add", "-q", self.path(".claude/worktrees/x"), "HEAD")
        self.commit("remove")
        self.assertTrue(os.path.exists(
            self.path(".claude/worktrees/x/docs/specs/checkout.md")))
        self.assertEqual(self.call("find")["documents"], [])

    def test_several_directories_need_dir(self):
        for name in ("a", "b"):
            self.fill_in("packages/%s/specs" % name)
        self.assertIn("packages/a/specs, packages/b/specs", self.prepare(code=2))
        self.assertEqual(self.prepare("login", "--dir", "packages/b/specs")["document"],
                         "packages/b/specs/login.md")

    def test_an_existing_directory_is_reused(self):
        self.fill_in("design/specs")
        self.assertEqual(self.prepare("login")["document"], "design/specs/login.md")

    def fill_in(self, directory):
        prepared = self.prepare("checkout", "--dir", directory)
        self.fill(prepared)
        self.call("finish", prepared["run"])

    def test_prepare_refuses(self):
        self.write("docs/specs/checkout.md", "# Somebody else's\n")
        self.assertIn("not a feature document", self.prepare(code=2))
        self.assertIn("outside the repository", self.prepare("login", "--dir", "..", code=2))
        for slug in ("readme", "Check Out", "../x", "a--b"):
            with self.subTest(slug=slug):
                self.assertIn("not a usable slug", self.prepare(slug, code=2))

    def test_prepare_refuses_another_format(self):
        self.saved()
        path = self.path("docs/specs/checkout.md")
        write(path, read(path).replace("format: 1", "format: 2"))
        self.assertIn("format 2", self.prepare(code=2))

    def test_needs_a_repository_with_a_commit(self):
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        self.assertIn("not a git repository", self.call("find", cwd=outside, code=2))
        git(outside, "init", "-q")
        self.assertIn("no commit yet", self.call("find", cwd=outside, code=2))

    def test_another_encoding_does_not_hide_the_other_documents(self):
        self.saved()
        path = self.path("docs/specs/checkout.md")
        self.write("docs/specs/login.md", read(path).replace("Checkout", "在庫").encode("cp932"))
        found = self.call("find")["documents"]
        self.assertEqual(found[0]["slug"], "checkout")
        self.assertIn("is not UTF-8", found[1]["error"])

    def test_a_byte_order_mark_does_not_hide_a_document(self):
        self.saved()
        path = self.path("docs/specs/checkout.md")
        write(path, "\ufeff" + read(path))
        self.assertEqual(self.call("find")["documents"][0]["slug"], "checkout")
        prepared = self.prepare()
        self.assertFalse(prepared["new"])
        self.assertEqual(self.check_errors(prepared), [])

    def test_a_renamed_document_does_not_get_a_second_one(self):
        self.saved()
        os.rename(self.path("docs/specs/checkout.md"), self.path("docs/specs/payment.md"))
        self.assertIn("docs/specs/payment.md already holds the feature checkout",
                      self.prepare(code=2))
        self.assertTrue(self.prepare("login")["new"])
        shutil.copy(self.path("docs/specs/payment.md"), self.path("docs/specs/checkout.md"))
        self.assertIn("docs/specs/checkout.md and docs/specs/payment.md both hold",
                      self.prepare(code=2))

    def with_origin(self):
        origin = os.path.join(self.tmp, "origin.git")
        git(self.tmp, "clone", "-q", "--bare", self.repo, origin)
        git(self.repo, "remote", "add", "origin", origin)
        git(self.repo, "fetch", "-q", "origin")
        return git(self.repo, "rev-parse", "HEAD")

    def test_a_branch_that_only_adds_documents_records_the_merge_base(self):
        base = self.with_origin()
        git(self.repo, "switch", "-q", "-c", "docs")
        self.saved(slug="map")
        self.commit()
        prepared = self.prepare()
        self.assertEqual((prepared["commit"], prepared["source_root"]), (base, self.repo))

    def test_a_branch_that_moves_documents_records_the_merge_base(self):
        self.saved()
        self.commit()
        base = self.with_origin()
        git(self.repo, "switch", "-q", "-c", "docs")
        os.makedirs(self.path("specs"))
        git(self.repo, "mv", "docs/specs/checkout.md", "specs/checkout.md")
        self.commit()
        prepared = self.prepare("login")
        self.assertEqual((prepared["commit"], prepared["source_root"]), (base, self.repo))
        self.write("notes.md", "x\n")
        self.commit()
        git(self.repo, "push", "-q", "origin", "HEAD:main")
        git(self.repo, "fetch", "-q")
        git(self.repo, "rm", "-q", "notes.md")
        head = self.commit()
        self.assertEqual(self.prepare("login")["commit"], head)

    def test_a_document_moved_or_deleted_without_a_commit_is_not_a_source_change(self):
        base = self.with_origin()
        git(self.repo, "switch", "-q", "-c", "docs")
        self.saved()
        self.commit()
        os.makedirs(self.path("specs"))
        os.rename(self.path("docs/specs/checkout.md"), self.path("specs/checkout.md"))
        self.assertEqual(self.prepare("login")["commit"], base)
        os.remove(self.path("specs/checkout.md"))
        prepared = self.prepare("login")
        self.assertEqual((prepared["commit"], prepared["source_root"]), (base, self.repo))
        self.saved(slug="login")
        git(self.repo, "add", "docs/specs/login.md")
        os.remove(self.path("docs/specs/login.md"))
        self.assertEqual(self.prepare("payment")["uncommitted"], [])

    def test_a_shallow_clone_can_still_record_an_answer(self):
        cited = git(self.repo, "rev-parse", "HEAD")
        self.commit()
        self.saved(("`src/a.ts:7`", "`%s`" % cited))
        self.commit()
        self.with_origin()
        clone = os.path.join(self.tmp, "clone")
        git(self.tmp, "clone", "-q", "--depth", "2",
            "file://" + os.path.join(self.tmp, "origin.git"), clone)
        prepared = self.prepare(cwd=clone)
        self.assertTrue(prepared["commit_available"])
        result = self.call("check", prepared["run"], cwd=clone)
        self.assertEqual([(c["id"], c["citation"]) for c in result["unchecked"]],
                         [("I-001", "`%s`" % cited)])
        self.edit(prepared, ("`%s`" % cited, "`deadbee`"))
        errors = self.call("check", prepared["run"], cwd=clone, code=1)["errors"]
        self.assertEqual([e["message"] for e in errors], ["commit deadbee does not exist"])

    def test_without_a_known_default_branch_or_shared_history_records_head(self):
        self.with_origin()
        git(os.path.join(self.tmp, "origin.git"), "symbolic-ref", "HEAD", "refs/heads/none")
        git(self.repo, "remote", "set-head", "origin", "--delete")
        git(self.repo, "switch", "-q", "-c", "docs")
        self.saved(slug="map")
        head = self.commit()
        self.assertEqual(self.prepare()["commit"], head)

        git(os.path.join(self.tmp, "origin.git"), "symbolic-ref", "HEAD", "refs/heads/main")
        git(self.repo, "switch", "-q", "--orphan", "fresh")
        self.write("src/a.ts", CODE)
        head = self.commit()
        self.assertEqual(self.prepare()["commit"], head)

    def test_ignored_files_are_neither_source_nor_documents(self):
        self.write(".gitignore", "out/\n")
        self.commit()
        prepared = self.prepare("checkout", "--dir", "out/specs")
        self.fill(prepared)
        self.call("finish", prepared["run"])
        self.assertTrue(os.path.exists(self.path("out/specs/checkout.md")))
        self.assertEqual(self.call("find")["documents"], [])
        self.assertEqual(self.prepare("login")["source_root"], self.repo)

    def test_a_branch_that_changes_the_source_records_head(self):
        self.with_origin()
        git(self.repo, "switch", "-q", "-c", "work")
        self.write("src/a.ts", CODE + "more\n")
        head = self.commit()
        self.assertEqual(self.prepare()["commit"], head)

    def test_a_document_survives_a_squash_merge(self):
        base = self.with_origin()
        git(self.repo, "switch", "-q", "-c", "docs")
        self.commit("work in progress")
        self.saved()
        self.commit()
        git(self.repo, "switch", "-q", "main")
        git(self.repo, "merge", "-q", "--squash", "docs")
        git(self.repo, "commit", "-q", "-m", "squashed")
        git(self.repo, "push", "-q", "origin", "main")
        clone = os.path.join(self.tmp, "clone")
        git(self.tmp, "clone", "-q", os.path.join(self.tmp, "origin.git"), clone)
        prepared = self.prepare(cwd=clone)
        self.assertEqual((prepared["commit"], prepared["commit_available"]), (base, True))

    def test_uncommitted_source_is_not_what_gets_read(self):
        self.write(".gitattributes", "src/a.ts export-ignore\n")
        self.commit()
        for name, change in (("changed", ("src/a.ts", "changed\n")),
                             ("untracked", ("src/new.ts", "x\n"))):
            with self.subTest(name=name):
                self.write(*change)
                before = git(self.repo, "status", "--porcelain")
                prepared = self.prepare()
                self.assertNotEqual(prepared["source_root"], self.repo)
                self.assertEqual(read(os.path.join(prepared["source_root"], "src/a.ts")), CODE)
                self.assertFalse(os.path.exists(
                    os.path.join(prepared["source_root"], "src/new.ts")))
                self.assertEqual(git(self.repo, "status", "--porcelain"), before)
                git(self.repo, "checkout", "-q", "--", ".")

    def test_uncommitted_files_are_named(self):
        self.write("src/a.ts", "changed\n")
        self.write("src/new.ts", "x\n")
        self.saved()
        self.assertEqual(self.prepare()["uncommitted"], ["src/a.ts", "src/new.ts"])
        for n in range(60):
            self.write("data/%d.txt" % n, "x\n")
        prepared = self.prepare()
        self.assertEqual((len(prepared["uncommitted"]), prepared["uncommitted_count"]), (50, 62))

    def test_files_git_does_not_compare_are_not_the_commit(self):
        for flag in ("skip-worktree", "assume-unchanged"):
            with self.subTest(flag=flag):
                git(self.repo, "update-index", "--" + flag, "src/a.ts")
                self.write("src/a.ts", "local\n")
                prepared = self.prepare()
                self.assertEqual(read(os.path.join(prepared["source_root"], "src/a.ts")), CODE)
                self.assertEqual(prepared["not_compared"], ["src/a.ts"])
                git(self.repo, "update-index", "--no-" + flag, "src/a.ts")

    def test_the_index_is_not_rewritten(self):
        os.utime(self.path("src/a.ts"), (1, 1))
        with open(self.path(".git/index"), "rb") as f:
            before = f.read()
        self.prepare()
        with open(self.path(".git/index"), "rb") as f:
            self.assertEqual(f.read(), before)

    def test_a_sparse_checkout_is_not_the_whole_source(self):
        self.write("other/b.ts", "x\n")
        self.commit()
        git(self.repo, "sparse-checkout", "set", "src")
        prepared = self.prepare()
        self.assertTrue(os.path.exists(os.path.join(prepared["source_root"], "other", "b.ts")))

    def test_a_document_left_out_by_a_sparse_checkout_is_not_new(self):
        self.fill_in("design/specs")
        self.commit()
        git(self.repo, "sparse-checkout", "set", "src")
        for args in ((), ("--dir", "design/specs")):
            with self.subTest(args=args):
                self.assertIn("design/specs/checkout.md is in the repository but not checked out",
                              self.prepare("checkout", *args, code=2))
        found = self.call("find")
        self.assertEqual(found["directories"], ["design/specs"])
        self.assertEqual([d["slug"] for d in found["documents"]], ["checkout"])
        self.assertIn("not checked out", found["documents"][0]["error"])
        self.assertEqual(self.prepare("login")["document"], "design/specs/login.md")
        self.assertTrue(self.prepare("checkout", "--dir", "other/specs")["new"])

    def test_a_file_left_out_by_a_sparse_checkout_is_seen_like_one_on_disk(self):
        self.write("docs/specs/login.md", "# Ours\n")
        self.saved()
        document = read(self.path("docs/specs/checkout.md"))
        os.rename(self.path("docs/specs/checkout.md"), self.path("docs/specs/payment.md"))
        self.commit()
        git(self.repo, "sparse-checkout", "set", "src")
        self.assertIn("docs/specs/login.md is in the repository but not checked out",
                      self.prepare("login", code=2))
        message = self.prepare("checkout", code=2)
        self.assertIn("docs/specs/payment.md already holds the feature checkout", message)
        self.assertIn("docs/specs/payment.md is in the repository but not checked out", message)
        self.write("docs/specs/checkout.md", document)
        self.assertRegex(self.prepare("checkout", code=2),
                         "both hold .*docs/specs/payment.md is in the repository but not checked")

    @unittest.skipIf(GIT_VERSION < (2, 45), "git honors GIT_NO_LAZY_FETCH from 2.45")
    def test_looking_for_documents_does_not_download_files_left_out_by_a_sparse_checkout(self):
        self.write("notes/a.md", "# A\n")
        self.commit()
        git(self.repo, "config", "uploadpack.allowFilter", "true")
        origin, clone = os.path.join(self.tmp, "origin"), os.path.join(self.tmp, "clone")
        git(self.tmp, "clone", "-q", "--sparse", "--filter=blob:none", "file://" + self.repo, clone)
        git(clone, "sparse-checkout", "set", "src")
        os.rename(self.repo, origin)
        found = self.call("find", cwd=clone)
        self.assertEqual((found["documents"], found["not_downloaded"], found["not_downloaded_count"]),
                         ([], ["notes/a.md"], 1))

    def test_a_later_run_keeps_the_commit_and_names_changed_files(self):
        commit = self.saved()["commit"]
        self.write("src/a.ts", "short\n")
        self.write("src/other.ts", "x\n")
        self.commit()
        prepared = self.prepare()
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual((prepared["commit"], prepared["changed_since"]), (commit, ["src/a.ts"]))
        result = run(SPEC_DOC, "excerpts", prepared["run"], cwd=self.repo)
        self.assertEqual(re.findall(r"^=== (\S+):", result.stdout, re.M),
                         ["B-001", "B-002", "I-001"])
        self.assertIn("4\tline 4\n", result.stdout)
        self.assertEqual(read(os.path.join(prepared["source_root"], "src/a.ts")), CODE)
        self.assertEqual(self.check_errors(prepared), [])

    def test_a_map_moves_to_the_new_commit(self):
        self.saved(slug="map")
        self.write("src/a.ts", "short\n")
        head = self.commit()
        prepared = self.prepare("map")
        self.assertEqual(prepared["commit"], head)
        self.assertIn("commit: %s\n" % head, read(prepared["draft"]))
        self.assertTrue(any("has 1 lines" in m for m in self.check_errors(prepared)))

    def test_when_the_commit_is_gone_only_decisions_can_be_recorded(self):
        self.saved()
        path = self.path("docs/specs/checkout.md")
        write(path, re.sub(r"commit: \w+", "commit: " + "1" * 40, read(path)))
        prepared = self.prepare()
        self.assertEqual((prepared["commit_available"], prepared["source_root"],
                          prepared["changed_since"]), (False, None, []))
        self.edit(prepared, ("- Related: B-002",
                             "- Related: B-002\n- Answer: no\n- By: Ann\n- On: 2026-01-02"))
        self.call("stamp", prepared["run"], "U-001")
        result = self.call("check", prepared["run"])
        self.assertEqual(len(result["unchecked"]), 4)
        self.assertIn("is gone", self.call("excerpts", prepared["run"], code=2))
        self.edit(prepared, ("- Suspected bug: charges twice",
                             "- Suspected bug: charges twice\n- Decision: keep\n- By: Ann\n"
                             "- On: 2026-01-02"),
                  ("- Status: inferred", "- Status: inferred\n- Withdrawn: merged"))
        self.call("stamp", prepared["run"], "B-002")
        self.assertEqual(self.check_errors(prepared), [])
        self.edit(prepared, ("Holds `pending`", "Holds only `pending`"),
                  ("## Rules <!-- rules -->\n", "## Rules <!-- rules -->\n\n### B-003: x\n\nx\n\n"
                                                "- Evidence: `src/a.ts:1`\n"))
        messages = " ".join(self.check_errors(prepared))
        self.assertIn("B-001 is new or changed", messages)
        self.assertIn("B-003 is new or changed", messages)

    def test_excerpts_show_the_cited_code(self):
        head = git(self.repo, "rev-parse", "HEAD")
        prepared = self.draft(("`src/a.ts:7`", "`%s`" % head))
        result = run(SPEC_DOC, "excerpts", prepared["run"], "B-002", "I-001", cwd=self.repo)
        self.assertEqual(result.stdout.strip(), "\n".join([
            "=== B-002: Charge", "--- `src/a.ts:4`", "4\tline 4",
            "--- `src/a.ts:5-6`", "5\tline 5", "6\tline 6", "",
            "=== I-001: One charge", "--- `%s`" % head, "init"]))
        self.assertEqual(read(os.path.join(prepared["run"], "excerpts.txt")), result.stdout)
        result = run(SPEC_DOC, "excerpts", prepared["run"], "B-001", cwd=self.repo)
        self.assertEqual(read(os.path.join(prepared["run"], "excerpts.txt")), result.stdout)
        self.assertIn("B-009 is not in the draft",
                      self.call("excerpts", prepared["run"], "B-009", code=2))

    def test_excerpts_do_not_write_through_a_link(self):
        prepared = self.draft()
        self.write("outside.txt", "keep\n")
        saved = os.path.join(prepared["run"], "excerpts.txt")
        os.symlink(self.path("outside.txt"), saved)
        result = run(SPEC_DOC, "excerpts", prepared["run"], cwd=self.repo)
        self.assertEqual(read(self.path("outside.txt")), "keep\n")
        self.assertEqual(read(saved), result.stdout)

    def test_several_cited_files_are_each_read_whole(self):
        self.write("src/b.ts", "")
        self.write("src/c.ts", "one\n\ntwo")
        self.write("src/d.ts", "last\n")
        self.commit()
        prepared = self.draft(("`src/a.ts:4`", "`src/b.ts:1`"), ("`src/a.ts:5-6`", "`src/c.ts:1-3`"),
                              ("`src/a.ts:7`", "`src/d.ts:1`"))
        self.assertEqual(self.check_errors(prepared),
                         ["src/b.ts has 0 lines, so 1-1 cannot be cited"])
        result = run(SPEC_DOC, "excerpts", prepared["run"], "B-002", "I-001", cwd=self.repo)
        self.assertIn("1\tone\n2\t\n3\ttwo\n", result.stdout)
        self.assertIn("1\tlast\n", result.stdout)

    def test_excerpts_read_japanese_encodings(self):
        for encoding in ("utf-8", "cp932", "euc_jp"):
            for text in ("在庫が無い場合", "カタカナ", "café"):
                if text == "café" and encoding != "utf-8":
                    continue
                with self.subTest(encoding=encoding, text=text):
                    self.write("src/a.ts", CODE.replace("line 4", text).encode(encoding))
                    self.commit()
                    prepared = self.draft()
                    result = run(SPEC_DOC, "excerpts", prepared["run"], "B-002", cwd=self.repo)
                    self.assertIn("4\t" + text, result.stdout)
                    self.assertEqual(read(os.path.join(prepared["run"], "excerpts.txt")),
                                     result.stdout)
        self.write("src/a.ts", CODE.encode().replace(b"line 4", b"\x81 x"))
        self.commit()
        result = run(SPEC_DOC, "excerpts", self.draft()["run"], "B-002", cwd=self.repo)
        self.assertIn("4\t\ufffd x\n", result.stdout)

    def test_finish_writes_the_draft_and_nothing_else(self):
        prepared = self.draft()
        self.assertFalse(os.path.exists(self.path("docs")))
        self.call("finish", prepared["run"])
        self.assertEqual(read(self.path("docs/specs/checkout.md")), read(prepared["draft"]))
        self.assertEqual(git(self.repo, "status", "--porcelain", "-uall"),
                         "?? docs/specs/checkout.md")
        self.call("finish", prepared["run"])

        prepared = self.prepare()
        self.edit(prepared, ("Charges the card.", "Charges it."))
        self.call("finish", prepared["run"])
        self.assertIn("Charges it.", read(self.path("docs/specs/checkout.md")))

    def test_an_interrupted_write_leaves_the_old_document(self):
        path = os.path.join(self.tmp, "doc.md")
        write(path, "old")
        with mock.patch("os.replace", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                spec_doc.replace_file(path, b"new")
        self.assertEqual(read(path), "old")
        self.assertEqual([n for n in os.listdir(self.tmp) if n.startswith(".spec-")], [])

    def test_finish_refuses_errors(self):
        prepared = self.draft(("- Retries: none", "- Retries:"))
        self.assertTrue(self.call("finish", prepared["run"], code=1)["errors"])
        self.assertFalse(os.path.exists(self.path("docs")))

    def test_finish_refuses_a_document_that_changed_meanwhile(self):
        prepared = self.draft()
        self.write("docs/specs/checkout.md", "new\n")
        self.assertIn("changed after prepare", self.call("finish", prepared["run"], code=2))
        self.assertEqual(read(self.path("docs/specs/checkout.md")), "new\n")
        shutil.rmtree(self.path("docs"))

        self.saved()
        prepared = self.prepare()
        self.edit(prepared, ("Charges the card.", "Charges it."))
        path = self.path("docs/specs/checkout.md")
        write(path, read(path) + "\n")
        self.assertIn("changed after prepare", self.call("finish", prepared["run"], code=2))

    def test_finish_warns_when_the_source_changed_during_the_run(self):
        prepared = self.draft()
        other = self.draft(slug="map")
        result = run(SPEC_DOC, "finish", prepared["run"], cwd=self.repo)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.write("src/a.ts", "changed\n")
        result = run(SPEC_DOC, "finish", other["run"], cwd=self.repo)
        self.assertEqual(result.returncode, 0)
        self.assertIn("changed during this run", result.stderr)
        self.assertIn("src/a.ts", result.stderr)

    def test_a_scratchpad_in_the_repository_is_not_a_source_change(self):
        self.scratch = self.path("tmp")
        os.makedirs(self.scratch)
        prepared = self.draft()
        self.assertEqual(prepared["source_root"], self.repo)
        result = run(SPEC_DOC, "finish", prepared["run"], cwd=self.repo)
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_earlier_runs_in_the_repository_are_neither_documents_nor_source(self):
        self.scratch = self.path("tmp")
        os.makedirs(self.scratch)
        self.write("src/a.ts", CODE + "more\n")
        self.assertNotEqual(self.draft()["source_root"], self.repo)
        git(self.repo, "checkout", "-q", "--", ".")
        self.saved()
        self.assertEqual([d["path"] for d in self.call("find")["documents"]],
                         ["docs/specs/checkout.md"])
        prepared = self.prepare("login")
        self.assertEqual((prepared["document"], prepared["source_root"], prepared["uncommitted"]),
                         ("docs/specs/login.md", self.repo, []))

    @unittest.skipUnless(shutil.which("rg"), "needs ripgrep")
    def test_ripgrep_searches_the_exported_source_of_a_run_in_the_repository(self):
        self.scratch = self.path("tmp")
        os.makedirs(self.scratch)
        self.write("src/a.ts", CODE + "more\n")
        source = self.prepare()["source_root"]
        self.assertNotEqual(source, self.repo)
        result = subprocess.run(["rg", "-l", "line 4", source], cwd=self.repo, capture_output=True)
        self.assertEqual(os.fsdecode(result.stdout).strip(), os.path.join(source, "src", "a.ts"))
        result = subprocess.run(["rg", "-l", "line 4", "."], cwd=self.repo, capture_output=True)
        self.assertEqual(os.fsdecode(result.stdout).strip(), "./src/a.ts")

    def test_a_run_only_writes_its_own_document_in_this_repository(self):
        prepared = self.draft()
        path = os.path.join(prepared["run"], "state.json")
        text = read(path)
        for key, value in (("document", "../checkout.md"), ("document", "src/a.ts"),
                           ("document", self.path("docs/specs/checkout.md")),
                           ("slug", "../checkout"), ("root", self.tmp),
                           ("commit", "--output=" + os.path.join(self.tmp, "written"))):
            with self.subTest(key=key, value=value):
                write(path, json.dumps(dict(json.loads(text), **{key: value})))
                for args in (("finish",), ("check",), ("excerpts",), ("stamp", "B-002")):
                    self.assertIn("was not made by prepare in this repository",
                                  self.call(args[0], prepared["run"], *args[1:], code=2))
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        write(path, text)
        self.call("finish", prepared["run"])

    def test_finish_names_a_directory_that_became_a_symlink(self):
        prepared = self.draft()
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        os.makedirs(self.path("docs"))
        for link, target in (("docs/specs", elsewhere), ("docs/specs", elsewhere + "/gone"),
                             ("docs", elsewhere)):
            with self.subTest(link=link, target=target):
                shutil.rmtree(self.path("docs"))
                os.makedirs(os.path.dirname(self.path(link)), exist_ok=True)
                os.symlink(target, self.path(link))
                self.assertIn("docs/specs/checkout.md is now behind a symlink",
                              self.call("finish", prepared["run"], code=2))
                self.assertEqual(os.listdir(elsewhere), [])

    def test_finish_says_when_git_ignores_the_document(self):
        self.write(".gitignore", "docs/\n")
        self.commit()
        prepared = self.draft()
        result = run(SPEC_DOC, "finish", prepared["run"], cwd=self.repo)
        self.assertEqual((result.returncode, output(result)["ignored"]), (0, True))
        self.assertIn("git ignores docs/specs/checkout.md", result.stderr)


if __name__ == "__main__":
    unittest.main()
