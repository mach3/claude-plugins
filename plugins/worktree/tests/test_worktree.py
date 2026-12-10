import contextlib
import io
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
sys.path.insert(0, SCRIPTS)

import worktree  # noqa: E402


def sh(args, cwd):
    return subprocess.run(["git"] + args, cwd=cwd, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, universal_newlines=True).stdout.strip()


def completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


class Base(unittest.TestCase):
    """A clone of a bare origin with one commit on main, inside a fresh HOME."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        env = {k: v for k, v in os.environ.items()
               if k not in ("CLAUDECODE", "HERDR_ENV", "HERDR_WORKSPACE_ID")}
        env.update(HOME=self.tmp, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t",
                   GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
                   GIT_COMMITTER_EMAIL="t@example.com")
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        sh(["config", "--global", "init.defaultBranch", "main"], self.tmp)

        self.origin = os.path.join(self.tmp, "origin.git")
        sh(["init", "--quiet", "--bare", self.origin], self.tmp)
        self.repo = os.path.join(self.tmp, "app")
        sh(["clone", "--quiet", self.origin, self.repo], self.tmp)
        self.write(".gitignore", ".env.local\n.claude/settings.local.json\nlogs/\n")
        self.write("README.md", "app\n")
        self.commit("init")
        sh(["push", "--quiet", "origin", "main"], self.repo)
        sh(["remote", "set-head", "origin", "main"], self.repo)
        self.registry = os.path.join(self.tmp, "data", "registry.json")
        self.lsof = completed(0, "")
        ext = mock.patch.object(worktree, "run_external", side_effect=self.fake_external)
        ext.start()
        self.addCleanup(ext.stop)
        self.calls = []
        self.herdr = {}

    # helpers

    def write(self, rel, text, root=None):
        path = os.path.join(root or self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        return path

    def commit(self, msg, root=None):
        root = root or self.repo
        sh(["add", "-A"], root)
        sh(["commit", "--quiet", "-m", msg], root)
        return sh(["rev-parse", "HEAD"], root)

    def fake_external(self, argv, timeout=None):
        self.calls.append(argv)
        if argv[0] == "lsof":
            return self.lsof
        key = " ".join(argv[1:3])
        reply = self.herdr.get(key, completed(1, "", "no reply"))
        return reply(argv) if callable(reply) else reply

    def run_cli(self, *argv, cwd=None):
        out, err = io.StringIO(), io.StringIO()
        old = os.getcwd()
        os.chdir(cwd or self.repo)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = worktree.main(list(argv))
        finally:
            os.chdir(old)
        text = out.getvalue()
        return code, (json.loads(text) if text else None), err.getvalue()

    def create(self, name="42", *extra):
        code, out, err = self.run_cli("create", name, "--registry", self.registry, *extra)
        self.assertEqual(code, 0, err)
        return out

    def registry_entries(self):
        if not os.path.exists(self.registry):
            return []
        with open(self.registry) as f:
            return json.load(f)["worktrees"]

    def meta(self, path):
        with open(os.path.join(os.path.dirname(path), "worktree.json")) as f:
            return json.load(f)

    def branch_sha(self, name):
        proc = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "refs/heads/" + name],
                              cwd=self.repo, stdout=subprocess.PIPE, universal_newlines=True)
        return proc.stdout.strip() or None


class NameTest(Base):
    def test_rejects_unsafe_names(self):
        for name in ["x$(id)", "a;b", "@{-1}", "-x", "/abs", "a/../b", "a b", "a//b", "a/"]:
            with self.subTest(name=name), self.assertRaises(worktree.Fail):
                worktree.validate_name(name, self.repo)

    def test_accepts_ticket_and_branch_names(self):
        for name in ["42", "PROJ-123", "feat/42-login"]:
            self.assertEqual(worktree.validate_name(name, self.repo), name)


class RegistryTest(Base):
    def test_malformed_registry_stops(self):
        os.makedirs(os.path.dirname(self.registry))
        with open(self.registry, "w") as f:
            f.write("{not json")
        with worktree.Registry(self.registry) as reg, self.assertRaises(worktree.Fail):
            reg.load()

    def test_entries_without_worktree_json_are_pruned(self):
        alive = os.path.join(self.tmp, "alive")
        os.makedirs(alive)
        self.write("worktree.json", "{}", root=alive)
        os.makedirs(os.path.dirname(self.registry))
        with open(self.registry, "w") as f:
            json.dump({"version": 1, "worktrees": [alive, os.path.join(self.tmp, "gone")]}, f)
        with worktree.Registry(self.registry) as reg:
            self.assertEqual(reg.load(), [alive])


class PortTest(Base):
    def test_skips_assigned_ports(self):
        with mock.patch.object(worktree, "port_free", return_value=True):
            self.assertEqual(worktree.allocate_port({3001, 3002}, (3001, 3010)), 3003)

    def test_skips_bound_ports(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        self.addCleanup(s.close)
        port = s.getsockname()[1]
        self.assertFalse(worktree.port_free(port))
        self.assertEqual(worktree.allocate_port(set(), (port, port + 1)), port + 1)

    def test_second_worktree_gets_another_port(self):
        a = self.create("1")
        b = self.create("2")
        self.assertNotEqual(a["port"], b["port"])
        self.assertEqual(self.registry_entries(),
                         [os.path.dirname(a["path"]), os.path.dirname(b["path"])])


class CreateTest(Base):
    def test_new_branch_from_origin_without_upstream(self):
        out = self.create("42")
        path = os.path.join(self.repo, ".worktrees", "42", "app")
        self.assertEqual(out["path"], path)
        self.assertEqual(out["from"], "origin/main")
        self.assertEqual(self.branch_sha("42"), sh(["rev-parse", "origin/main"], self.repo))
        self.assertNotEqual(subprocess.run(["git", "rev-parse", "42@{upstream}"], cwd=self.repo,
                                           stderr=subprocess.DEVNULL).returncode, 0)
        meta = self.meta(path)
        self.assertEqual({k: meta[k] for k in ("name", "branch", "from", "copied")},
                         {"name": "42", "branch": "42", "from": "origin/main", "copied": []})
        with open(os.path.join(self.repo, ".git", "info", "exclude")) as f:
            self.assertIn("/.worktrees/", f.read().splitlines())

    def test_name_with_slash_nests(self):
        out = self.create("feat/42-login")
        self.assertEqual(out["path"], os.path.join(self.repo, ".worktrees", "feat", "42-login", "app"))

    def test_refuses_existing_and_nested_names(self):
        self.create("a")
        code, _, err = self.run_cli("create", "a", "--registry", self.registry)
        self.assertIn("already exists", err)
        code, _, err = self.run_cli("create", "a/b", "--registry", self.registry)
        self.assertEqual(code, 1)
        self.assertIn("nest", err)

    def test_fast_forwards_a_stale_branch(self):
        old = sh(["rev-parse", "HEAD"], self.repo)
        sh(["branch", "--no-track", "42", old], self.repo)
        self.write("b.txt", "b")
        new = self.commit("b")
        sh(["push", "--quiet", "origin", "main"], self.repo)
        out = self.create("42")
        self.assertEqual(self.branch_sha("42"), new)
        self.assertEqual(out["warnings"], [])

    def test_reuses_a_branch_with_its_own_commits(self):
        sh(["switch", "--quiet", "-c", "42"], self.repo)
        self.write("own.txt", "own")
        own = self.commit("own")
        sh(["switch", "--quiet", "main"], self.repo)
        out = self.create("42")
        self.assertEqual(self.branch_sha("42"), own)
        self.assertTrue(any("used as is" in w for w in out["warnings"]))

    def test_reuses_a_branch_with_an_upstream_without_moving_it(self):
        old = sh(["rev-parse", "HEAD"], self.repo)
        sh(["push", "--quiet", "origin", "main:refs/heads/42"], self.repo)
        sh(["fetch", "--quiet", "origin"], self.repo)
        sh(["branch", "--track", "42", "origin/42"], self.repo)
        self.write("e.txt", "e")
        self.commit("e")
        sh(["push", "--quiet", "origin", "main"], self.repo)
        out = self.create("42")
        self.assertEqual(self.branch_sha("42"), old)
        self.assertTrue(any("used as is" in w for w in out["warnings"]))

    def test_tracks_an_existing_remote_branch(self):
        sh(["push", "--quiet", "origin", "main:refs/heads/42"], self.repo)
        sh(["fetch", "--quiet", "origin"], self.repo)
        out = self.create("42")
        self.assertEqual(sh(["rev-parse", "--abbrev-ref", "42@{upstream}"], self.repo), "origin/42")
        self.assertEqual(out["from"], "origin/42")

    def test_from_works_without_a_main_or_master(self):
        sh(["branch", "-m", "main", "trunk"], self.repo)
        sh(["remote", "remove", "origin"], self.repo)
        out = self.create("42", "--from", "trunk")
        self.assertEqual(out["from"], "trunk")

    def test_falls_back_to_cached_origin_when_fetch_fails(self):
        sh(["remote", "set-url", "origin", os.path.join(self.tmp, "missing.git")], self.repo)
        out = self.create("42")
        self.assertEqual(out["from"], "origin/main")
        self.assertTrue(any("cached origin/main" in w for w in out["warnings"]))

    def test_from_overrides_start(self):
        base = sh(["rev-parse", "HEAD"], self.repo)
        self.write("c.txt", "c")
        self.commit("c")
        out = self.create("42", "--from", base)
        self.assertEqual(out["from"], base)
        self.assertEqual(self.branch_sha("42"), base)

    def test_copies_ignored_files_and_records_hashes(self):
        self.write(".env.local", "SECRET=1\n")
        self.write("logs/a.log", "a")
        os.symlink("a.log", os.path.join(self.repo, "logs", "link.log"))
        out = self.create("42", "--copy", ".env.local", "--copy", "logs")
        self.assertEqual(sorted(out["copied"]), [".env.local", "logs/a.log"])
        self.assertEqual(out["skipped"], [{"path": "logs/link.log", "reason": "not a regular file"}])
        recorded = {c["path"] for c in self.meta(out["path"])["copied"]}
        self.assertEqual(recorded, {".env.local", "logs/a.log"})

    def test_refuses_paths_outside(self):
        for rel in ["../x", "/etc/hosts"]:
            code, _, _ = self.run_cli("create", "42", "--registry", self.registry, "--copy", rel)
            self.assertEqual(code, 1, rel)
            self.assertIsNone(self.branch_sha("42"))

    def assert_rolled_back(self):
        self.assertIsNone(self.branch_sha("42"))
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".worktrees", "42")))
        self.assertEqual(len([l for l in sh(["worktree", "list", "--porcelain"], self.repo).splitlines()
                              if l.startswith("worktree ")]), 1)
        self.assertEqual(self.registry_entries(), [])

    def test_copy_that_git_would_track_rolls_back(self):
        self.write("notes.txt", "x")
        code, _, err = self.run_cli("create", "42", "--registry", self.registry,
                                    "--copy", "notes.txt")
        self.assertEqual(code, 1)
        self.assertIn("not be ignored", err)
        self.assert_rolled_back()

    def test_failure_at_each_stage_rolls_back(self):
        self.write(".env.local", "X=1\n")
        stages = ["copy_files", "allocate_port", "write_json"]
        for stage in stages:
            with self.subTest(stage=stage), \
                    mock.patch.object(worktree, stage, side_effect=worktree.Fail("boom")):
                code, _, err = self.run_cli("create", "42", "--registry", self.registry,
                                            "--copy", ".env.local")
                self.assertEqual(code, 1)
                self.assert_rolled_back()

    def test_sigterm_rolls_back(self):
        def terminate(*a, **k):
            os.kill(os.getpid(), signal.SIGTERM)
        with mock.patch.object(worktree, "allocate_port", side_effect=terminate):
            code, _, err = self.run_cli("create", "42", "--registry", self.registry)
        self.assertEqual(code, 1)
        self.assertIn("interrupted", err)
        self.assert_rolled_back()

    def test_interrupted_checkout_is_removed(self):
        real_git = worktree.git

        def add_then_interrupt(args, cwd, **kw):
            proc = real_git(args, cwd, **kw)
            if args[:2] == ["worktree", "add"]:
                raise worktree.Interrupted()
            return proc
        with mock.patch.object(worktree, "git", side_effect=add_then_interrupt):
            code, _, err = self.run_cli("create", "42", "--registry", self.registry)
        self.assertEqual(code, 1)
        self.assert_rolled_back()

    def test_rollback_leaves_a_branch_someone_moved(self):
        self.write("d.txt", "d")
        other = self.commit("d")

        def move_then_fail(*a, **k):
            sh(["update-ref", "refs/heads/42", other], self.repo)
            raise worktree.Fail("boom")
        with mock.patch.object(worktree, "allocate_port", side_effect=move_then_fail):
            code, _, err = self.run_cli("create", "42", "--registry", self.registry)
        self.assertEqual(code, 1)
        self.assertEqual(self.branch_sha("42"), other)
        self.assertIn("moved", err)


class SetEnvTest(Base):
    def setUp(self):
        super().setUp()
        self.write(".env.local", "SECRET=s3cret\nexport PORT=1\nB=2")
        self.path = self.create("42", "--copy", ".env.local")["path"]

    def read(self, rel=".env.local"):
        with open(os.path.join(self.path, rel)) as f:
            return f.read()

    def test_replaces_export_line_without_printing_contents(self):
        code, out, _ = self.run_cli("set-env", ".env.local", "PORT", cwd=self.path)
        self.assertEqual(out, {"status": "updated"})
        port = self.meta(self.path)["port"]
        self.assertEqual(self.read(), "SECRET=s3cret\nexport PORT={}\nB=2".format(port))
        entry = [c for c in self.meta(self.path)["copied"] if c["path"] == ".env.local"]
        self.assertEqual(entry[0]["sha256"], worktree.sha256(os.path.join(self.path, ".env.local")))

    def test_appends_and_creates(self):
        port = self.meta(self.path)["port"]
        _, out, _ = self.run_cli("set-env", ".env.local", "DEV_PORT", cwd=self.path)
        self.assertEqual(out["status"], "appended")
        self.assertTrue(self.read().endswith("B=2\nDEV_PORT={}\n".format(port)))
        _, out, _ = self.run_cli("set-env", "logs/port.env", "PORT", cwd=self.path)
        self.assertEqual(out["status"], "created")
        self.assertIn("logs/port.env", {c["path"] for c in self.meta(self.path)["copied"]})

    def test_refuses_tracked_and_outside_files(self):
        for rel in ["README.md", "../x.env"]:
            code, _, _ = self.run_cli("set-env", rel, "PORT", cwd=self.path)
            self.assertEqual(code, 1, rel)


class LaunchTest(Base):
    def setUp(self):
        super().setUp()
        self.path = self.create("42")["path"]
        self.port = self.meta(self.path)["port"]
        sleeper = mock.patch.object(worktree, "sleep")
        sleeper.start()
        self.addCleanup(sleeper.stop)

    def herdr_on(self):
        os.environ.update(HERDR_ENV="1", HERDR_WORKSPACE_ID="w1")
        self.herdr["tab create"] = completed(0, json.dumps(
            {"result": {"tab": {"tab_id": "w1:t2"}, "root_pane": {"pane_id": "w1:p2"}}}))
        self.herdr["pane run"] = completed(0, "{}")
        self.herdr["agent get"] = completed(0, json.dumps({"result": {"agent": {"agent": "claude"}}}))
        self.herdr["agent wait"] = completed(0, "{}")
        self.herdr["agent prompt"] = completed(0, "{}")

    def test_without_herdr_prints_the_command(self):
        code, out, _ = self.run_cli("launch", self.path, "--prompt=-do it")
        self.assertEqual(out["status"], "manual")
        self.assertEqual(out["command"], "cd {} && WORKTREE_PORT={} claude".format(self.path, self.port))
        self.assertEqual(out["prompt"], "-do it")
        self.assertEqual(self.calls, [])

    def test_launches_and_sends_prompt(self):
        self.herdr_on()
        code, out, _ = self.run_cli("launch", self.path, "--prompt=go")
        self.assertEqual(out, {"status": "launched", "tab": "w1:t2", "pane": "w1:p2",
                               "prompt_sent": True})
        self.assertIn("WORKTREE_PORT={}".format(self.port), self.calls[0])
        self.assertEqual(self.calls[-1], ["herdr", "agent", "prompt", "w1:p2", "--", "go"])

    def test_tab_create_failure_falls_back(self):
        self.herdr_on()
        self.herdr["tab create"] = completed(1)
        _, out, _ = self.run_cli("launch", self.path)
        self.assertEqual(out["status"], "manual")
        self.assertTrue(os.path.isdir(self.path))

    def test_failures_after_the_tab_are_reported(self):
        cases = {"pane run": "pane run", "agent get": "did not start", "agent wait": "agent wait",
                 "agent prompt": "agent prompt"}
        for key, stage in cases.items():
            with self.subTest(key=key):
                self.herdr_on()
                self.herdr[key] = completed(1)
                _, out, _ = self.run_cli("launch", self.path, "--prompt=go")
                self.assertEqual(out["status"], "failed")
                self.assertEqual(out["tab"], "w1:t2")
                self.assertIn(stage, out["stage"])
                self.assertTrue(os.path.isdir(self.path))

    def test_prompt_not_sent_before_claude_starts(self):
        self.herdr_on()
        self.herdr["agent get"] = completed(0, json.dumps({"result": {"agent": {"agent": "shell"}}}))
        _, out, _ = self.run_cli("launch", self.path, "--prompt=go")
        self.assertEqual(out["status"], "failed")
        self.assertFalse(any(c[1:3] == ["agent", "prompt"] for c in self.calls))


class ReleaseTest(Base):
    def setUp(self):
        super().setUp()
        self.write(".env.local", "A=1\n")
        self.write(".claude/settings.local.json", "{}\n")
        self.path = self.create("42", "--copy", ".env.local",
                                "--copy", ".claude/settings.local.json")["path"]

    def release(self, *extra):
        return self.run_cli("release", "--worktree", self.path, "--registry", self.registry, *extra)

    def test_removes_and_keeps_branch(self):
        sha = self.branch_sha("42")
        code, out, _ = self.release()
        self.assertEqual((code, out["status"]), (0, "removed"))
        self.assertEqual(self.branch_sha("42"), sha)
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".worktrees", "42")))
        self.assertTrue(os.path.isdir(os.path.join(self.repo, ".worktrees")))
        self.assertEqual(self.registry_entries(), [])
        self.assertIn("the branch has no upstream", out["notes"])

    def test_resolves_a_subdirectory_to_the_worktree(self):
        sub = os.path.join(self.path, "deep")
        os.makedirs(sub)
        self.write("deep/.keep", "", root=self.path)
        self.commit("deep", root=self.path)
        code, out, _ = self.run_cli("release", "--worktree", sub)
        self.assertEqual(out["status"], "removed")

    def test_stops_on_uncommitted_changes_until_forced(self):
        self.write("new.txt", "x", root=self.path)
        code, out, _ = self.release()
        self.assertEqual((code, out["status"]), (1, "refused"))
        self.assertIn("uncommitted changes", out["blockers"])
        self.assertIn("--force", out["force_command"])
        code, out, _ = self.release("--force")
        self.assertEqual(out["status"], "removed")

    def test_stops_on_changed_or_missing_copies(self):
        self.write(".env.local", "A=2\n", root=self.path)
        _, out, _ = self.release()
        self.assertEqual(out["status"], "refused")
        os.unlink(os.path.join(self.path, ".env.local"))
        _, out, _ = self.release()
        self.assertIn(".env.local", out["blockers"][0])

    def test_settings_local_is_only_reported(self):
        self.write(".claude/settings.local.json", '{"x": 1}\n', root=self.path)
        _, out, _ = self.release()
        self.assertEqual(out["status"], "removed")
        self.assertTrue(any("settings.local.json" in n for n in out["notes"]))

    def test_unreachable_detached_head_is_refused_even_with_force(self):
        sh(["switch", "--quiet", "--detach"], self.path)
        self.write("lost.txt", "x", root=self.path)
        self.commit("lost", root=self.path)
        code, out, _ = self.release("--force")
        self.assertEqual(out["status"], "refused")
        self.assertNotIn("force_command", out)

    def test_submodules_need_force(self):
        self.write(".gitmodules", "", root=self.path)
        self.commit("modules", root=self.path)
        _, out, _ = self.release()
        self.assertIn("the worktree has submodules", out["blockers"])
        _, out, _ = self.release("--force")
        self.assertEqual(out["status"], "removed")

    def test_force_is_refused_under_claude(self):
        for value in ["1", ""]:
            with self.subTest(value=value), mock.patch.dict(os.environ, {"CLAUDECODE": value}):
                code, out, err = self.release("--force")
                self.assertEqual(code, 1)
                self.assertIn("humans only", err)
                self.assertTrue(os.path.isdir(self.path))

    def test_abbreviated_force_is_not_accepted(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            worktree.main(["release", "--worktree", self.path, "--forc"])

    def test_refuses_unmanaged_and_main(self):
        code, _, err = self.run_cli("release", "--worktree", self.repo)
        self.assertEqual(code, 1)
        self.assertIn("not a worktree created by this plugin", err)


class SweepTest(Base):
    def setUp(self):
        super().setUp()
        self.a = self.create("a")["path"]
        self.ab = self.create("ab")["path"]

    def lsof_cwd(self, *cwds):
        lines = []
        for i, cwd in enumerate(cwds):
            lines += ["p{}".format(100 + i), "czsh", "n" + cwd]
        self.lsof = completed(0, "\n".join(lines) + "\n")

    def test_list_reports_processes_by_path_component(self):
        self.lsof_cwd(os.path.join(self.ab, "src"))
        _, out, _ = self.run_cli("list")
        procs = {w["name"]: w["processes"] for w in out["worktrees"]}
        self.assertEqual(procs, {"a": [], "ab": ["zsh (100)"]})

    def test_remove_refuses_a_running_worktree_even_with_force(self):
        self.lsof_cwd(self.a)
        for extra in [[], ["--force"]]:
            code, out, _ = self.run_cli("remove", self.a, *extra)
            self.assertEqual(out["status"], "refused")
        self.assertTrue(os.path.isdir(self.a))

    def test_remove_refuses_when_lsof_fails(self):
        self.lsof = completed(1, "", "boom")
        code, _, err = self.run_cli("remove", self.a)
        self.assertEqual(code, 1)
        self.assertIn("lsof", err)

    def test_remove_does_not_confuse_prefixes(self):
        self.lsof_cwd(self.ab)
        code, out, _ = self.run_cli("remove", self.a, "--registry", self.registry)
        self.assertEqual(out["status"], "removed")
        self.assertTrue(os.path.isdir(self.ab))

    def test_remove_refuses_unmanaged_and_foreign_paths(self):
        plain = os.path.join(self.tmp, "plain")
        sh(["worktree", "add", "--quiet", plain, "-b", "plain"], self.repo)
        for target in [plain, self.repo, os.path.join(self.tmp, "elsewhere", "app")]:
            code, _, _ = self.run_cli("remove", target)
            self.assertEqual(code, 1, target)

    def test_force_command_names_the_repository(self):
        self.write("new.txt", "x", root=self.a)
        _, out, _ = self.run_cli("remove", self.a)
        self.assertIn("--repo " + self.repo, out["force_command"])

    def test_worktree_deleted_outside_git_is_cleaned(self):
        self.write("x.txt", "x", root=self.a)
        os.rename(self.a, os.path.join(self.tmp, "moved"))
        _, out, _ = self.run_cli("remove", self.a, "--registry", self.registry)
        self.assertEqual(out["status"], "cleaned")
        self.assertFalse(os.path.exists(os.path.dirname(self.a)))
        self.assertNotIn(self.a, sh(["worktree", "list"], self.repo))

    def test_orphans_are_listed_and_cleaned(self):
        sh(["worktree", "remove", "--force", self.a], self.repo)
        _, out, _ = self.run_cli("list")
        self.assertEqual(out["orphans"], [self.a])
        _, out, _ = self.run_cli("remove", self.a, "--registry", self.registry)
        self.assertEqual(out["status"], "cleaned")
        self.assertFalse(os.path.exists(os.path.dirname(self.a)))
        self.assertEqual(self.registry_entries(), [os.path.dirname(self.ab)])


if __name__ == "__main__":
    unittest.main()
