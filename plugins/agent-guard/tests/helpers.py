"""Shared test setup.

Tests that depend on git state clone an existing repository into a temporary directory (no git init).
The source is the AGENT_GUARD_TEST_SOURCE environment variable, or the repository containing these tests.
The clone's origin is pointed at a path that does not exist, so even if a push ran it would reach nothing.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOKS_DIR = os.path.join(PLUGIN_ROOT, "hooks")
sys.path.insert(0, HOOKS_DIR)

from agent_guard.config import Config  # noqa: E402
from agent_guard.engine import evaluate  # noqa: E402

# Keep the user's git settings (push.default, ...) out of the checks by not reading global or system config
ISOLATED_GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
os.environ.update(ISOLATED_GIT_ENV)
for key in [k for k in os.environ if k.startswith("CLAUDE_PLUGIN_OPTION_")]:
    del os.environ[key]
# gh reads these; the exemption asks on GH_REPO, and GH_HOST would send lookups elsewhere
for key in ["GH_REPO", "GH_HOST"]:
    os.environ.pop(key, None)
# The sandbox check finds the settings files through these
for key in ["CLAUDE_PROJECT_DIR", "CLAUDE_CONFIG_DIR"]:
    os.environ.pop(key, None)


def decide(command, cwd, config=None):
    result = evaluate(command, cwd, config or Config())
    return result.decision if result else "allow"


def write_settings(directory, name, sandbox):
    """Write a Claude Code settings file that holds only the sandbox key."""
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, name), "w", encoding="utf-8") as f:
        json.dump({"sandbox": sandbox}, f)


def run_git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def _source_repo():
    source = os.environ.get("AGENT_GUARD_TEST_SOURCE")
    if source:
        return os.path.expanduser(source)
    r = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=PLUGIN_ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        return None
    top = r.stdout.strip()
    has_head = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD"], cwd=top, capture_output=True)
    return top if has_head.returncode == 0 else None


class RepoTestCase(unittest.TestCase):
    """A repository with feat/x checked out, its upstream at origin/feat/x and origin/HEAD pointing to origin/main."""

    @classmethod
    def setUpClass(cls):
        source = _source_repo()
        if not source:
            raise unittest.SkipTest("no source repository to clone (set AGENT_GUARD_TEST_SOURCE, or run after committing)")
        cls.tmp = tempfile.mkdtemp(prefix="agent-guard-test-")
        cls.repo = os.path.realpath(os.path.join(cls.tmp, "repo"))
        run_git("clone", "--quiet", "--no-hardlinks", source, cls.repo, cwd=cls.tmp)
        run_git("remote", "set-url", "origin", os.path.join(cls.tmp, "no-such-remote"), cwd=cls.repo)
        run_git("checkout", "--quiet", "-B", "main", cwd=cls.repo)
        # A clone made while the source is on main gives main an upstream; one made from a detached HEAD does not.
        # Remove it so main has none either way (fails harmlessly when there is none).
        subprocess.run(["git", "branch", "--unset-upstream", "main"], cwd=cls.repo, capture_output=True)
        run_git("update-ref", "refs/remotes/origin/main", "HEAD", cwd=cls.repo)
        run_git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main", cwd=cls.repo)
        run_git("checkout", "--quiet", "-b", "feat/x", cwd=cls.repo)
        run_git("update-ref", "refs/remotes/origin/feat/x", "HEAD", cwd=cls.repo)
        run_git("config", "branch.feat/x.remote", "origin", cwd=cls.repo)
        run_git("config", "branch.feat/x.merge", "refs/heads/feat/x", cwd=cls.repo)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def git_config(self, key, value):
        """Add a git setting for the duration of this test."""
        run_git("config", "--add", key, value, cwd=self.repo)
        self.addCleanup(subprocess.run, ["git", "config", "--unset-all", key], cwd=self.repo, capture_output=True)

    def checkout(self, branch):
        run_git("checkout", "--quiet", branch, cwd=self.repo)
        self.addCleanup(run_git, "checkout", "--quiet", "feat/x", cwd=self.repo)

    def assertDecisions(self, expected, commands, cwd=None, config=None):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(decide(command, cwd or self.repo, config), expected)
