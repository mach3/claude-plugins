import os
import re
import unittest

from helpers import CODE, SPEC_DOC, RepoCase, git, read, run, write

LINES = CODE.splitlines(True)
DECIDED = "\n- By: Ann\n- On: 2026-01-02"
CONFIRMED = ("- Status: candidate", "- Status: confirmed" + DECIDED)
HOLDS = ("- Current code: violated by B-002", "- Current code: holds")
DOCUMENT = "docs/specs/checkout.md"


def searched(value):
    return ("- Evidence: `src/a.ts:7`\n", "- Evidence: `src/a.ts:7`\n- Searched: %s\n" % value)


class SyncCase(RepoCase):
    def document(self, *replacements, stamp=()):
        prepared = self.draft(*replacements)
        if stamp:
            self.call("stamp", prepared["run"], *stamp)
        self.call("finish", prepared["run"])
        self.commit("document")
        return prepared["commit"]

    def change(self, lines, path="src/a.ts", message="change"):
        self.write(path, "".join(lines))
        return self.commit(message)

    def status(self):
        return self.call("status")

    def entry(self):
        return self.status()["documents"][0]

    def reasons(self):
        return {a["id"]: a["reasons"] for a in self.entry()["affected"]}

    def summary(self, cwd=None):
        result = run(SPEC_DOC, "status", "--summary", cwd=cwd or self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def sync(self, **kwargs):
        return self.prepare("checkout", "--sync", **kwargs)

    def handle(self, prepared):
        self.call("reread", prepared["run"], *[a["id"] for a in prepared["affected"]])


class StatusTest(SyncCase):
    def states(self):
        return {c["citation"].strip("`"): c["state"] for c in self.entry()["citations"]}

    def test_each_citation_gets_a_state(self):
        self.document()
        first, rest = LINES[:3], LINES[3:]
        moved = {"src/a.ts:%s" % at: "moved" for at in ("4", "5-6", "7")}
        cases = {
            "just above": (LINES[:3] + ["new\n"] + rest, moved),
            "just below all": (LINES[:7] + ["new\n"] + LINES[7:], {}),
            "inside": (["line 1\n", "new\n"] + LINES[1:], dict(moved, **{"src/a.ts:1-3": "changed"})),
            "last line deleted": (LINES[:2] + rest, {"src/a.ts:1-3": "changed", "src/a.ts:4": "moved",
                                                     "src/a.ts:5-6": "moved", "src/a.ts:7": "moved"}),
            "replaced in place": (first + ["other\n"] + LINES[4:], {"src/a.ts:4": "changed"}),
        }
        for name, (lines, expected) in cases.items():
            with self.subTest(name=name):
                self.change(lines)
                self.assertEqual(self.states(), expected)

    def test_a_deleted_or_replaced_file_is_gone(self):
        self.document()
        os.remove(self.path("src/a.ts"))
        self.commit()
        self.assertEqual(set(self.states().values()), {"gone"})
        self.assertEqual(self.reasons()["B-001"], ["citation"])
        self.write("src/b.ts", CODE)
        os.symlink("b.ts", self.path("src/a.ts"))
        self.commit()
        self.assertEqual(set(self.states().values()), {"gone"})

    def test_only_an_identical_file_counts_as_renamed(self):
        self.document()
        git(self.repo, "mv", "src/a.ts", "src/b.ts")
        self.commit()
        self.assertEqual(set(self.states().values()), {"moved"})
        self.assertEqual(self.entry()["affected"], [])
        self.assertEqual(self.status()["uncited"]["added"]["count"], 0)
        self.change(LINES[:-1] + ["edited\n"], "src/b.ts")
        self.assertEqual(set(self.states().values()), {"gone"})
        self.assertEqual(self.status()["uncited"]["added"]["paths"], ["src/b.ts"])

    def test_a_file_git_calls_binary_is_still_compared(self):
        self.write("src/a.ts", CODE + "\0\n")
        self.commit()
        self.document()
        self.change(LINES[:3] + ["new\n"] + LINES[3:] + ["\0\n"])
        self.assertEqual(self.states(), {"src/a.ts:%s" % at: "moved" for at in ("4", "5-6", "7")})

    def test_git_settings_do_not_change_the_result(self):
        self.document()
        self.change(["new\n"] + LINES[:7] + LINES[7:9] + ["new\n"] + LINES[9:])
        commit = git(self.repo, "cat-file", "commit", "HEAD")
        write(os.path.join(self.tmp, "signed"), commit.replace(
            "\n\n", "\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n x\n -----END PGP SIGNATURE-----\n\n", 1)
            + "\n")
        git(self.repo, "reset", "-q", "--soft", git(
            self.repo, "hash-object", "-t", "commit", "-w", os.path.join(self.tmp, "signed")))
        gpg = os.path.join(self.tmp, "gpg")
        write(gpg, "#!/bin/sh\necho checked >&2\n")
        os.chmod(gpg, 0o755)
        git(self.repo, "config", "gpg.program", gpg)
        before = self.status()
        for name, value in (("color.ui", "always"), ("diff.interHunkContext", "10"),
                            ("log.showSignature", "true")):
            git(self.repo, "config", name, value)
        self.assertEqual(self.status(), before)
        self.assertEqual(set(self.states().values()), {"moved"})

    def test_lines_that_read_differently_are_changed(self):
        text = b"\xb1\xb2\n" + CODE.encode()
        self.write("src/a.ts", text + b"\x83\x65\n")
        self.commit()
        self.document()
        self.write("src/a.ts", text)
        self.commit()
        self.assertEqual(self.states(), {"src/a.ts:1-3": "changed"})

    def test_several_changed_files_each_keep_their_own_shift(self):
        for name in ("b", "c"):
            self.write("src/%s.ts" % name, CODE)
        self.commit()
        self.document(("`src/a.ts:4`", "`src/b.ts:4`"), ("`src/a.ts:5-6`", "`src/c.ts:5-6`"))
        self.write("src/b.ts", CODE.replace("line 4\n", "other\n"))
        self.write("src/c.ts", "new\n" + CODE)
        self.commit()
        self.assertEqual(self.states(), {"src/b.ts:4": "changed", "src/c.ts:5-6": "moved"})

    def test_reasons_to_read_an_item_again(self):
        self.document()
        self.change(LINES[:3] + ["other\n"] + LINES[4:])
        self.assertEqual(self.reasons(), {"B-001": ["file"], "B-002": ["citation", "file"],
                                          "I-001": ["file"], "U-001": ["linked"],
                                          "P-001": ["linked"]})
        self.assertEqual(self.summary(), DOCUMENT + ": 1 changed, 4 to read again\n")

    def test_a_property_is_linked_directly_or_through_an_unknown(self):
        start = self.commit()
        for basis, expected in (("U-001", ["linked"]), ("B-002", ["linked"]), ("B-001", None)):
            with self.subTest(basis=basis):
                git(self.repo, "switch", "-q", "--detach", start)
                self.document(("- Based on: B-002, U-001", "- Based on: " + basis), HOLDS)
                self.change(LINES[:3] + ["other\n"] + LINES[4:])
                self.assertEqual(self.reasons().get("P-001"), expected)

    def test_withdrawn_items_are_left_out(self):
        self.document(("- Suspected bug: charges twice", "- Withdrawn: removed"),
                      ("- operations: B-002", "- operations: none (src/)"))
        self.change(LINES[:3] + ["other\n"] + LINES[4:])
        self.assertNotIn("B-002", self.reasons())

    def test_withdrawn_items_are_not_linked(self):
        self.document(("- Related: B-002", "- Related: B-002\n- Withdrawn: settled"),
                      ("- Status: candidate", "- Status: candidate\n- Withdrawn: not needed"))
        self.change(LINES[:3] + ["other\n"] + LINES[4:])
        self.assertEqual(list(self.reasons()), ["B-001", "B-002", "I-001"])

    def test_what_a_search_covers(self):
        for path in ("src/b.ts", "lib/c.ts", "library/d.ts"):
            self.write(path, "x\n")
        self.commit()
        cases = {
            "library/d.ts": (
                ["`retry` in `src/`", "`retry` in `src/`, `lib/`", "`retry`, `attempt` in `./src`",
                 "`retry` in `lib`"],
                ["`retry` in `.`", "`retry` in `library/d.ts`", "`retry` in `src/` except `lib/`",
                 "`retry` in the whole repository; the only hit is `src/a.ts`",
                 "`retry` in `missing/`", "`retry` in `/src`", "`retry`,`attempt` in `src/`"]),
            "src/b.ts": (["`retry` in `src/a.ts`"],
                         ["`retry` in `src/`", "`retry` in `lib/`, `src/`"]),
        }
        documents = {}
        for changed, (outside, covered) in cases.items():
            for value in outside + covered:
                slug = "s%d" % len(documents)
                self.saved(searched(value), slug=slug)
                documents[slug] = (changed, value, value in covered)
        start = self.commit()
        for changed in cases:
            git(self.repo, "switch", "-q", "-c", changed.replace("/", "-"), start)
            self.write(changed, "y\n")
            self.commit()
            found = {d["slug"]: d["affected"] for d in self.status()["documents"]}
            for slug, (path, value, covered) in documents.items():
                if path == changed:
                    with self.subTest(changed=changed, searched=value):
                        self.assertEqual(found[slug], [{"id": "I-001", "reasons": ["searched"]}]
                                         if covered else [])

    def test_a_search_covers_both_paths_of_a_rename(self):
        self.write("old/x.ts", "x\n")
        self.write("lib/c.ts", "x\n")
        self.commit()
        for slug, place in (("s0", "old/"), ("s1", "new/"), ("s2", "lib/"), ("s3", "src/")):
            self.saved(searched("`retry` in `%s`" % place), slug=slug)
        self.commit()
        os.makedirs(self.path("new"))
        git(self.repo, "mv", "old/x.ts", "new/x.ts")
        self.commit()
        found = [bool(d["affected"]) for d in self.status()["documents"]]
        self.assertEqual(found, [True, True, False, False])

    def test_a_search_behind_a_symlink_covers_every_file(self):
        self.write("packages/shared/x.ts", "x\n")
        os.symlink("../packages/shared", self.path("src/shared"))
        self.commit()
        self.document(searched("`retry` in `src/shared`"))
        self.change(["retry\n"], "lib/c.ts")
        self.assertEqual(self.reasons(), {"I-001": ["searched"]})

    def test_a_document_the_branch_moved_is_not_a_changed_file(self):
        self.document(searched("everywhere"))
        self.saved(slug="login")
        self.commit()
        self.with_origin()
        git(self.repo, "switch", "-q", "-c", "docs")
        git(self.repo, "rm", "-q", "docs/specs/login.md")
        self.commit()
        found = self.status()
        self.assertEqual(found["uncited"]["added"]["count"], 0)
        self.assertEqual(found["documents"][0]["state"], "unaffected")

    def test_documents_are_never_changed_files(self):
        self.document(searched("everywhere"))
        self.saved(slug="map")
        self.commit()
        self.assertEqual((self.entry()["state"], self.status()["uncited"]["added"]["count"]),
                         ("unaffected", 0))
        self.assertEqual(self.summary(), DOCUMENT + ": up to date\n")

    def test_a_commit_that_changed_only_the_document_does_not_hide_a_change(self):
        self.document()
        self.change(LINES[:3] + ["other\n"] + LINES[4:])
        path = self.path(DOCUMENT)
        write(path, read(path).replace("Does the gateway deduplicate?", "Does it deduplicate?"))
        self.commit("only the text")
        self.assertEqual(self.reasons()["B-002"], ["citation", "file"])

    def merge(self, number, path, content):
        branch = "work-%d" % number
        git(self.repo, "switch", "-q", "-c", branch, "main")
        self.write(path, content)
        sha = self.commit("work (#9)")
        git(self.repo, "switch", "-q", "main")
        git(self.repo, "merge", "-q", "--no-ff", branch, "-m",
            "Merge pull request #%d from x/%s" % (number, branch))
        return sha

    def test_one_run_reports_every_document_with_the_merged_commits(self):
        self.write("src/b.ts", CODE)
        self.commit()
        self.saved()
        self.saved(*[("`src/a.ts:%s`" % at, "`src/b.ts:%s`" % at)
                     for at in ("1-3", "4", "5-6", "7")], slug="login")
        self.commit("documents")
        first = self.merge(1, "src/a.ts", CODE.replace("line 4\n", "other\n"))
        second = self.merge(2, "src/b.ts", CODE.replace("line 7\n", "other\n"))
        self.merge(3, "src/refund.ts", "x\n")
        direct = self.change(LINES + ["end\n"], "src/b.ts", "direct")
        found = self.status()
        checkout, login = found["documents"]
        self.assertEqual(checkout["commits"], {"src/a.ts": [
            {"sha": first, "subject": "work (#9)",
             "merged_by": "Merge pull request #1 from x/work-1"}]})
        self.assertEqual([(c["sha"], c["merged_by"]) for c in login["commits"]["src/b.ts"]],
                         [(direct, None), (second, "Merge pull request #2 from x/work-2")])
        self.assertIn("B-002", [a["id"] for a in checkout["affected"]])
        self.assertIn("B-001", [a["id"] for a in login["affected"]])
        self.assertEqual(found["uncited"], {"added": {"paths": ["src/refund.ts"], "count": 1},
                                            "modified": {"paths": [], "count": 0}})

    def test_a_nested_merge_names_the_pull_request(self):
        self.document()
        git(self.repo, "switch", "-q", "-c", "work")
        git(self.repo, "switch", "-q", "-c", "inner")
        inner = self.change(["new\n"] + LINES)
        git(self.repo, "switch", "-q", "work")
        git(self.repo, "merge", "-q", "--no-ff", "inner", "-m", "Merge branch 'inner' into work")
        git(self.repo, "switch", "-q", "main")
        git(self.repo, "merge", "-q", "--no-ff", "work", "-m", "Merge pull request #7 from x/work")
        self.assertEqual([(c["sha"], c["merged_by"]) for c in self.entry()["commits"]["src/a.ts"]],
                         [(inner, "Merge pull request #7 from x/work")])

    def test_the_commits_of_a_renamed_or_deleted_file(self):
        self.document()
        git(self.repo, "mv", "src/a.ts", "src/b.ts")
        renamed = self.commit("rename")
        self.assertEqual([c["sha"] for c in self.entry()["commits"]["src/a.ts"]], [renamed])
        os.remove(self.path("src/b.ts"))
        self.commit("delete")
        self.assertEqual([c["sha"] for c in self.entry()["commits"]["src/a.ts"]], [renamed])

    def test_a_document_left_out_by_a_sparse_checkout_is_an_error(self):
        self.document()
        git(self.repo, "sparse-checkout", "set", "src")
        self.assertIn("not checked out here", self.entry()["error"])
        self.assertIn("cannot compare: ", self.summary())

    def test_files_no_document_cites(self):
        self.write("src/old.ts", "x\n")
        self.write("src/unused.ts", "x\n")
        self.commit()
        self.saved(slug="map")
        self.document()
        self.write("src/old.ts", "y\n")
        for n in range(60):
            self.write("new/%02d.ts" % n, "%d\n" % n)
        os.remove(self.path("src/unused.ts"))
        self.commit()
        found = self.status()["uncited"]
        self.assertEqual((len(found["added"]["paths"]), found["added"]["count"]), (50, 60))
        self.assertEqual(found["modified"], {"paths": ["src/old.ts"], "count": 1})

    def test_a_file_added_since_one_document_and_changed_since_another(self):
        self.saved(slug="old")
        self.commit()
        self.write("src/cited.ts", CODE)
        self.write("src/new.ts", "x\n")
        self.commit()
        self.saved(("`src/a.ts:7`", "`src/cited.ts:7`"), slug="young")
        self.commit()
        self.write("src/cited.ts", CODE + "end\n")
        self.write("src/new.ts", "y\n")
        self.commit()
        self.assertEqual(self.status()["uncited"], {"added": {"paths": ["src/new.ts"], "count": 1},
                                                    "modified": {"paths": [], "count": 0}})

    def test_a_file_only_a_withdrawn_item_cites_is_cited_by_no_document(self):
        self.write("src/b.ts", CODE)
        self.commit()
        self.document(("`src/a.ts:7`", "`src/b.ts:7`"),
                      ("- Status: inferred", "- Status: inferred\n- Withdrawn: removed"))
        self.write("src/b.ts", "new feature\n")
        self.commit()
        self.assertEqual(self.status()["uncited"]["modified"]["paths"], ["src/b.ts"])

    def test_an_outdated_map_is_named_and_is_not_a_citing_document(self):
        self.write("src/only-map.ts", CODE)
        self.commit()
        self.saved(("`src/a.ts:9`", "`src/only-map.ts:9`"), slug="map")
        self.document()
        self.write("src/only-map.ts", CODE + "end\n")
        self.commit()
        self.assertEqual(self.status()["map_outdated"], [])
        self.assertEqual(self.status()["uncited"]["modified"]["paths"], ["src/only-map.ts"])
        self.write("src/only-map.ts", "new\n" + CODE)
        self.commit()
        found = self.status()
        self.assertEqual(found["map_outdated"], ["docs/specs/map.md"])
        self.assertEqual([d["slug"] for d in found["documents"]], ["checkout"])

    def test_an_unreadable_document_does_not_stop_the_others(self):
        self.document()
        path = self.path(DOCUMENT)
        self.write("docs/specs/a.md", read(path).replace("Checkout", "在庫").encode("cp932"))
        self.write("docs/specs/b.md", read(path).replace("format: 1", "format: 2"))
        first, second, third = self.status()["documents"]
        self.assertIn("not UTF-8", first["error"])
        self.assertIn("format 2", second["error"])
        self.assertEqual(third["state"], "unaffected")
        self.assertIn("docs/specs/a.md: cannot compare: ", self.summary())

    def test_a_shallow_clone_cannot_compare(self):
        self.document()
        self.change(["new\n"] + LINES)
        self.with_origin()
        clone = os.path.join(self.tmp, "clone")
        git(self.tmp, "clone", "-q", "--depth", "1",
            "file://" + os.path.join(self.tmp, "origin.git"), clone)
        self.assertRegex(self.summary(clone), "cannot compare: commit .* fetch the full history")
        entry = self.call("status", cwd=clone)["documents"][0]
        self.assertEqual(entry["state"], "unavailable")
        self.assertNotIn("affected", entry)
        git(clone, "fetch", "-q", "--depth", "1", "origin", entry["commit"])
        entry = self.call("status", cwd=clone)["documents"][0]
        self.assertEqual((entry["state"], entry["commits"]), ("behind", None))

    def test_a_document_newer_than_the_target_is_current(self):
        base = self.with_origin()
        self.change(["new\n"] + LINES)
        commit = self.document()
        text = read(self.path(DOCUMENT))
        git(self.repo, "switch", "-q", "-c", "old", base)
        self.write(DOCUMENT, text)
        self.commit()
        self.assertNotEqual(commit, base)
        self.assertEqual((self.status()["target"], self.entry()["state"]), (base, "current"))
        self.assertIn("or a newer one", self.sync(code=2))


class SyncTest(SyncCase):
    def finish(self, prepared):
        self.call("finish", prepared["run"])
        self.commit("sync")

    def test_what_cannot_be_synced(self):
        self.assertIn("no document", self.sync(code=2))
        self.saved(slug="map")
        self.assertIn("map is not synced", self.prepare("map", "--sync", code=2))
        self.document()
        self.assertEqual(self.sync()["state"], "unaffected")

    def test_a_moved_citation_keeps_the_decision(self):
        keep = ("- Suspected bug: charges twice", "- Decision: keep" + DECIDED)
        self.document(keep, CONFIRMED, stamp=("B-002", "P-001"))
        head = self.change(["new\n"] + LINES)
        old = self.entry()["commit"]
        prepared = self.sync()
        self.assertEqual((prepared["from"], prepared["commit"]), (old, head))
        self.assertTrue(read(os.path.join(prepared["source_root"], "src/a.ts")).startswith("new"))
        text = read(prepared["draft"])
        for place in ("2-4", "5", "6-7", "8"):
            self.assertIn("- Evidence: `src/a.ts:%s`\n" % place, text)
        self.handle(prepared)
        result = self.call("check", prepared["run"])
        self.assertEqual((result["changed_items"], result["stamped"], result["lost_decisions"]),
                         ([], [], []))
        self.assertEqual(result["to_verify"], ["B-001", "B-002", "I-001"])
        self.finish(prepared)
        self.assertIn("commit: " + head, read(self.path(DOCUMENT)))
        self.assertEqual(self.summary(), DOCUMENT + ": up to date\n")

    def test_a_stamp_that_was_invalid_stays_invalid(self):
        self.document(CONFIRMED, ("- Suspected bug: charges twice", "- Decision: keep" + DECIDED),
                      stamp=("B-002", "P-001"))
        path = self.path(DOCUMENT)
        write(path, read(path).replace("Charges the card.", "Charges a card."))
        self.change(["new\n"] + LINES)
        prepared = self.sync()
        self.handle(prepared)
        self.assertEqual(self.check_errors(prepared),
                         ["the text changed after the decision was stamped"])

    def test_a_changed_citation_follows_its_lines(self):
        self.document()
        cases = {
            "edited below new lines": (["a\n", "b\n"] + LINES[:3] + ["other\n"] + LINES[4:],
                                       ("3-5", "6", "7-8", "9")),
            "edited right below new lines": (LINES[:3] + ["a\n", "b\n", "other\n"] + LINES[4:],
                                             ("1-3", "4-6", "7-8", "9")),
            "grown": (["line 1\n", "x\n", "y\n"] + LINES[1:], ("1-5", "6", "7-8", "9")),
            "first line replaced by two": (["x\n", "y\n"] + LINES[1:], ("1-4", "5", "6-7", "8")),
            "last line deleted": (LINES[:2] + LINES[3:], ("1-2", "3", "4-5", "6")),
            "last line replaced by two": (LINES[:2] + ["x\n", "y\n"] + LINES[3:],
                                          ("1-4", "5", "6-7", "8")),
            "deleted whole": (LINES[:4] + LINES[6:], ("1-3", "4", "5-6", "5")),
        }
        for name, (lines, places) in cases.items():
            with self.subTest(name=name):
                self.change(lines)
                text = read(self.sync()["draft"])
                self.assertEqual(re.findall(r"- Evidence: `src/a.ts:(.+)`", text), list(places))

    def test_a_decision_on_changed_code_is_open_again(self):
        self.document(("- Suspected bug: charges twice", "- Decision: keep" + DECIDED),
                      ("- Status: inferred", "- Status: confirmed" + DECIDED),
                      stamp=("B-002", "I-001"))
        self.change(["new\n"] + LINES[:3] + ["other\n"] + LINES[4:])
        prepared = self.sync()
        self.assertIn("- Evidence: `src/a.ts:5`\n", read(prepared["draft"]))
        self.assertTrue(any("B-002 is affected" in e for e in self.check_errors(prepared)))
        self.handle(prepared)
        result = self.call("check", prepared["run"], code=1)
        self.assertEqual([(e["id"], e["message"]) for e in result["errors"]],
                         [("B-002", "the text changed after the decision was stamped")])

    def test_a_rename_alone_moves_the_document(self):
        self.document(("- Suspected bug: charges twice", "- Decision: keep" + DECIDED),
                      stamp=("B-002",))
        git(self.repo, "mv", "src/a.ts", "src/b.ts")
        self.commit()
        self.assertEqual(self.summary(), DOCUMENT + ": 0 changed, 0 to read again\n")
        prepared = self.sync()
        self.assertEqual(prepared["state"], "behind")
        self.assertIn("`src/b.ts:1-3`", read(prepared["draft"]))
        self.finish(prepared)

    def test_an_affected_item_must_be_edited_or_read_again(self):
        self.document()
        before = read(self.path(DOCUMENT))
        self.change(LINES[:3] + ["other\n"] + LINES[4:])
        prepared = self.sync()
        self.edit(prepared, ("Charges the card.", "Charges the card once."))
        self.call("reread", prepared["run"], "B-001", "U-001")
        errors = self.check_errors(prepared)
        self.assertEqual([e.split(" ")[0] for e in errors], ["I-001", "P-001"])
        self.call("finish", prepared["run"], code=1)
        self.assertEqual(read(self.path(DOCUMENT)), before)
        self.call("reread", prepared["run"], "I-001", "P-001")
        self.assertEqual(self.call("check", prepared["run"])["to_verify"],
                         ["B-001", "B-002", "I-001"])

    def test_a_confirmed_property_on_a_changed_item_is_read_again(self):
        self.document(CONFIRMED, HOLDS, ("- Based on: B-002, U-001", "- Based on: U-001"),
                      stamp=("P-001",))
        self.change(LINES + ["end\n"])
        prepared = self.sync()
        self.assertNotIn("P-001", [a["id"] for a in prepared["affected"]])
        self.handle(prepared)
        self.assertEqual(self.check_errors(prepared), [])
        self.edit(prepared, ("Charges the card.", "Charges the card once."))
        self.assertEqual([e[:30] for e in self.check_errors(prepared)],
                         ["P-001 is affected (rests on a "])

    def test_an_affected_item_is_verified_also_when_only_its_decision_was_edited(self):
        self.document(("- Suspected bug: charges twice", "- Decision: keep" + DECIDED),
                      stamp=("B-002",))
        self.change(LINES[:3] + ["other\n"] + LINES[4:])
        prepared = self.sync()
        text = read(prepared["draft"])
        write(prepared["draft"], re.sub(r"- Stamp: \w+", "- Stamp: pending", text))
        self.call("reread", prepared["run"], "B-001", "I-001", "U-001", "P-001")
        self.assertEqual(self.call("check", prepared["run"])["to_verify"],
                         ["B-001", "B-002", "I-001"])

    def test_a_property_is_read_again_when_its_basis_changes_after_it_was_recorded(self):
        self.document(CONFIRMED, HOLDS, stamp=("P-001",))
        self.change(LINES[:3] + ["other\n"] + LINES[4:])
        prepared = self.sync()
        self.handle(prepared)
        self.assertEqual(self.check_errors(prepared), [])
        self.edit(prepared, ("Charges the card.", "Charges the card twice."))
        self.assertEqual([e.split(" something")[0] for e in self.check_errors(prepared)],
                         ["U-001 was recorded before", "P-001 was recorded before"])
        self.call("reread", prepared["run"], "P-001", "U-001")
        self.assertEqual(self.check_errors(prepared), [])

    def test_a_property_is_read_again_when_an_answer_it_rests_on_is_open_again(self):
        self.document(CONFIRMED, HOLDS, ("- Related: B-002",
                                         "- Related: B-002\n- Answer: no" + DECIDED),
                      stamp=("P-001", "U-001"))
        self.change(LINES[:3] + ["other\n"] + LINES[4:])
        prepared = self.sync()
        self.handle(prepared)
        text = read(prepared["draft"])
        write(prepared["draft"], re.sub(r"(- Answer: no\n.*\n.*\n- Stamp: )\w+", r"\1pending", text))
        self.assertIn("P-001 was recorded before", self.check_errors(prepared)[0])

    def test_a_violating_item_outside_the_basis_is_followed(self):
        self.document(CONFIRMED, ("- Based on: B-002, U-001", "- Based on: B-001"),
                      stamp=("P-001",))
        self.change(LINES + ["end\n"])
        prepared = self.sync()
        self.assertNotIn("P-001", [a["id"] for a in prepared["affected"]])
        self.handle(prepared)
        self.edit(prepared, ("- Suspected bug: charges twice", "- Withdrawn: fixed"),
                  ("- operations: B-002", "- operations: none (src/)"))
        self.assertIn("P-001 is affected (rests on", self.check_errors(prepared)[0])
        self.change(LINES[:3] + ["other\n"] + LINES[4:])
        self.assertEqual(self.reasons()["P-001"], ["linked"])

    def test_a_property_on_a_property_whose_result_changed_is_read_again(self):
        second = ("## Coverage", "### P-002: No refund twice\n\nFollows from P-001.\n\n"
                                 "- Based on: P-001\n- Kind: state-ordering\n- Tool: Quint\n"
                                 "- Current code: holds\n- Status: confirmed" + DECIDED
                                 + "\n\n## Coverage")
        self.document(HOLDS, second, stamp=("P-002",))
        self.change(LINES[:3] + ["other\n"] + LINES[4:])
        prepared = self.sync()
        self.handle(prepared)
        self.assertEqual(self.check_errors(prepared), [])
        text = read(prepared["draft"])
        self.edit(prepared, HOLDS[::-1])
        self.assertEqual([e[:17] for e in self.check_errors(prepared)], ["P-002 is affected"])
        write(prepared["draft"], text)
        self.call("reread", prepared["run"], "P-002")
        self.edit(prepared, HOLDS[::-1])
        self.assertEqual([e[:25] for e in self.check_errors(prepared)],
                         ["P-002 was recorded before "[:25]])
        self.call("reread", prepared["run"], "P-002")
        self.assertEqual(self.check_errors(prepared), [])

    def test_a_property_is_linked_through_several_unknowns(self):
        self.document(CONFIRMED, HOLDS, ("- Based on: B-002, U-001", "- Based on: U-001"),
                      ("- Related: B-002", "- Related: U-002"),
                      ("## Properties", "### U-002: Second\n\nWhy?\n\n- Ask: Ann\n"
                                        "- Related: B-002, U-001\n\n## Properties"),
                      stamp=("P-001",))
        self.change(LINES[:3] + ["other\n"] + LINES[4:])
        self.assertEqual({i: r for i, r in self.reasons().items() if i[0] in "UP"},
                         {"U-001": ["linked"], "U-002": ["linked"], "P-001": ["linked"]})

    def test_a_property_on_an_intent_that_was_rejected_is_read_again(self):
        self.document(CONFIRMED, HOLDS, ("- Based on: B-002, U-001", "- Based on: I-001"),
                      ("- Status: inferred", "- Status: confirmed" + DECIDED),
                      stamp=("P-001", "I-001"))
        self.change(LINES + ["end\n"])
        prepared = self.sync()
        self.handle(prepared)
        self.assertEqual(self.check_errors(prepared), [])
        text = read(prepared["draft"])
        write(prepared["draft"], re.sub(r"(`src/a.ts:7`\n- Status: )confirmed", r"\1rejected", text))
        self.call("stamp", prepared["run"], "I-001")
        self.assertEqual([e[:17] for e in self.check_errors(prepared)], ["P-001 is affected"])

    def test_a_property_nobody_confirmed_is_not_asked_about_again(self):
        self.document(HOLDS, ("- Based on: B-002, U-001", "- Based on: U-001"))
        self.change(LINES + ["end\n"])
        prepared = self.sync()
        self.handle(prepared)
        self.edit(prepared, ("Charges the card.", "Charges the card once."))
        self.assertEqual(self.check_errors(prepared), [])

    def test_an_answer_about_a_reworded_property_is_read_again(self):
        self.start = self.document(
            CONFIRMED, HOLDS, ("- Based on: B-002, U-001", "- Based on: B-002"),
            ("- Related: B-002", "- Related: P-001\n- Answer: no" + DECIDED),
            stamp=("P-001", "U-001"))
        self.change(LINES + ["end\n"])
        self.ask("violated by B-002", answer="the property should change")
        prepared = self.sync()
        self.handle(prepared)
        self.assertEqual(self.check_errors(prepared), [])
        self.edit(prepared, ("An order is charged at most once.", "An order is charged once."))
        self.call("stamp", prepared["run"], "P-001")
        self.assertEqual([e[:17] for e in self.check_errors(prepared)], ["U-001 is affected"])

    def test_an_answer_about_a_rewritten_item_is_read_again(self):
        self.document(("- Related: B-002", "- Related: B-002\n- Answer: no" + DECIDED),
                      stamp=("U-001",))
        self.change(LINES + ["end\n"])
        prepared = self.sync()
        self.assertNotIn("U-001", [a["id"] for a in prepared["affected"]])
        self.handle(prepared)
        self.assertEqual(self.check_errors(prepared), [])
        self.edit(prepared, ("Holds `pending` or", "Is `pending` or"))
        self.assertEqual(self.check_errors(prepared), [])
        self.edit(prepared, ("Charges the card.", "Charges the card once."))
        self.assertIn("U-001 is affected", self.check_errors(prepared)[0])
        self.call("reread", prepared["run"], "U-001")
        self.assertEqual(self.check_errors(prepared), [])
        self.edit(prepared, ("Charges the card once.", "Charges the card twice."))
        self.assertIn("U-001 was recorded before", self.check_errors(prepared)[0])

    def test_an_item_that_is_not_affected_can_be_recorded(self):
        self.write("src/b.ts", CODE)
        self.commit()
        self.document(("`src/a.ts:7`", "`src/b.ts:7`"))
        self.change(["new\n"] + LINES)
        prepared = self.sync()
        self.assertNotIn("I-001", [a["id"] for a in prepared["affected"]])
        self.assertEqual(self.call("reread", prepared["run"], "I-001"), {"reread": ["I-001"]})

    def test_reread_refuses(self):
        self.document()
        self.assertIn("is not a sync", self.call("reread", self.prepare()["run"], "B-001", code=2))
        self.assertIn("B-009 is not in the draft",
                      self.call("reread", self.sync()["run"], "B-009", code=2))

    def worse(self, *replacements, stamp=("P-001",), start="holds", to="violated by B-002"):
        self.start = self.document(CONFIRMED, (HOLDS[0], "- Current code: " + start),
                                   *replacements, stamp=stamp)
        self.change(LINES[:3] + ["other\n"] + LINES[4:])
        return self.result(to)

    def result(self, to):
        prepared = self.sync()
        self.set_result(prepared, to)
        self.handle(prepared)
        return prepared

    def set_result(self, prepared, to):
        text = read(prepared["draft"])
        write(prepared["draft"], re.sub(r"- Current code: .*", "- Current code: " + to, text))

    def question(self, result, answer="the code is wrong", commit=None):
        line = "Sync question: P-001, %s, from %s" % (result, (commit or self.start)[:12])
        return ("## Properties", "### U-002: Charged twice\n\nIs the code wrong?\n\n%s\n\n- Ask: Ann\n"
                                 "- Related: P-001\n%s\n## Properties"
                % (line, "- Answer: %s%s\n" % (answer, DECIDED) if answer else ""))

    def ask(self, *args, stamp=True, **kwargs):
        prepared = self.prepare()
        self.edit(prepared, self.question(*args, **kwargs))
        if stamp:
            self.call("stamp", prepared["run"], "U-002")
        self.finish(prepared)

    def test_which_results_need_an_answer(self):
        rest = ("- Based on: B-002, U-001", "- Based on: B-001, B-002, U-001")
        both = "violated by B-001, B-002"
        cases = {
            "holds": {"violated by B-002": True, "unknown": True, "holds": False},
            "unknown": {"violated by B-002": True, "holds": False},
            "violated by B-002": {"unknown": True, both: True, "violated by B-001": True,
                                  "holds": False},
            both: {"violated by B-002": False, "violated by B-002, B-001": False},
        }
        original = git(self.repo, "rev-parse", "HEAD")
        for start, results in cases.items():
            git(self.repo, "switch", "-q", "--detach", original)
            prepared = self.worse(rest, start=start)
            for to, needed in results.items():
                with self.subTest(start=start, to=to):
                    self.set_result(prepared, to)
                    self.handle(prepared)
                    errors = self.check_errors(prepared)
                    self.assertEqual(len(errors), int(needed), errors)
                    if needed:
                        self.assertIn("P-001 is confirmed and now " + to, errors[0])

    def test_a_property_nobody_confirmed_needs_no_answer(self):
        self.document(HOLDS)
        self.change(LINES[:3] + ["other\n"] + LINES[4:])
        self.assertEqual(self.check_errors(self.result("violated by B-002")), [])

    def test_a_property_whose_stamp_was_invalid_only_has_that_error(self):
        self.document(CONFIRMED, HOLDS, stamp=("P-001",))
        path = self.path(DOCUMENT)
        write(path, read(path).replace("An order is charged", "Any order is charged"))
        self.change(LINES[:3] + ["other\n"] + LINES[4:])
        self.assertEqual(self.check_errors(self.result("violated by B-002")),
                         ["the text changed after the decision was stamped"])

    def test_a_worse_property_keeps_the_document_at_its_commit(self):
        prepared = self.worse()
        before = read(self.path(DOCUMENT))
        self.call("finish", prepared["run"], code=1)
        self.assertEqual(read(self.path(DOCUMENT)), before)
        self.assertIn("commit: " + self.start, before)

    def test_setting_a_worse_property_back_does_not_avoid_the_question(self):
        prepared = self.worse()
        text = read(prepared["draft"])
        text = re.sub(r"- Status: confirmed\n- By: Ann\n- On: \S+\n- Stamp: \w+\n",
                      "- Status: candidate\n", text)
        write(prepared["draft"], text)
        self.assertIn("needs an answer", self.check_errors(prepared)[0])

    def test_an_answer_counts_for_its_result_only(self):
        self.worse()
        self.ask("violated by B-002")
        self.assertEqual(self.check_errors(self.result("violated by B-002")), [])
        self.assertIn("now unknown", self.check_errors(self.result("unknown"))[0])
        self.assertIn("now violated by B-001, B-002",
                      self.check_errors(self.result("violated by B-001, B-002"))[0])

    def test_an_answer_names_its_items_in_any_order(self):
        self.worse()
        self.ask("violated by B-002, B-001")
        self.assertEqual(self.check_errors(self.result("violated by B-001, B-002")), [])

    def test_what_is_not_an_answer(self):
        self.worse()
        prepared = self.result("violated by B-002")
        self.edit(prepared, self.question("violated by B-002"))
        self.call("stamp", prepared["run"], "U-002")
        self.assertIn("needs an answer", self.check_errors(prepared)[0])

        self.ask("violated by B-002", commit="f" * 40)
        self.assertIn("needs an answer", self.check_errors(self.result("violated by B-002"))[0])

        path = self.path(DOCUMENT)
        write(path, read(path).replace("from " + "f" * 12, "from " + self.start[:12]))
        prepared = self.prepare()
        self.call("stamp", prepared["run"], "U-002")
        self.finish(prepared)
        self.assertEqual(self.check_errors(self.result("violated by B-002")), [])
        asked = read(path)
        for name, change in (("open", (r"- Answer: .*\n- By: .*\n- On: .*\n- Stamp: \w+\n", "")),
                             ("pending", (r"(- Answer: .*\n- By: .*\n- On: .*\n- Stamp: )\w+",
                                          r"\1pending")),
                             ("broken stamp", ("the code is wrong", "the code is right")),
                             ("withdrawn", (r"(- Ask: Ann\n)", r"\1- Withdrawn: fixed\n"))):
            with self.subTest(name=name):
                write(path, re.sub(*change, asked))
                self.assertTrue(any("needs an answer" in m for m in self.check_errors(
                    self.result("violated by B-002"))))

    def test_withdrawing_or_rewording_a_confirmed_property_needs_an_answer(self):
        self.worse(to="holds")
        withdraw = ("- Based on:", "- Withdrawn: removed\n- Based on:")
        reword = ("An order is charged at most once.", "An order is charged once.")

        def errors(change):
            prepared = self.result("holds")
            self.edit(prepared, change)
            self.call("stamp", prepared["run"], "P-001")
            return self.check_errors(prepared)

        self.assertIn("P-001 is confirmed and now withdrawn", errors(withdraw)[0])
        self.assertIn("title or statement changed", errors(reword)[0])
        self.assertIn("title or statement changed",
                      errors(("P-001: Charged at most once", "P-001: Charged once"))[0])
        self.ask("violated by B-002", answer="the property should change")
        self.assertEqual(errors(reword), [])
        for change in (reword, ("P-001: Charged at most once", "P-001: Charged once")):
            prepared = self.result("holds")
            self.edit(prepared, change)
            self.call("stamp", prepared["run"], "P-001")
            for result in ("unknown", "violated by B-001"):
                self.set_result(prepared, result)
                self.assertEqual(self.check_errors(prepared), [])
        self.assertIn("now withdrawn", errors(withdraw)[0])
        path = self.path(DOCUMENT)
        write(path, read(path).replace("P-001, violated by B-002, from", "P-001, withdrawn, from"))
        prepared = self.prepare()
        self.call("stamp", prepared["run"], "U-002")
        self.finish(prepared)
        self.assertEqual(errors(withdraw), [])

    def test_which_questions_allow_another_statement(self):
        self.worse(to="holds")
        self.ask("violated by B-002", answer="the property should change")
        path = self.path(DOCUMENT)
        asked = read(path)
        other = ("## Coverage", "### P-002: Other\n\nOther.\n\n- Based on: B-001\n- Kind: calculation\n"
                                "- Tool: x\n- Current code: holds\n- Status: candidate\n\n## Coverage")
        for name, change in (("about another property", lambda t: t.replace(
                                "question: P-001", "question: P-002").replace(*other)),
                             ("open", lambda t: re.sub(
                                 r"- Answer: .*\n- By: .*\n- On: .*\n- Stamp: \w+\n", "", t))):
            with self.subTest(name=name):
                write(path, change(asked))
                if name != "open":
                    prepared = self.prepare()
                    self.call("stamp", prepared["run"], "U-002")
                    self.call("finish", prepared["run"])
                prepared = self.result("holds")
                self.edit(prepared, ("An order is charged at most once.", "An order is charged once."))
                self.call("stamp", prepared["run"], "P-001")
                self.assertTrue(any("title or statement changed" in e
                                    for e in self.check_errors(prepared)))

    def test_an_open_question_about_another_commit_does_not_hold_the_document(self):
        self.worse(to="holds")
        self.ask("violated by B-002", answer=None, stamp=False, commit="f" * 40)
        self.assertEqual(self.check_errors(self.result("holds")), [])

    def test_a_property_that_only_needs_another_basis_goes_back_to_unconfirmed(self):
        prepared = self.worse(to="holds")
        text = read(prepared["draft"]).replace("- Based on: B-002", "- Based on: B-001, B-002")
        text = re.sub(r"- Status: confirmed\n- By: Ann\n- On: \S+\n- Stamp: \w+\n",
                      "- Status: candidate\n", text)
        write(prepared["draft"], text)
        self.assertEqual(self.check_errors(prepared), [])

    def test_a_question_keeps_a_document_behind_until_it_moves(self):
        self.start = self.document(CONFIRMED, HOLDS, stamp=("P-001",))
        self.write("src/new.ts", "x\n")
        self.commit()
        self.assertEqual(self.entry()["state"], "unaffected")
        for answer in (None, "the code is wrong"):
            with self.subTest(answer=answer):
                if answer:
                    write(self.path(DOCUMENT), re.sub(
                        r"(Sync question.*\n\n- Ask: Ann\n- Related: P-001\n)",
                        r"\1- Answer: %s%s\n" % (answer, DECIDED), read(self.path(DOCUMENT))))
                    prepared = self.prepare()
                    self.call("stamp", prepared["run"], "U-002")
                    self.finish(prepared)
                else:
                    self.ask("violated by B-002", answer=None, stamp=False)
                self.assertEqual(self.entry()["state"], "behind")
                self.assertEqual(self.reasons(), {"P-001": ["question"]})
                prepared = self.sync()
                self.assertEqual(prepared["questions"], [
                    {"id": "U-002", "property": "P-001", "result": "violated by B-002",
                     "answered": bool(answer)}])
                self.assertIn("P-001 is affected (question)", self.check_errors(prepared)[-1])
                if not answer:
                    self.handle(prepared)
                    self.assertEqual([e[:25] for e in self.check_errors(prepared)],
                                     ["U-002 is an open question"])
                    self.edit(prepared, ("- Ask: Ann\n", "- Ask: Ann\n- Withdrawn: fixed\n"))
                    self.assertEqual(self.check_errors(prepared), [])
                    continue
                text = read(prepared["draft"])
                self.edit(prepared, ("- Tool: Quint", "- Tool: TLA+"))
                self.assertEqual(self.check_errors(prepared), [])
                write(prepared["draft"], text)
                self.handle(prepared)
                self.assertEqual(self.check_errors(prepared), [])
        self.finish(prepared)
        self.assertEqual(self.entry()["state"], "unaffected")

    def test_a_withdrawn_question_asks_nothing(self):
        self.start = self.document(CONFIRMED, HOLDS, stamp=("P-001",))
        self.write("src/new.ts", "x\n")
        self.commit()
        self.ask("violated by B-002")
        path = self.path(DOCUMENT)
        write(path, read(path).replace("- Ask: Ann\n", "- Ask: Ann\n- Withdrawn: fixed\n"))
        self.assertEqual(self.entry()["state"], "unaffected")
        self.assertEqual(self.sync()["questions"], [])

    def test_a_malformed_question_is_an_error(self):
        self.start = "a" * 40
        good = self.question("violated by B-009", None)
        self.assertEqual(self.errors(good), [])
        for old, new in (("P-001, violated", "P-999, violated"), ("violated by B-009", "holds"),
                         ("violated by B-009", "violated by B-9")):
            with self.subTest(new=new):
                self.assertError("Sync question: ", (good[0], good[1].replace(old, new)))
        for question in (self.question("holds", None, "short"),
                         ("Charges the card.", "Sync question: P-001, holds, from " + "a" * 12)):
            with self.subTest(question=question):
                self.assertError("Sync question: is not", question)

    def test_an_item_whose_file_was_deleted_can_be_withdrawn(self):
        self.write("src/b.ts", CODE)
        self.commit()
        self.document(("`src/a.ts:7`", "`src/b.ts:7`"))
        os.remove(self.path("src/b.ts"))
        self.commit()
        prepared = self.sync()
        self.handle(prepared)
        self.assertIn("is not a file at commit", self.check_errors(prepared)[0])
        self.edit(prepared, ("- Status: inferred", "- Status: inferred\n- Withdrawn: removed"))
        result = self.call("check", prepared["run"])
        self.assertEqual([u["id"] for u in result["unchecked"]], ["I-001"])
        self.assertNotIn("I-001", result["to_verify"])
        self.finish(prepared)
        self.assertEqual(self.check_errors(self.prepare()), [])

    def squash(self, *replacements, **kwargs):
        self.with_origin()
        git(self.repo, "switch", "-q", "-c", "work")
        cited = self.change(LINES + ["work\n"])
        commit = self.document(*[(old, new % cited if "%s" in new else new)
                                 for old, new in replacements], **kwargs)
        git(self.repo, "switch", "-q", "main")
        git(self.repo, "merge", "-q", "--squash", "work")
        self.commit("squashed (#4)")
        git(self.repo, "push", "-q", "origin", "main")
        git(self.repo, "fetch", "-q", "origin")
        return commit

    def test_a_squash_merged_document_moves_without_edits(self):
        intent = ("- Status: inferred", "- Status: confirmed" + DECIDED)
        commit = self.squash(("`src/a.ts:7`", "`%s`"), intent, stamp=("I-001",))
        self.assertEqual(self.summary(),
                         DOCUMENT + ": up to date, but commit %s is not in the history\n" % commit[:12])
        prepared = self.sync()
        self.assertEqual((prepared["state"], prepared["affected"]), ("detached", []))
        self.assertEqual([u["id"] for u in self.call("check", prepared["run"])["unchecked"]],
                         ["I-001"])
        self.finish(prepared)
        self.assertEqual(self.entry()["state"], "current")
        self.assertEqual(self.check_errors(self.prepare()), [])

    def test_without_the_old_commit_everything_is_read_again(self):
        self.squash(("## Unknowns", "### I-002: Settled\n\nAn old guess.\n\n- Evidence: `src/a.ts:8`\n"
                                    "- Status: inferred\n- Withdrawn: settled\n\n## Unknowns"))
        clone = os.path.join(self.tmp, "clone")
        git(self.tmp, "clone", "-q", "--single-branch",
            "file://" + os.path.join(self.tmp, "origin.git"), clone)
        self.assertRegex(self.summary(clone), "cannot compare: commit .* is not in this clone\n")
        prepared = self.sync(cwd=clone)
        self.assertEqual((prepared["state"], prepared["commit_available"]), ("unavailable", True))
        self.assertEqual({a["id"]: a["reasons"] for a in prepared["affected"]},
                         {"B-001": ["citation"], "B-002": ["citation"], "I-001": ["citation"],
                          "U-001": ["linked"], "P-001": ["linked"]})
        self.assertEqual({c["state"] for c in prepared["citations"]}, {"unknown"})
        self.assertIn("- Evidence: `src/a.ts:1-3`\n", read(prepared["draft"]))
        self.call("reread", prepared["run"], *[a["id"] for a in prepared["affected"]], cwd=clone)
        self.call("finish", prepared["run"], cwd=clone)
        self.assertEqual(self.summary(clone), DOCUMENT + ": up to date\n")


if __name__ == "__main__":
    unittest.main()
