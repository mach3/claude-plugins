import json
import os
import tempfile
import unittest

from helpers import git, repo_with_worktree, run, run_json, script, write

CHECK = script("skills", "exit", "scripts", "worktree_check.py")
REMOVE = script("skills", "exit", "bin", "worktree_remove.py")


class ExitTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.main, self.wt = repo_with_worktree(self.tmp, gitignore=".env\n")

    def commit(self, name="a.txt"):
        write(os.path.join(self.wt, name), "x\n")
        git(self.wt, "add", name)
        git(self.wt, "commit", "-q", "-m", "add %s" % name)

    def push_upstream(self):
        remote = os.path.join(self.tmp, "remote.git")
        git(self.tmp, "init", "-q", "--bare", remote)
        git(self.main, "remote", "add", "origin", remote)
        self.commit()
        git(self.wt, "push", "-q", "-u", "origin", "work")

    def remove(self, path=None, branch="work", cwd=None):
        return run(REMOVE, path or self.wt, branch, cwd=cwd or self.main)

    def removed(self):
        return run_json(self, REMOVE, self.wt, "work", cwd=self.main)

    def branches(self):
        return git(self.main, "for-each-ref", "--format=%(refname:short)", "refs/heads").split("\n")

    def assert_kept(self):
        self.assertTrue(os.path.isdir(self.wt))
        self.assertIn("work", self.branches())

    def assert_removed(self):
        self.assertFalse(os.path.exists(self.wt))
        self.assertNotIn("work", self.branches())


class CheckTest(ExitTest):
    def test_clean_worktree(self):
        out = run_json(self, CHECK, cwd=self.wt)
        self.assertEqual(out, {"worktree": self.wt, "branch": "work", "dirty": [], "submodules": []})

    def test_lists_untracked_files_even_when_status_hides_them(self):
        git(self.main, "config", "status.showUntrackedFiles", "no")
        write(os.path.join(self.wt, "new", "file.txt"), "x\n")
        write(os.path.join(self.wt, "README.md"), "changed\n")
        self.assertEqual(run_json(self, CHECK, cwd=self.wt)["dirty"],
                         [" M README.md", "?? new/file.txt"])

    def test_ignored_files_are_not_dirty(self):
        write(os.path.join(self.wt, ".env"), "A=1\n")
        self.assertEqual(run_json(self, CHECK, cwd=self.wt)["dirty"], [])

    def test_lists_initialised_submodules(self):
        sub = os.path.join(self.tmp, "sub")
        os.makedirs(sub)
        git(sub, "init", "-q")
        git(sub, "commit", "-q", "--allow-empty", "-m", "sub")
        git(self.wt, "-c", "protocol.file.allow=always", "submodule", "add", "-q", sub, "lib")
        submodules = run_json(self, CHECK, cwd=self.wt)["submodules"]
        self.assertEqual(len(submodules), 1)
        self.assertIn(" lib", submodules[0])
        git(self.wt, "submodule", "deinit", "-q", "-f", "lib")
        self.assertEqual(len(run_json(self, CHECK, cwd=self.wt)["submodules"]), 1)

    def test_refuses_the_main_worktree_and_a_detached_head(self):
        self.assertEqual(run(CHECK, cwd=self.main).returncode, 1)
        git(self.wt, "checkout", "-q", "--detach")
        self.assertEqual(run(CHECK, cwd=self.wt).returncode, 1)


class RemoveTest(ExitTest):
    def test_removes_a_merged_clean_worktree_and_its_branch(self):
        self.commit()
        git(self.main, "merge", "-q", "work")
        write(os.path.join(self.wt, ".env"), "A=1\n")
        out = self.removed()
        self.assertEqual(out, {"worktree": self.wt, "branch": "work", "reference": "HEAD",
                               "errors": []})
        self.assert_removed()

    def test_refuses_a_dirty_worktree_even_when_status_hides_untracked_files(self):
        git(self.main, "config", "status.showUntrackedFiles", "no")
        write(os.path.join(self.wt, "new.txt"), "x\n")
        r = self.remove()
        self.assertEqual(r.returncode, 1)
        self.assertIn("new.txt", r.stderr)
        self.assert_kept()

    def test_refuses_unmerged_commits_and_names_them(self):
        self.commit()
        r = self.remove()
        self.assertEqual(r.returncode, 1)
        self.assertIn("add a.txt", r.stderr)
        self.assert_kept()

    def test_judges_against_the_upstream_when_it_exists(self):
        self.push_upstream()
        out = self.removed()
        self.assertEqual((out["reference"], out["errors"]), ("refs/remotes/origin/work", []))
        self.assert_removed()

    def test_falls_back_to_head_when_the_upstream_ref_is_gone(self):
        self.push_upstream()
        git(self.main, "update-ref", "-d", "refs/remotes/origin/work")
        r = self.remove()
        self.assertEqual(r.returncode, 1)
        self.assertIn("HEAD", r.stderr)
        self.assert_kept()

    def test_reports_a_worktree_git_unregistered_but_could_not_delete(self):
        self.commit("d/f.txt")
        git(self.main, "merge", "-q", "work")
        locked_dir = os.path.join(self.wt, "d")
        os.chmod(locked_dir, 0o555)
        self.addCleanup(os.chmod, locked_dir, 0o755)
        r = self.remove()
        self.assertEqual(r.returncode, 1)
        self.assertIn("no longer a registered worktree", r.stdout)
        self.assertIn("work", self.branches())

    def test_reports_a_partial_removal_as_one_git_worktree_remove_error(self):
        self.commit("d/f.txt")
        git(self.main, "merge", "-q", "work")
        locked_dir = os.path.join(self.wt, "d")
        os.chmod(locked_dir, 0o555)
        self.addCleanup(os.chmod, locked_dir, 0o755)
        errors = json.loads(self.remove().stdout)["errors"]
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].startswith("git worktree remove: "))
        self.assertIn("no longer a registered worktree", errors[0])

    def test_leaves_a_locked_worktree(self):
        git(self.main, "worktree", "lock", self.wt)
        r = self.remove()
        self.assertEqual(r.returncode, 1)
        self.assert_kept()

    def test_refuses_targets_other_than_a_linked_worktree_on_its_branch(self):
        cases = {
            "not listed": (os.path.join(self.tmp, "elsewhere"), "work", self.main),
            "main worktree": (self.main, "main", self.wt),
            "other branch": (self.wt, "main", self.main),
            "current worktree": (self.wt, "work", self.wt),
        }
        for kind, (path, branch, cwd) in cases.items():
            with self.subTest(kind=kind):
                self.assertEqual(self.remove(path, branch, cwd).returncode, 1)
                self.assert_kept()
                self.assertTrue(os.path.isdir(self.main))


if __name__ == "__main__":
    unittest.main()
