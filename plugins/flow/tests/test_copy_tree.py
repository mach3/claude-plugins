import json
import os
import tempfile
import unittest

from helpers import git, read, run, run_json, script, write

SCRIPT = script("skills", "test-optimize", "scripts", "copy_tree.py")


class CopyTreeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.src = os.path.join(self.tmp, "src")
        write(os.path.join(self.src, "lib", "a.js"), "a\n")
        write(os.path.join(self.src, "lib", "a.test.js"), "test a\n")
        write(os.path.join(self.src, ".gitignore"), ".env.test\n.cache/\n")
        write(os.path.join(self.src, ".env.test"), "KEY=1\n")
        write(os.path.join(self.src, "node_modules", "dep", "index.js"), "dep\n")
        write(os.path.join(self.src, "packages", "p", "node_modules", "x.js"), "x\n")
        write(os.path.join(self.src, "packages", "p", "index.js"), "p\n")
        os.symlink("lib/a.js", os.path.join(self.src, "link.js"))
        os.symlink("lib", os.path.join(self.src, "linkdir"))
        git(self.src, "init", "-q")
        self.parent = os.path.join(self.tmp, "scratch")

    def run_script(self, *args):
        return run(SCRIPT, *args)

    def create(self):
        return run_json(self, SCRIPT, "create", self.src, self.parent)["copy"]

    def verify(self, copy):
        result = self.run_script("verify", self.src, copy)
        return result.returncode, json.loads(result.stdout)

    def test_copies_the_working_tree_without_git_and_node_modules(self):
        copy = self.create()
        self.assertTrue(os.path.exists(os.path.join(copy, ".env.test")))
        self.assertTrue(os.path.exists(os.path.join(copy, "packages", "p", "index.js")))
        for skipped in (".git", "node_modules", os.path.join("packages", "p", "node_modules")):
            self.assertFalse(os.path.exists(os.path.join(copy, skipped)), skipped)
        self.assertEqual(os.readlink(os.path.join(copy, "link.js")), "lib/a.js")
        self.assertEqual(os.readlink(os.path.join(copy, "linkdir")), "lib")
        self.assertEqual(self.verify(copy), (0, {"ok": True, "missing": [], "differ": [],
                                                 "extra": []}))

    def test_leaves_out_pipes(self):
        os.mkfifo(os.path.join(self.src, "lib", "app.pipe"))
        copy = self.create()
        self.assertFalse(os.path.lexists(os.path.join(copy, "lib", "app.pipe")))
        self.assertEqual(self.verify(copy)[0], 0)

    def test_verify_fails_on_a_tracked_file_that_an_ignore_pattern_matches(self):
        write(os.path.join(self.src, ".cache", "kept.js"), "a\n")
        git(self.src, "add", "-f", ".cache/kept.js")
        copy = self.create()
        write(os.path.join(copy, ".cache", "kept.js"), "b\n")
        self.assertEqual(self.verify(copy)[0], 1)

    def test_each_run_gets_a_new_directory(self):
        self.assertNotEqual(self.create(), self.create())

    def test_verify_fails_on_a_changed_byte_and_lists_leftovers_as_extra(self):
        copy = self.create()
        write(os.path.join(copy, "lib", "a.js"), "b\n")
        write(os.path.join(copy, "lib", "a.js-e"), "a\n")
        write(os.path.join(copy, ".env.test"), "KEY=2\n")
        code, result = self.verify(copy)
        self.assertEqual((code, result["differ"]), (1, [os.path.join("lib", "a.js")]))
        self.assertEqual(result["extra"], [".env.test", os.path.join("lib", "a.js-e")])

    def test_verify_passes_when_only_ignored_or_copy_only_files_differ(self):
        copy = self.create()
        write(os.path.join(copy, "lib", "a.js-e"), "a\n")
        write(os.path.join(copy, ".env.test"), "KEY=2\n")
        self.assertEqual(self.verify(copy), (0, {
            "ok": True, "missing": [], "differ": [],
            "extra": [".env.test", os.path.join("lib", "a.js-e")]}))

    def test_verify_fails_on_a_missing_file(self):
        copy = self.create()
        os.remove(os.path.join(copy, "lib", "a.test.js"))
        code, result = self.verify(copy)
        self.assertEqual((code, result["missing"]), (1, [os.path.join("lib", "a.test.js")]))

    def test_sync_copies_and_mirrors_deletions(self):
        copy = self.create()
        write(os.path.join(self.src, "lib", "b.test.js"), "test b\n")
        os.remove(os.path.join(self.src, "lib", "a.test.js"))
        result = self.run_script("sync", self.src, copy, "lib/b.test.js", "lib/a.test.js")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(os.path.exists(os.path.join(copy, "lib", "b.test.js")))
        self.assertFalse(os.path.exists(os.path.join(copy, "lib", "a.test.js")))

        write(os.path.join(copy, "lib", "a.js"), "mutated\n")
        self.assertEqual(self.run_script("sync", self.src, copy).returncode, 0)
        self.assertEqual(self.verify(copy)[0], 0)

    def test_refusals(self):
        other = os.path.join(self.tmp, "other", "copy")
        os.makedirs(other)
        for args in (("sync", self.src, other), ("verify", self.src, other),
                     ("create", self.src, os.path.join(self.src, "runs"))):
            with self.subTest(args=args[0]):
                result = self.run_script(*args)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
        outside = os.path.join(self.tmp, "outside")
        write(os.path.join(outside, "x.js"), "keep\n")
        os.symlink(outside, os.path.join(self.src, "ext"))
        copy = self.create()
        for rel in ("../outside.js", "ext/x.js"):
            with self.subTest(rel=rel):
                result = self.run_script("sync", self.src, copy, rel)
                self.assertEqual(result.returncode, 1)
        self.assertEqual(read(os.path.join(outside, "x.js")), "keep\n")


if __name__ == "__main__":
    unittest.main()
