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
        bare = os.path.join(self.tmp.name, "origin.git")
        git(self.tmp.name, "clone", "-q", "--bare", seed, bare)
        self.repo = os.path.join(self.tmp.name, "work")
        git(self.tmp.name, "clone", "-q", bare, self.repo)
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

        git(self.repo, "remote", "set-head", "origin", "-d")
        result = self.run_scope()
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("origin/HEAD", result.stderr)
        self.assertEqual(self.scope("--base", "HEAD")["base_source"], "given")


if __name__ == "__main__":
    unittest.main()
