import os
import tempfile
import unittest

from helpers import git, run, run_json, script
from helpers import write as write_file

SCRIPT = script("scripts", "scope.py")


def write(repo, path, text):
    write_file(os.path.join(repo, path), text)


class ScopeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        seed = os.path.join(self.tmp.name, "seed")
        os.mkdir(seed)
        git(seed, "init", "-q")
        write(seed, "a.txt", "one\ntwo\nthree\n")
        write(seed, "old.txt", "keep\nthis\nfile\n")
        write(seed, "gone.txt", "bye\n")
        git(seed, "add", ".")
        git(seed, "commit", "-q", "-m", "init")
        self.bare = os.path.join(self.tmp.name, "origin.git")
        git(self.tmp.name, "clone", "-q", "--bare", seed, self.bare)
        self.repo = os.path.join(self.tmp.name, "work")
        git(self.tmp.name, "clone", "-q", self.bare, self.repo)
        self.main_commit = git(self.repo, "rev-parse", "HEAD")

    def run_scope(self, *args, cwd=None):
        return run(SCRIPT, *args, cwd=cwd or self.repo)

    def scope(self, *args):
        return run_json(self, SCRIPT, *args, cwd=self.repo)

    def files(self, result):
        return {f["path"]: f for f in result["files"]}

    def test_task_branch_uses_the_merge_base(self):
        git(self.repo, "checkout", "-q", "-b", "feat/1-x")
        write(self.repo, "a.txt", "one\nTWO\nthree\nfour\n")
        git(self.repo, "commit", "-qam", "change")
        r = self.scope()
        self.assertEqual((r["base"], r["base_source"], r["default_branch"], r["head"]),
                         (self.main_commit, "merge-base", "main", "feat/1-x"))
        self.assertEqual(self.files(r)["a.txt"]["hunks"], [[2, 1], [4, 1]])
        self.assertEqual(r["warnings"], [])

    def test_default_branch_uses_head(self):
        write(self.repo, "a.txt", "zero\none\ntwo\nthree\n")
        r = self.scope()
        self.assertEqual((r["base"], r["base_source"]), (self.main_commit, "head"))
        self.assertEqual(self.files(r)["a.txt"]["hunks"], [[1, 1]])

    def test_a_pure_deletion_has_no_hunk(self):
        write(self.repo, "a.txt", "one\nthree\n")
        self.assertEqual(self.files(self.scope())["a.txt"]["hunks"], [])

    def test_staged_and_unstaged_changes_in_one_file(self):
        write(self.repo, "a.txt", "ONE\ntwo\nthree\n")
        git(self.repo, "add", "a.txt")
        write(self.repo, "a.txt", "ONE\ntwo\nTHREE\n")
        self.assertEqual(self.files(self.scope())["a.txt"]["hunks"], [[1, 1], [3, 1]])

    def test_rename_deletion_untracked_and_non_ascii_names(self):
        git(self.repo, "mv", "old.txt", "new name.txt")
        git(self.repo, "rm", "-q", "gone.txt")
        write(self.repo, "日本語.txt", "x\n")
        git(self.repo, "add", "日本語.txt")
        write(self.repo, "untracked.txt", "u\n")
        write(self.repo, ".gitignore", "ignored.txt\n")
        write(self.repo, "ignored.txt", "i\n")
        files = self.files(self.scope())
        self.assertEqual((files["new name.txt"]["status"], files["new name.txt"]["old_path"]),
                         ("R", "old.txt"))
        self.assertEqual((files["gone.txt"]["status"], files["gone.txt"]["hunks"]), ("D", []))
        self.assertEqual(files["日本語.txt"]["hunks"], [[1, 1]])
        self.assertEqual(sorted(self.scope()["untracked"]), [".gitignore", "untracked.txt"])

    def test_binary_file_has_no_hunks(self):
        with open(os.path.join(self.repo, "blob.bin"), "wb") as f:
            f.write(b"\0\1\2")
        git(self.repo, "add", "blob.bin")
        entry = self.files(self.scope())["blob.bin"]
        self.assertEqual((entry["binary"], entry["hunks"]), (True, []))

    def test_given_base(self):
        write(self.repo, "a.txt", "changed\n")
        git(self.repo, "commit", "-qam", "second")
        r = self.scope("--base", self.main_commit)
        self.assertEqual((r["base"], r["base_source"]), (self.main_commit, "given"))
        self.assertIn("a.txt", self.files(r))

    def test_given_head_compares_two_commits_only(self):
        git(self.repo, "checkout", "-q", "-b", "feat/2-y")
        git(self.repo, "mv", "old.txt", "renamed.txt")
        git(self.repo, "rm", "-q", "gone.txt")
        self.commit({"a.txt": "one\nTWO\nthree\n", "m.py": "# note\n"})
        head_commit = git(self.repo, "rev-parse", "HEAD")
        write(self.repo, "a.txt", "uncommitted\n")
        git(self.repo, "rm", "-q", "m.py")
        write(self.repo, "untracked.py", "x = 1\n")
        r = self.scope("--base", self.main_commit, "--head", "HEAD")
        files = self.files(r)
        self.assertEqual(sorted(files), ["a.txt", "gone.txt", "m.py", "renamed.txt"])
        self.assertEqual(files["a.txt"]["hunks"], [[2, 1]])
        self.assertEqual(r["kinds"]["m.py"], {"added": ["comment"], "deleted": []})
        self.assertEqual((files["renamed.txt"]["status"], files["renamed.txt"]["old_path"]),
                         ("R", "old.txt"))
        self.assertEqual(files["gone.txt"]["status"], "D")
        self.assertEqual((r["untracked"], r["head_commit"], r["head"]),
                         ([], head_commit, "feat/2-y"))
        self.assertIsNone(self.scope()["head_commit"])

    def test_misplaced_or_unknown_head(self):
        for args in (["--head", "HEAD"], ["--head", "HEAD", "--base", "HEAD"]):
            result = self.run_scope(*args)
            self.assertEqual((result.returncode, result.stdout), (2, ""))
        result = self.run_scope("--base", "HEAD", "--head", "no-such-rev")
        self.assertEqual((result.returncode, result.stdout), (1, ""))

    def test_warnings(self):
        git(self.repo, "checkout", "-q", "-b", "parent")
        git(self.repo, "checkout", "-q", "-b", "child", "--track", "parent")
        self.assertEqual(self.scope()["warnings"], ["upstream_not_default"])
        git(self.repo, "checkout", "-q", "--detach")
        self.assertEqual(self.scope()["warnings"], ["detached"])
        self.assertEqual(self.scope("--base", "HEAD")["warnings"], [])

    def test_a_pushed_task_branch_has_no_warning(self):
        git(self.repo, "checkout", "-q", "-b", "feat/1-x")
        git(self.repo, "push", "-q", "-u", "origin", "feat/1-x")
        self.assertEqual(self.scope()["warnings"], [])

    def commit(self, files):
        for path, text in files.items():
            write(self.repo, path, text)
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "base")

    def kinds(self):
        return self.scope()["kinds"]

    def test_kinds_of_comment_edits_and_deletions(self):
        self.commit({"edit.py": "# old\nvalue = 1\n", "drop_comment.py": "a = 1\n# gone\n",
                     "drop_code.py": "a = 1\nb = 2\n"})
        write(self.repo, "edit.py", "# new\nvalue = 1\n")
        write(self.repo, "drop_comment.py", "a = 1\n")
        write(self.repo, "drop_code.py", "a = 1\n")
        git(self.repo, "rm", "-q", "gone.txt")
        r = self.scope()
        self.assertEqual(r["kinds"]["edit.py"], {"added": ["comment"], "deleted": ["comment"]})
        self.assertEqual(r["kinds"]["drop_comment.py"], {"added": [], "deleted": ["comment"]})
        self.assertEqual(r["kinds"]["drop_code.py"], {"added": [], "deleted": ["code"]})
        self.assertEqual(r["kinds"]["gone.txt"], {"added": [], "deleted": ["code"]})
        gone = self.files(r)["gone.txt"]
        self.assertEqual((gone["hunks"], gone["binary"]), ([], False))

    def test_kinds_of_test_files_and_mixed_changes(self):
        self.commit({"tests/test_code.py": "def test():\n    pass\n",
                     "tests/test_note.py": "def test():\n    pass\n",
                     "mixed.py": "a = 1\n", "x.zzz": "a\n"})
        write(self.repo, "tests/test_code.py", "def test():\n    assert True\n")
        write(self.repo, "tests/test_note.py", "def test():\n    # why\n    pass\n")
        write(self.repo, "mixed.py", "# note\na = 2\n")
        write(self.repo, "x.zzz", "a\n# hi\n")
        kinds = self.kinds()
        self.assertEqual(kinds["tests/test_code.py"], {"added": ["test"], "deleted": ["test"]})
        self.assertEqual(kinds["tests/test_note.py"], {"added": ["comment"], "deleted": []})
        self.assertEqual(kinds["mixed.py"], {"added": ["code", "comment"], "deleted": ["code"]})
        self.assertEqual(kinds["x.zzz"], {"added": ["code"], "deleted": []})

    def test_lines_that_look_like_comments_or_headers(self):
        added = {"a.c": ("#include <x.h>\n", "code"), "b.go": ("*p = x\n", "code"),
                 "c.css": ("* { margin: 0 }\n", "code"), "d.go": ("//go:build linux\n", "code"),
                 "e.py": ("#!/usr/bin/env python3\n", "code"), "f.c": ("++i;\n", "code"),
                 "g_test.go": ("//go:build linux\n", "code"), "h.ts": (" * text\n", "comment"),
                 "k.rs": ("/// Doc test\n", "code"), "l.py": ("# type: ignore\n", "code"),
                 "m.js": ("/** @type {X} */ const x = 1;\n", "code"),
                 "n.js": ("/* closed */\n", "comment"),
                 "o.js": ("/* a */ x = 1; /* b */\n", "code"), "p.c": ("// x */ int y;\n", "code"),
                 "q.test.ts": ("/** @type {X} */ const x = 1;\n", "test"),
                 "r.js": ("/* a */ /* eslint-disable */\n", "code"),
                 "s.test.js": (" */ /* eslint-disable-next-line */\n", "code"),
                 "t.html": ("<!-- a --> <!-- prettier-ignore -->\n", "code"),
                 "u.php": ("# old */ $y = 1;\n", "code"), "v.sql": ("-- old */ select 1;\n", "code"),
                 "w.py": ("# matches src/**/*.py\n", "comment"),
                 "y.lua": ("-- old ]] y = 1\n", "code"), "z.lua": ("--[[ note ]]\n", "comment"),
                 "x.test.js": ("/* a */ // eslint-disable-line\n", "code"),
                 "ab.ts": ("/** @ts-ignore */\n", "code"), "ac.ts": ("/* a */ /** @ts-expect-error */\n", "code"),
                 "i.md": ("# Heading\n", "doc")}
        self.commit(dict({path: "" for path in added}, **{"j.sql": "-- x\nselect 1;\n"}))
        for path, (text, _) in added.items():
            write(self.repo, path, text)
        write(self.repo, "j.sql", "select 1;\n")
        kinds = self.kinds()
        for path, (_, kind) in added.items():
            with self.subTest(path=path):
                self.assertEqual(kinds[path], {"added": [kind], "deleted": []})
        self.assertEqual(kinds["j.sql"], {"added": [], "deleted": ["comment"]})

    def test_kinds_of_config_files(self):
        self.commit({"settings.yaml": "a: 1\n", "package.json": "{}\n"})
        write(self.repo, "settings.yaml", "a: 2\n# why\n")
        write(self.repo, "package.json", '{"a": 1}\n')
        kinds = self.kinds()
        self.assertEqual(kinds["settings.yaml"],
                         {"added": ["comment", "config"], "deleted": ["config"]})
        self.assertEqual(kinds["package.json"], {"added": ["config"], "deleted": ["config"]})

    def test_a_binary_or_mode_only_change_reports_its_file_kind(self):
        with open(os.path.join(self.repo, "blob.bin"), "wb") as f:
            f.write(b"\0\1\2")
        git(self.repo, "add", "blob.bin")
        os.chmod(os.path.join(self.repo, "a.txt"), 0o755)
        kinds = self.kinds()
        self.assertEqual(kinds["blob.bin"], {"added": ["code"], "deleted": []})
        self.assertEqual(kinds["a.txt"], {"added": ["code"], "deleted": []})

    def test_a_pure_rename_reports_both_file_kinds(self):
        git(self.repo, "mv", "old.txt", "renamed.md")
        self.assertEqual(self.kinds()["renamed.md"], {"added": ["doc"], "deleted": ["code"]})

    def test_a_path_both_deleted_and_untracked_gets_the_union(self):
        self.commit({"x.py": "a = 1\n"})
        git(self.repo, "rm", "-q", "--cached", "x.py")
        write(self.repo, "x.py", "# note\n")
        self.assertEqual(self.kinds()["x.py"], {"added": ["comment"], "deleted": ["code"]})

    def test_kinds_of_untracked_files(self):
        write(self.repo, "u.py", "# c\nx = 1\n")
        with open(os.path.join(self.repo, "u.bin"), "wb") as f:
            f.write(b"\0\1")
        os.mkdir(os.path.join(self.repo, "dir"))
        os.symlink("dir", os.path.join(self.repo, "link"))
        write(self.repo, "big.py", "# c\n" * (1024 * 1024))
        kinds = self.kinds()
        self.assertEqual(kinds["big.py"], {"added": ["code"], "deleted": []})
        self.assertEqual(kinds["u.py"], {"added": ["code", "comment"], "deleted": []})
        self.assertEqual(kinds["u.bin"], {"added": ["code"], "deleted": []})
        self.assertEqual(kinds["link"], {"added": ["code"], "deleted": []})

    def test_errors(self):
        outside = os.path.join(self.tmp.name, "plain")
        os.mkdir(outside)
        result = self.run_scope(cwd=outside)
        self.assertEqual((result.returncode, result.stdout), (1, ""))

        git(self.repo, "checkout", "-q", "--orphan", "unrelated")
        git(self.repo, "commit", "-q", "-m", "orphan")
        result = self.run_scope()
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("merge-base", result.stderr)

        git(self.repo, "remote", "set-url", "origin", os.path.join(self.tmp.name, "missing.git"))
        git(self.repo, "remote", "set-head", "origin", "-d")
        result = self.run_scope()
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("--base", result.stderr)
        r = self.scope("--base", "HEAD")
        self.assertEqual((r["base_source"], r["default_branch"]), ("given", None))

    def task_branch(self):
        git(self.repo, "checkout", "-q", "-b", "feat/1-x")
        self.commit({"a.txt": "one\nTWO\nthree\n"})

    def test_default_branch_is_asked_from_origin_without_origin_head(self):
        git(self.repo, "remote", "set-head", "origin", "-d")
        self.task_branch()
        r = self.scope()
        self.assertEqual((r["base"], r["base_source"], r["default_branch"]),
                         (self.main_commit, "merge-base", "main"))

    def test_a_given_base_leaves_the_default_branch_unresolved(self):
        self.assertIsNone(self.scope("--base", "HEAD")["default_branch"])

    def test_origin_wins_over_a_stale_origin_head(self):
        git(self.repo, "branch", "-q", "old")
        git(self.repo, "push", "-q", "origin", "old")
        git(self.repo, "remote", "set-head", "origin", "old")
        self.assertEqual(self.scope()["default_branch"], "main")

    def test_unreachable_origin_falls_back_to_origin_head(self):
        git(self.repo, "remote", "set-url", "origin", os.path.join(self.tmp.name, "missing.git"))
        self.task_branch()
        r = self.scope()
        self.assertEqual((r["base"], r["default_branch"]), (self.main_commit, "main"))

    def test_an_unfetched_default_branch_says_to_fetch(self):
        git(self.bare, "branch", "trunk", "main")
        git(self.bare, "symbolic-ref", "HEAD", "refs/heads/trunk")
        self.task_branch()
        result = self.run_scope()
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("origin/trunk", result.stderr)
        self.assertIn("fetch", result.stderr)


if __name__ == "__main__":
    unittest.main()
