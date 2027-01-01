import os
import subprocess
import tempfile
import unittest

from helpers import git, repo_with_worktree, run, run_json, script, write

CHECK = script("skills", "exit", "scripts", "worktree_check.py")


class CheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.main, self.wt = repo_with_worktree(self.tmp, gitignore=".env\n")

    def linked(self, name="foo", branch="worktree-foo"):
        path = os.path.join(self.main, ".claude", "worktrees", name)
        git(self.main, "worktree", "add", "-q", "-b", branch, path)
        return path

    def commit(self, worktree, subject="work"):
        git(worktree, "commit", "-q", "--allow-empty", "-m", subject)
        return git(worktree, "log", "-1", "--format=%h %s")

    def needs_case_insensitive_refs(self):
        try:
            git(self.main, "rev-parse", "--verify", "--quiet", "refs/heads/MAIN")
        except subprocess.CalledProcessError:
            self.skipTest("git tells the case of branch names apart here")

    def check(self, worktree):
        return run_json(self, CHECK, cwd=worktree)

    def test_clean_worktree(self):
        out = self.check(self.wt)
        self.assertEqual(out, {"worktree": self.wt, "main": self.main, "name": None, "branch": "work",
                               "worktree_branch": None, "dirty": [], "submodules": [],
                               "lost": []})

    def test_lists_untracked_files_even_when_status_hides_them(self):
        git(self.main, "config", "status.showUntrackedFiles", "no")
        write(os.path.join(self.wt, "new", "file.txt"), "x\n")
        write(os.path.join(self.wt, "README.md"), "changed\n")
        self.assertEqual(self.check(self.wt)["dirty"],
                         [" M README.md", "?? new/file.txt"])

    def test_ignored_files_are_not_dirty(self):
        write(os.path.join(self.wt, ".env"), "A=1\n")
        self.assertEqual(self.check(self.wt)["dirty"], [])

    def test_lists_initialised_submodules(self):
        sub = os.path.join(self.tmp, "sub")
        os.makedirs(sub)
        git(sub, "init", "-q")
        git(sub, "commit", "-q", "--allow-empty", "-m", "sub")
        git(self.wt, "-c", "protocol.file.allow=always", "submodule", "add", "-q", sub, "lib")
        submodules = self.check(self.wt)["submodules"]
        self.assertEqual(len(submodules), 1)
        self.assertIn(" lib", submodules[0])
        git(self.wt, "submodule", "deinit", "-q", "-f", "lib")
        self.assertEqual(len(self.check(self.wt)["submodules"]), 1)

    def test_refuses_the_main_worktree_and_a_detached_head(self):
        self.assertEqual(run(CHECK, cwd=self.main).returncode, 1)
        git(self.wt, "checkout", "-q", "--detach")
        self.assertEqual(run(CHECK, cwd=self.wt).returncode, 1)

    def test_names_a_worktree_under_claude_worktrees_and_its_branch(self):
        out = self.check(self.linked())
        self.assertEqual((out["main"], out["name"], out["worktree_branch"], out["lost"]),
                         (self.main, "foo", "worktree-foo", []))

    def test_a_deeper_path_has_no_name(self):
        out = self.check(self.linked("feat/x", "worktree-x"))
        self.assertEqual((out["name"], out["worktree_branch"], out["lost"]), (None, None, []))

    def test_lists_commits_only_the_worktree_branch_has(self):
        wt = self.linked()
        commit = self.commit(wt)
        self.assertEqual(self.check(wt)["lost"], [commit])

    def test_commits_another_local_branch_has_are_not_lost(self):
        wt = self.linked()
        self.commit(wt)
        git(wt, "branch", "copy")
        self.assertEqual(self.check(wt)["lost"], [])

    def test_commits_a_remote_tracking_branch_has_are_not_lost(self):
        wt = self.linked()
        self.commit(wt)
        git(wt, "update-ref", "refs/remotes/origin/worktree-foo", "HEAD")
        self.assertEqual(self.check(wt)["lost"], [])

    def test_lists_commits_of_the_worktree_branch_while_a_task_branch_is_checked_out(self):
        wt = self.linked()
        commit = self.commit(wt)
        git(wt, "switch", "-q", "-c", "task", "main")
        self.commit(wt, "task work")
        out = self.check(wt)
        self.assertEqual((out["branch"], out["lost"]), ("task", [commit]))

    def test_a_renamed_worktree_branch_loses_nothing(self):
        wt = self.linked()
        self.commit(wt)
        git(wt, "branch", "-m", "task")
        out = self.check(wt)
        self.assertEqual((out["name"], out["worktree_branch"], out["lost"]), ("foo", None, []))

    def test_finds_the_worktree_branch_when_git_resolves_another_case_to_it(self):
        self.needs_case_insensitive_refs()
        wt = self.linked("Foo", "worktree-foo")
        commit = self.commit(wt)
        out = self.check(wt)
        self.assertEqual((out["worktree_branch"], out["lost"]), ("worktree-foo", [commit]))

    def test_a_branch_checked_out_in_another_case_is_the_worktree_branch(self):
        self.needs_case_insensitive_refs()
        wt = self.linked("Foo", "worktree-foo")
        git(wt, "switch", "-q", "worktree-Foo")
        out = self.check(wt)
        self.assertEqual((out["branch"], out["worktree_branch"]), ("worktree-foo", "worktree-foo"))

    def test_a_branch_git_tells_apart_by_case_is_not_the_worktree_branch(self):
        wt = self.linked("Foo", "task")
        git(self.main, "branch", "worktree-foo")
        # git matches the name of a packed ref exactly, also on macOS.
        git(self.main, "pack-refs", "--all")
        self.assertIsNone(self.check(wt)["worktree_branch"])

    def test_names_a_worktree_when_the_worktrees_directory_is_a_symlink(self):
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        os.makedirs(os.path.join(self.main, ".claude"))
        os.symlink(elsewhere, os.path.join(self.main, ".claude", "worktrees"))
        self.assertEqual(self.check(self.linked())["name"], "foo")

    def test_prefers_the_exact_worktree_branch_over_one_that_differs_only_in_case(self):
        git(self.main, "branch", "worktree-Foo")
        # Two loose refs that differ only in case are one file on macOS.
        git(self.main, "pack-refs", "--all")
        self.assertEqual(self.check(self.linked())["worktree_branch"], "worktree-foo")


if __name__ == "__main__":
    unittest.main()
