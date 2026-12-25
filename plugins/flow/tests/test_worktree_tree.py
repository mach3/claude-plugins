import os
import tempfile
import unittest

from helpers import git, run, run_json, script, write

SCRIPT = script("skills", "polish", "scripts", "worktree_tree.py")


class WorktreeTreeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.root = os.path.join(self.tmp, "project")
        os.mkdir(self.root)
        git(self.root, "init")
        self.write("src/a.py", "a = 1\n")
        self.write("src/b.py", "b = 1\n")
        self.write("gone.py", "gone\n")
        self.write(".gitignore", "*.secret\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "init")

    def write(self, rel, text, root=None):
        write(os.path.join(root or self.root, rel), text)

    def tree(self, *paths, cwd=None):
        return run_json(self, SCRIPT, *paths, cwd=cwd or self.root)["tree"]

    def names(self, tree):
        return git(self.root, "ls-tree", "-r", "--name-only", tree).split("\n")

    def assert_fails(self, code, *args, cwd=None):
        result = run(SCRIPT, *args, cwd=cwd or self.root)
        self.assertEqual((result.returncode, result.stdout), (code, ""))
        self.assertTrue(result.stderr.strip())

    def test_holds_edits_deletions_and_only_the_untracked_files_passed(self):
        self.write("src/a.py", "a = 2\n")
        os.remove(os.path.join(self.root, "gone.py"))
        self.write("new.py", "new\n")
        self.write("private.txt", "token\n")
        tree = self.tree("new.py")
        self.assertEqual(self.names(tree), [".gitignore", "new.py", "src/a.py", "src/b.py"])
        self.assertEqual(git(self.root, "show", tree + ":src/a.py"), "a = 2")

    def test_real_index_status_and_refs_do_not_change(self):
        self.write("src/a.py", "staged\n")
        git(self.root, "add", "src/a.py")
        self.write("src/a.py", "unstaged\n")
        self.write("new.py", "new\n")
        status = git(self.root, "status", "--porcelain")
        index = self.index_bytes()
        refs = git(self.root, "show-ref", "--head")
        tree = self.tree("new.py")
        self.assertEqual(self.index_bytes(), index)
        self.assertEqual(git(self.root, "status", "--porcelain"), status)
        self.assertEqual(git(self.root, "show-ref", "--head"), refs)
        self.assertEqual(git(self.root, "show", tree + ":src/a.py"), "unstaged")

    def index_bytes(self):
        with open(os.path.join(self.root, ".git", "index"), "rb") as f:
            return f.read()

    def test_same_tree_from_a_subdirectory_and_from_a_linked_worktree(self):
        linked = os.path.join(self.tmp, "linked")
        git(self.root, "worktree", "add", linked)
        for root in (self.root, linked):
            self.write("src/a.py", "a = 2\n", root)
            self.write("src/new.py", "new\n", root)
        expected = self.tree("src/new.py")
        self.assertIn("src/new.py", self.names(expected))
        for cwd in (os.path.join(self.root, "src"), linked, os.path.join(linked, "src")):
            with self.subTest(cwd=cwd):
                self.assertEqual(self.tree("src/new.py", cwd=cwd), expected)

    def test_skips_a_missing_path_and_takes_wildcards_literally(self):
        for name in ("x*.py", "xy.py", "[ab].txt", "a.txt"):
            self.write(name, name + "\n")
        names = self.names(self.tree("missing.py", "x*.py", "[ab].txt"))
        self.assertIn("x*.py", names)
        self.assertIn("[ab].txt", names)
        self.assertNotIn("xy.py", names)
        self.assertNotIn("a.txt", names)

    def test_same_size_edit_in_the_second_the_index_was_written_is_recorded(self):
        path = os.path.join(self.root, "src", "a.py")
        index = os.path.join(self.root, ".git", "index")
        os.utime(path, (1000000000, 1000000000))
        git(self.root, "update-index", "--refresh")
        os.utime(index, (1000000000, 1000000000))
        self.write("src/a.py", "a = 2\n")
        os.utime(path, (1000000000, 1000000000))
        self.assertEqual(git(self.root, "show", self.tree() + ":src/a.py"), "a = 2")

    def test_errors_print_no_json(self):
        self.assert_fails(1, cwd=self.tmp)
        self.write("key.secret", "token\n")
        self.assert_fails(1, "key.secret")
        self.assert_fails(2, "--all")
        self.assert_fails(2, "")


if __name__ == "__main__":
    unittest.main()
