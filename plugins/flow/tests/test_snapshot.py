import os
import subprocess
import tempfile
import unittest

from helpers import git, read, run, run_json, script, write

SCRIPT = script("skills", "comment-optimize", "scripts", "snapshot.py")


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.root = os.path.join(self.tmp, "project")
        write(os.path.join(self.root, "src", "a.js"), "// increment i\ni++\n")
        write(os.path.join(self.root, "src", "same.js"), "same\n")
        self.env = dict(os.environ, TMPDIR=self.tmp)

    def run_script(self, *args, cwd=None):
        return run(SCRIPT, *args, cwd=cwd or self.root, env=self.env)

    def ok(self, *args, cwd=None):
        return run_json(self, SCRIPT, *args, cwd=cwd or self.root, env=self.env)

    def test_reverse_patch_restores_edits_and_removes_created_files(self):
        snapshot = self.ok("init", "--root", self.root)["snapshot"]
        sub = os.path.join(self.root, "src")
        self.ok("save", snapshot, "src/a.js", "src/new.test.js", "src/same.js", cwd=sub)
        self.ok("save", snapshot, os.path.join(sub, "a.js"))
        write(os.path.join(sub, "my file.js"), "x\n")
        self.ok("save", snapshot, "src/my file.js")
        write(os.path.join(sub, "a.js"), "i++\n")
        write(os.path.join(sub, "my file.js"), "y\n")
        write(os.path.join(sub, "new.test.js"), "test\n")

        result = self.ok("patch", snapshot)
        self.assertEqual(result["created"], [os.path.join("src", "new.test.js")])
        text = read(result["patch"])
        self.assertIn("--- a/src/a.js", text)
        self.assertNotIn("same.js", text)

        subprocess.run(result["reverse"], shell=True, check=True, capture_output=True)
        self.assertEqual(read(os.path.join(sub, "a.js")), "// increment i\ni++\n")
        self.assertEqual(read(os.path.join(sub, "my file.js")), "x\n")
        self.assertFalse(os.path.exists(os.path.join(sub, "new.test.js")))

    def test_a_file_named_like_another_plus_tmp_keeps_its_own_original(self):
        write(os.path.join(self.root, "b.js"), "b\n")
        write(os.path.join(self.root, "b.js.tmp"), "t\n")
        snapshot = self.ok("init", "--root", self.root)["snapshot"]
        self.ok("save", snapshot, "b.js.tmp", "b.js")
        write(os.path.join(self.root, "b.js"), "B\n")
        write(os.path.join(self.root, "b.js.tmp"), "T\n")
        subprocess.run(self.ok("patch", snapshot)["reverse"], shell=True, check=True,
                       capture_output=True)
        self.assertEqual((read(os.path.join(self.root, "b.js")),
                          read(os.path.join(self.root, "b.js.tmp"))), ("b\n", "t\n"))

    def test_second_save_keeps_the_first_original(self):
        snapshot = self.ok("init", "--root", self.root)["snapshot"]
        self.ok("save", snapshot, "src/a.js")
        write(os.path.join(self.root, "src", "a.js"), "edited\n")
        self.ok("save", snapshot, "src/a.js")
        write(os.path.join(self.root, "src", "a.js"), "edited twice\n")
        self.assertIn("-// increment i", read(self.ok("patch", snapshot)["patch"]))

    def test_created_file_that_was_not_written_is_left_out(self):
        snapshot = self.ok("init", "--root", self.root)["snapshot"]
        self.ok("save", snapshot, "src/never.js")
        result = self.ok("patch", snapshot)
        self.assertEqual((result["created"], read(result["patch"])), ([], ""))

    def test_refuses_paths_outside_the_root(self):
        snapshot = self.ok("init", "--root", self.root)["snapshot"]
        for path in ("../outside.js", os.path.join(self.tmp, "outside.js"), "."):
            with self.subTest(path=path):
                result = self.run_script("save", snapshot, path)
                self.assertEqual(result.returncode, 1)
                self.assertIn("outside the root", result.stderr)

    def test_saves_a_symlink_that_points_outside_the_root_as_a_link(self):
        write(os.path.join(self.tmp, "outside.js"), "x\n")
        os.symlink(os.path.join(self.tmp, "outside.js"), os.path.join(self.root, "link.js"))
        snapshot = self.ok("init", "--root", self.root)["snapshot"]
        self.ok("save", snapshot, "link.js")
        self.assertEqual(self.ok("patch", snapshot)["created"], [])

    def test_root_defaults_to_the_git_top_level(self):
        git(self.root, "init", "-q")
        result = self.ok("init", cwd=os.path.join(self.root, "src"))
        self.assertEqual(result["root"], self.root)
        self.assertTrue(result["snapshot"].startswith(self.tmp))

    def test_rejects_a_directory_that_is_not_a_snapshot(self):
        result = self.run_script("patch", self.tmp)
        self.assertEqual(result.returncode, 1)


if __name__ == "__main__":
    unittest.main()
