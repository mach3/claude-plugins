import os
import tempfile
import unittest

from helpers import git, run, run_json, script, write

BRANCH_SYNC = script("scripts", "branch_sync.py")


class BranchSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = self.tmp.name
        self.origin = os.path.join(base, "origin.git")
        seed = os.path.join(base, "seed")
        git(base, "init", "-q", "--bare", self.origin)
        git(base, "init", "-q", seed)
        self.commit(seed, "a")
        git(seed, "push", "-q", self.origin, "main")
        self.repo = os.path.join(base, "repo")
        self.other = os.path.join(base, "other")
        git(base, "clone", "-q", self.origin, self.repo)
        git(base, "clone", "-q", self.origin, self.other)

    def commit(self, repo, name):
        write(os.path.join(repo, name), name)
        git(repo, "add", name)
        git(repo, "commit", "-q", "-m", name)

    def sync(self):
        return run_json(self, BRANCH_SYNC, cwd=self.repo)

    def push_from_other(self, name="b"):
        self.commit(self.other, name)
        git(self.other, "push", "-q", "origin", "main")

    def test_equal(self):
        r = self.sync()
        self.assertEqual((r["branch"], r["default_branch"], r["relation"], r["dirty"], r["error"]),
                         ("main", "main", "equal", False, None))
        self.assertEqual(r["head"], r["remote_head"])

    def test_default_branch_without_origin_head(self):
        git(self.repo, "remote", "set-head", "origin", "-d")
        self.assertEqual(self.sync()["default_branch"], "main")

    def test_ahead(self):
        self.commit(self.repo, "b")
        self.assertEqual(self.sync()["relation"], "ahead")

    def test_behind_after_a_fetch(self):
        self.push_from_other()
        git(self.repo, "fetch", "-q")
        self.assertEqual(self.sync()["relation"], "behind")

    def test_unknown_when_the_remote_commit_is_not_local(self):
        self.push_from_other()
        r = self.sync()
        self.assertEqual((r["relation"], r["error"]), ("unknown", None))
        self.assertIsNotNone(r["remote_head"])

    def test_diverged(self):
        self.push_from_other()
        git(self.repo, "fetch", "-q")
        self.commit(self.repo, "c")
        self.assertEqual(self.sync()["relation"], "diverged")

    def test_absent(self):
        git(self.repo, "checkout", "-q", "-b", "feat/1-x")
        r = self.sync()
        self.assertEqual((r["branch"], r["relation"], r["remote_head"]), ("feat/1-x", "absent", None))

    def test_exact_ref(self):
        git(self.other, "checkout", "-q", "-b", "feat/x")
        self.commit(self.other, "b")
        git(self.other, "push", "-q", "origin", "feat/x")
        git(self.repo, "checkout", "-q", "-b", "x")
        self.assertEqual(self.sync()["relation"], "absent")

    def test_detached(self):
        git(self.repo, "checkout", "-q", "--detach")
        r = self.sync()
        self.assertEqual((r["branch"], r["relation"]), (None, "unknown"))

    def test_failing_remote(self):
        git(self.repo, "remote", "set-url", "origin", os.path.join(self.tmp.name, "missing.git"))
        r = self.sync()
        self.assertEqual(r["relation"], "unknown")
        self.assertTrue(r["error"])

    def test_dirty(self):
        write(os.path.join(self.repo, "untracked"), "x")
        self.assertTrue(self.sync()["dirty"])

    def test_outside_a_repository(self):
        r = run(BRANCH_SYNC, cwd=self.tmp.name)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")


if __name__ == "__main__":
    unittest.main()
