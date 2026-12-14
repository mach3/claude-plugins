import hashlib
import json
import os
import stat
import sys
import tempfile
import types
import unittest

from helpers import bare_layout, git, read, repo_with_worktree, run, run_json, script, write

SCRIPT = script("skills", "setup", "scripts", "worktree_files.py")
sys.path.insert(0, os.path.dirname(SCRIPT))

import worktree_files  # noqa: E402


class WorktreeFilesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)

    def make(self, files, gitignore):
        self.main, self.wt = repo_with_worktree(self.tmp, files, gitignore)

    def scan(self, *args, cwd=None):
        return run_json(self, SCRIPT, "scan", *args, cwd=cwd or self.wt)

    def copy(self, *args):
        return run(SCRIPT, "copy", *args, cwd=self.wt)

    def candidates(self, out):
        return {c["path"]: c for c in out["candidates"]}

    def skipped(self, out):
        return {s["path"]: s["reason"] for s in out["skipped"]}


class DiscoveryTest(WorktreeFilesTest):
    def test_ignored_env_is_new_then_same_after_copy(self):
        self.make({".env": "A=1\n"}, ".env\n")
        self.assertEqual(self.candidates(self.scan())[".env"]["status"], "new")
        out = run_json(self, SCRIPT, "copy", ".env", cwd=self.wt)
        self.assertEqual(out["copied"], [".env"])
        self.assertEqual(read(os.path.join(self.wt, ".env")), "A=1\n")
        self.assertEqual(git(self.wt, "status", "--porcelain"), "")
        self.assertEqual(self.candidates(self.scan())[".env"]["status"], "same")

    def test_skip_list_directory_is_skipped_without_walking(self):
        self.make({"node_modules/dep/.env": "A=1\n"}, "node_modules/\n")
        out = self.scan()
        self.assertEqual(self.skipped(out)["node_modules/"], "dependency, build or cache directory")
        self.assertEqual(out["candidates"], [])

    def test_ignored_directory_absent_from_worktree_is_expanded(self):
        self.make({"secrets/a.json": "{}\n", "secrets/b.json": "{}\n"}, "secrets/\n")
        self.assertEqual(sorted(self.candidates(self.scan())),
                         ["secrets/a.json", "secrets/b.json"])

    def test_self_ignoring_directory_is_not_walked(self):
        self.make({"tool/.gitignore": "# made by tool\n*\n", "tool/x.env": "A=1\n"}, "")
        out = self.scan()
        self.assertEqual(out["candidates"], [])
        self.assertEqual(out["not_ignored_here"]["count"], 0)

    def test_large_ignored_directory_is_skipped_with_its_count(self):
        self.make({"data/f%03d" % i: "x" for i in range(201)}, "data/\n")
        out = self.scan()
        self.assertEqual(self.skipped(out)["data/"], "more than 200 files")
        self.assertEqual(out["candidates"], [])

    def test_files_the_worktree_does_not_ignore(self):
        self.make({"local.cfg": "x\n"}, "")
        out = self.scan()
        self.assertEqual(out["not_ignored_here"], {"paths": ["local.cfg"], "count": 1})
        self.assertNotIn("README.md", out["not_ignored_here"]["paths"])
        self.assertEqual(self.copy("local.cfg").returncode, 1)

    def test_not_ignored_list_is_capped(self):
        self.make({"n%02d.txt" % i: "x" for i in range(60)}, "")
        out = self.scan()["not_ignored_here"]
        self.assertEqual((len(out["paths"]), out["count"]), (50, 60))

    def test_force_added_file_in_ignored_directory_is_not_a_candidate(self):
        self.make({}, "conf/\n")
        write(os.path.join(self.main, "conf", "shared.json"), "{}\n")
        git(self.main, "add", "-f", "conf/shared.json")
        git(self.main, "commit", "-q", "-m", "force")
        git(self.wt, "merge", "-q", "main")
        write(os.path.join(self.main, "conf", "local.json"), "{}\n")
        self.assertEqual(sorted(self.candidates(self.scan())), ["conf/local.json"])

    def test_symlink_in_source_is_skipped_with_its_target(self):
        self.make({}, "*.link\n")
        os.symlink("/etc/hosts", os.path.join(self.main, "a.link"))
        self.assertEqual(self.skipped(self.scan())["a.link"], "symlink to /etc/hosts")

    def test_unreadable_file_is_skipped_and_the_rest_still_listed(self):
        self.make({".env": "A=1\n", "certs/key.pem": "k\n"}, ".env\ncerts/\n")
        os.chmod(os.path.join(self.main, "certs", "key.pem"), 0)
        self.addCleanup(os.chmod, os.path.join(self.main, "certs", "key.pem"), stat.S_IRWXU)
        out = self.scan()
        self.assertEqual(list(self.candidates(out)), [".env"])
        self.assertIn("certs/key.pem", [s["path"] for s in out["skipped"]])

    def test_unreadable_folder_inside_an_ignored_directory_is_reported(self):
        self.make({"secrets/a.env": "A=1\n", "secrets/prod/b.env": "B=1\n"}, "secrets/\n")
        os.chmod(os.path.join(self.main, "secrets", "prod"), 0)
        self.addCleanup(os.chmod, os.path.join(self.main, "secrets", "prod"), stat.S_IRWXU)
        out = self.scan()
        self.assertEqual(list(self.candidates(out)), ["secrets/a.env"])
        self.assertIn("secrets/prod/", self.skipped(out))

    def test_symlinked_parent_in_worktree_blocks_the_path(self):
        self.make({"conf/.env": "A=1\n", "keys/a/.env": "B=1\n"}, ".env\nkeys/\n")
        os.makedirs(os.path.join(self.tmp, "elsewhere"))
        os.symlink(os.path.join(self.tmp, "elsewhere"), os.path.join(self.wt, "conf"))
        os.makedirs(os.path.join(self.wt, "keys"))
        os.symlink(os.path.join(self.tmp, "elsewhere"), os.path.join(self.wt, "keys", "a"))
        out = self.scan()
        self.assertEqual(self.skipped(out)["conf/"], "conf is a symlink or a file in the worktree")
        self.assertEqual(self.candidates(out)["keys/a/.env"]["status"], "blocked")
        for path in ("conf/.env", "keys/a/.env"):
            with self.subTest(path=path):
                self.assertEqual(self.copy(path).returncode, 1)
        self.assertEqual(os.listdir(os.path.join(self.tmp, "elsewhere")), [])

    def test_a_name_check_ignore_rejects_does_not_hide_the_rest(self):
        self.make({".env": "A=1\n", ":(glob)q": "x\n"}, ".env\n")
        out = self.scan()
        self.assertEqual(self.skipped(out)[":(glob)q"], "check-ignore failed")
        self.assertIn(".env", self.candidates(out))

    def test_japanese_file_name(self):
        self.make({"設定/.env": "A=1\n"}, ".env\n")
        self.assertIn("設定/.env", self.candidates(self.scan()))
        run_json(self, SCRIPT, "copy", "設定/.env", cwd=self.wt)
        self.assertEqual(read(os.path.join(self.wt, "設定", ".env")), "A=1\n")


class MaskingTest(WorktreeFilesTest):
    PEM = '"-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC==\n-----END PRIVATE KEY-----"'

    def test_dotenv_summary_names_keys_but_never_values(self):
        self.make({".env": "KEEP=same\nCHANGED=new-secret\nADDED=added-secret\nPEM=%s\n"
                   % self.PEM}, ".env\n")
        write(os.path.join(self.wt, ".env"), "KEEP=same\nCHANGED=old-secret\nREMOVED=gone\n")
        raw = run(SCRIPT, "scan", cwd=self.wt).stdout
        entry = self.candidates(json.loads(raw))[".env"]
        self.assertEqual(entry["status"], "differs")
        self.assertEqual(entry["summary"], {"kind": "dotenv", "added_keys": ["ADDED", "PEM"],
                                            "removed_keys": ["REMOVED"],
                                            "changed_keys": ["CHANGED"]})
        for secret in ("new-secret", "added-secret", "old-secret", "gone", "MIIEv", "BEGIN"):
            self.assertNotIn(secret, raw)

    def test_other_text_gets_line_counts(self):
        self.make({"conf.local": "a\nb\nc\n"}, "*.local\n")
        write(os.path.join(self.wt, "conf.local"), "a\nx\n")
        entry = self.candidates(self.scan())["conf.local"]
        self.assertEqual(entry["summary"], {"kind": "text", "added_lines": 2, "removed_lines": 1})

    def test_large_file_is_compared_without_a_line_summary(self):
        big = "x\n" * (1024 * 1024)
        self.make({"dump.local": big}, "*.local\n")
        write(os.path.join(self.wt, "dump.local"), big + "y\n")
        entry = self.candidates(self.scan())["dump.local"]
        self.assertEqual((entry["status"], entry["summary"]), ("differs", {"kind": "large"}))
        out = run_json(self, SCRIPT, "copy", "--overwrite", "dump.local", "--expect",
                       entry["sha256"], cwd=self.wt)
        self.assertEqual(out["copied"], ["dump.local"])
        self.assertEqual(read(os.path.join(self.wt, "dump.local")), big)

    def test_env_file_that_does_not_parse_falls_back_to_line_counts(self):
        self.make({".env": 'A=1\nB="unterminated\n'}, ".env\n")
        write(os.path.join(self.wt, ".env"), "A=1\nnot a dotenv line\n")
        entry = self.candidates(self.scan())[".env"]
        self.assertEqual(entry["summary"], {"kind": "text", "added_lines": 1, "removed_lines": 1})
        self.assertIsNone(entry["flags"])

    def test_flags(self):
        self.make({}, ".env\n")
        write(os.path.join(self.main, ".env"),
              "DB_PATH=%s/db.sqlite\nAPP_PORT=3000\nREPORT_URL=x\ncompose_project_name=a\n"
              % self.main)
        flags = self.candidates(self.scan())[".env"]["flags"]
        self.assertEqual(flags, {"points_to_source": ["DB_PATH"],
                                 "shared_resource": ["APP_PORT", "DB_PATH",
                                                     "compose_project_name"]})


class CopyTest(WorktreeFilesTest):
    def setUp(self):
        super().setUp()
        self.make({".env": "A=new\n"}, ".env\nbig/\nnode_modules/\n")
        write(os.path.join(self.wt, ".env"), "A=old\n")

    def test_refuses_differs_without_overwrite(self):
        self.assertEqual(self.copy(".env").returncode, 1)
        self.assertEqual(read(os.path.join(self.wt, ".env")), "A=old\n")

    def test_overwrite_needs_the_shown_hash_and_backs_up(self):
        sha = self.candidates(self.scan())[".env"]["sha256"]
        self.assertEqual(self.copy("--overwrite", ".env", "--expect", "0" * 64).returncode, 1)
        out = run_json(self, SCRIPT, "copy", "--overwrite", ".env", "--expect", sha, cwd=self.wt)
        self.assertEqual(out["copied"], [".env"])
        self.assertEqual(read(os.path.join(self.wt, ".env")), "A=new\n")
        self.assertEqual(read(out["backups"][0]["backup"]), "A=old\n")
        self.assertEqual(git(self.wt, "status", "--porcelain"), "")

    def test_overwrite_on_a_same_file_reports_it_unchanged(self):
        write(os.path.join(self.wt, ".env"), "A=new\n")
        out = run_json(self, SCRIPT, "copy", "--overwrite", ".env", "--expect", "0" * 64, cwd=self.wt)
        self.assertEqual((out["unchanged"], out["copied"], out["backups"]), ([".env"], [], []))

    def test_overwrite_refuses_a_new_file(self):
        os.remove(os.path.join(self.wt, ".env"))
        self.assertEqual(self.copy("--overwrite", ".env", "--expect", "0" * 64).returncode, 1)
        self.assertFalse(os.path.exists(os.path.join(self.wt, ".env")))

    def test_failed_backup_leaves_the_worktree_file_alone(self):
        sha = self.candidates(self.scan())[".env"]["sha256"]
        write(os.path.join(git(self.wt, "rev-parse", "--absolute-git-dir"), "worktree-setup"), "")
        out = run_json(self, SCRIPT, "copy", "--overwrite", ".env", "--expect", sha, cwd=self.wt)
        self.assertEqual([e["path"] for e in out["errors"]], [".env"])
        self.assertEqual((out["copied"], out["backups"]), ([], []))
        self.assertEqual(read(os.path.join(self.wt, ".env")), "A=old\n")

    def test_refuses_paths_that_are_not_candidates(self):
        write(os.path.join(self.main, "node_modules", ".env"), "x\n")
        for i in range(201):
            write(os.path.join(self.main, "big", "f%03d" % i), "x")
        for path in ("../main/.env", os.path.join(self.main, ".env"), "node_modules/.env",
                     "big/f000", "README.md", "./.env"):
            with self.subTest(path=path):
                self.assertEqual(self.copy(path).returncode, 1)

    def test_file_that_appears_before_the_write_is_reported_and_left_alone(self):
        write(os.path.join(self.main, ".env.local"), "B=1\n")
        write(os.path.join(self.wt, ".env.local"), "mine\n")
        ctx = types.SimpleNamespace(source=self.main, worktree=self.wt)
        result = {"copied": [], "errors": []}
        worktree_files.write_new(ctx, ".env.local", hashlib.sha256(b"B=1\n").hexdigest(), result)
        self.assertEqual([e["path"] for e in result["errors"]], [".env.local"])
        self.assertEqual(read(os.path.join(self.wt, ".env.local")), "mine\n")

    def test_permission_error_is_reported(self):
        write(os.path.join(self.main, "conf", ".env"), "B=1\n")
        os.makedirs(os.path.join(self.wt, "conf"))
        os.chmod(os.path.join(self.wt, "conf"), stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(os.chmod, os.path.join(self.wt, "conf"), stat.S_IRWXU)
        out = run_json(self, SCRIPT, "copy", "conf/.env", cwd=self.wt)
        self.assertEqual([e["path"] for e in out["errors"]], ["conf/.env"])
        self.assertEqual(out["copied"], [])


class SourceTest(WorktreeFilesTest):
    def test_bare_layout_needs_source(self):
        main, feature = bare_layout(self.tmp)
        write(os.path.join(main, ".env"), "A=1\n")
        r = run(SCRIPT, "scan", cwd=feature)
        self.assertEqual(r.returncode, 1)
        self.assertIn(main, r.stderr)
        out = run_json(self, SCRIPT, "scan", "--source", main, cwd=feature)
        self.assertEqual([c["path"] for c in out["candidates"]], [".env"])

    def test_refuses_to_run_in_the_source(self):
        main, _ = repo_with_worktree(self.tmp)
        self.assertEqual(run(SCRIPT, "scan", cwd=main).returncode, 1)


if __name__ == "__main__":
    unittest.main()
