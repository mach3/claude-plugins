import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from helpers import bare_layout, git, repo_with_worktree, run, run_json, script, write

SESSION_DIRS = script("scripts", "session_dirs.py")
sys.path.insert(0, os.path.dirname(SESSION_DIRS))

import session_dirs  # noqa: E402

SESSION = "11111111-2222-3333-4444-555555555555"


class SessionDirsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.main, self.wt = repo_with_worktree(self.tmp)
        self.config = os.path.join(self.tmp, "config")
        self.env = dict(os.environ, CLAUDE_CONFIG_DIR=self.config,
                        CLAUDE_CODE_SESSION_ID=SESSION, CLAUDE_PID="4242")

    def transcript(self, *records, project="p", tail=""):
        directory = os.path.join(self.config, "projects", project)
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, SESSION + ".jsonl"), "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in records) + tail)

    def report(self, cwd=None, env=None):
        return run_json(self, SESSION_DIRS, cwd=cwd or self.main, env=env or self.env)

    def test_started_in_the_main_checkout_is_ok(self):
        self.transcript({"type": "mode"}, {"type": "user", "cwd": self.main})
        out = self.report()
        self.assertEqual((out["start_dir"], out["status"], out["worktree"]), (self.main, "ok", None))

    def test_started_in_a_linked_worktree_or_below_it_is_linked(self):
        sub = os.path.join(self.wt, "sub")
        os.makedirs(sub)
        for start in (self.wt, sub):
            with self.subTest(start=start):
                self.transcript({"type": "user", "cwd": start}, {"type": "user", "cwd": self.main})
                out = self.report()
                self.assertEqual((out["status"], out["worktree"]), ("linked", self.wt))

    def test_a_submodule_of_the_main_checkout_is_ok(self):
        sub = os.path.join(self.main, "sub")
        write(os.path.join(sub, ".git"), "gitdir: ../.git/modules/sub\n")
        write(os.path.join(self.main, ".git", "modules", "sub", "HEAD"), "ref: refs/heads/main\n")
        self.transcript({"type": "user", "cwd": sub})
        self.assertEqual(self.report()["status"], "ok")

    def test_a_worktree_session_names_the_start_directory_even_after_a_null_record(self):
        self.transcript(
            {"type": "user", "cwd": self.wt},
            {"type": "worktree-state", "worktreeSession": {"originalCwd": self.main}},
            {"type": "worktree-state", "worktreeSession": None})
        out = self.report()
        self.assertEqual((out["start_dir"], out["status"]), (self.main, "ok"))

    def test_a_removed_start_directory_is_missing(self):
        gone = os.path.join(self.tmp, "gone")
        self.transcript({"type": "user", "cwd": gone})
        self.assertEqual(self.report()["status"], "missing")

    def test_a_half_written_last_line_is_ignored(self):
        self.transcript({"type": "user", "cwd": self.wt}, tail='{"type": "worktree-state", "cwd": "/x", "worktreeSession": {"originalCwd": "/x')
        self.assertEqual(self.report()["status"], "linked")

    def assert_unknown(self, env=None):
        out = self.report(env=env)
        self.assertEqual((out["start_dir"], out["status"]), (None, "unknown"))
        self.assertTrue(out["reason"])

    def test_no_session_id_is_unknown(self):
        self.transcript({"type": "user", "cwd": self.main})
        del self.env["CLAUDE_CODE_SESSION_ID"]
        self.assert_unknown()

    def test_no_transcript_is_unknown(self):
        self.assert_unknown()

    def test_two_transcripts_are_unknown(self):
        self.transcript({"type": "user", "cwd": self.main}, project="a")
        self.transcript({"type": "user", "cwd": self.main}, project="b")
        self.assert_unknown()

    def test_a_transcript_without_a_working_directory_is_unknown(self):
        self.transcript({"type": "mode"})
        self.assert_unknown()

    def test_a_linked_worktree_of_a_bare_repository_is_bare(self):
        main, feature = bare_layout(os.path.join(self.tmp, "b"))
        self.transcript({"type": "user", "cwd": feature})
        out = self.report(cwd=main)
        self.assertEqual((out["status"], out["worktree"]), ("bare", feature))

    def test_the_lock_holder_is_this_session_another_running_process_or_stale(self):
        self.transcript({"type": "user", "cwd": self.main})
        self.assertIsNone(self.report(cwd=self.wt)["lock"])
        other = subprocess.Popen(["sleep", "60"])
        started = time.strftime(session_dirs.CTIME, time.gmtime())
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        ended = subprocess.Popen(["true"])
        ended.wait()
        no_pid_env = {k: v for k, v in self.env.items() if k != "CLAUDE_PID"}
        cases = (("claude session x (pid 4242 start …)", "self", None),
                 ("claude session x (pid %d start …)" % os.getpid(), "self", no_pid_env),
                 ("claude session x (pid %d start …)" % os.getpid(), "other", None),
                 ("claude session x (pid %d start %s)" % (other.pid, started), "other", None),
                 ("claude session x (pid %d)" % other.pid, "other", None),
                 ("claude session x (pid %d start Mon Jan  5 01:00:00 2026)" % other.pid, "stale", None),
                 ("claude session x (pid %d start …)" % ended.pid, "stale", None),
                 ("portable", "stale", None))
        for reason, holder, env in cases:
            with self.subTest(reason=reason, holder=holder):
                git(self.main, "worktree", "lock", "--reason", reason, self.wt)
                out = self.report(cwd=self.wt, env=env)
                self.assertEqual((out["current"], out["lock"]),
                                 (self.wt, {"reason": reason, "holder": holder}))
                git(self.main, "worktree", "unlock", self.wt)

    def test_a_missing_ps_reads_as_no_answer(self):
        with mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertIsNone(session_dirs.ps(1, "ppid"))

    def test_an_argument_is_refused(self):
        self.assertEqual(run(SESSION_DIRS, "x", cwd=self.main, env=self.env).returncode, 2)


if __name__ == "__main__":
    unittest.main()
