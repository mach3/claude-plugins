"""Check the entry point called from hooks.json (guard.sh -> guard.py) as a real process."""
import json
import os
import subprocess
import tempfile
import time
import unittest

from helpers import HOOKS_DIR, PLUGIN_ROOT, write_settings

GUARD_SH = os.path.join(HOOKS_DIR, "guard.sh")


def run_hook(command, env=None, payload=None):
    if payload is None:
        payload = json.dumps({"tool_name": "Bash", "cwd": tempfile.gettempdir(), "tool_input": {"command": command}})
    r = subprocess.run(["/bin/sh", GUARD_SH], input=payload.encode("utf-8"), capture_output=True,
                       env=env if env is not None else dict(os.environ), timeout=30)
    out = r.stdout.decode("utf-8").strip()
    return r.returncode, (json.loads(out)["hookSpecificOutput"] if out else None)


class HookTest(unittest.TestCase):
    def test_allow_prints_nothing(self):
        self.assertEqual(run_hook("ls -la"), (0, None))

    def test_deny_output_shape(self):
        code, out = run_hook("gh pr merge 1")
        self.assertEqual(code, 0)
        self.assertEqual(out["hookEventName"], "PreToolUse")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertTrue(out["permissionDecisionReason"].startswith("[agent-guard] "))
        self.assertIn("gh.pr-merge", out["permissionDecisionReason"])

    def test_non_ascii_command(self):
        # Non-ASCII input must be decoded as UTF-8 regardless of the locale
        code, out = run_hook('gh issue create -t "日本語のタイトル"')
        self.assertEqual(out["permissionDecision"], "ask")

    def test_missing_python_asks(self):
        # Without python3 on PATH, return ask instead of silently letting the command through
        code, out = run_hook("ls", env={"PATH": "/nonexistent"})
        self.assertEqual(code, 0)
        self.assertEqual(out["permissionDecision"], "ask")
        self.assertIn("python3", out["permissionDecisionReason"])

    def test_broken_input_asks(self):
        code, out = run_hook(None, payload="not json")
        self.assertEqual(out["permissionDecision"], "ask")

    def test_broken_extra_rules_asks(self):
        env = dict(os.environ, CLAUDE_PLUGIN_OPTION_EXTRA_RULES="/no/such/rules.json")
        code, out = run_hook("ls", env=env)
        self.assertEqual(out["permissionDecision"], "ask")

    def test_long_command_finishes_quickly(self):
        # A long command must not run past the hook timeout (15 seconds), which would let it through
        start = time.monotonic()
        code, out = run_hook("echo" + " 1" * 45000 + " && gh pr merge 1")
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(out["permissionDecision"], "deny")

    def test_oversized_command_asks(self):
        code, out = run_hook("echo " + "x" * 100001)
        self.assertEqual(code, 0)
        self.assertEqual(out["permissionDecision"], "ask")
        self.assertIn("too long", out["permissionDecisionReason"])

    def test_sandbox_check(self):
        with tempfile.TemporaryDirectory(prefix="agent-guard-") as tmp:
            settings_dir = os.path.join(tmp, ".claude")
            write_settings(settings_dir, "settings.json", {"enabled": True, "excludedCommands": ["gh *"]})
            env = dict(os.environ, CLAUDE_PROJECT_DIR=tmp, CLAUDE_CONFIG_DIR=os.path.join(tmp, "user"))
            on = dict(env, CLAUDE_PLUGIN_OPTION_SANDBOX_EXCLUDED_COMMANDS="gh")
            self.assertEqual(run_hook("gh pr list | jq .", env=env), (0, None))
            code, out = run_hook("gh pr list | jq .", env=on)
            self.assertEqual(out["permissionDecision"], "deny")
            self.assertIn("sandbox.excluded-command", out["permissionDecisionReason"])
            payload = json.dumps({"tool_name": "Bash", "cwd": tmp, "tool_input": {
                "command": "gh pr list | jq .", "dangerouslyDisableSandbox": True}})
            self.assertEqual(run_hook(None, env=on, payload=payload), (0, None))

            write_settings(settings_dir, "settings.json", True)
            self.assertEqual(run_hook("gh pr list | jq .", env=on), (0, None))
            self.assertEqual(run_hook("gh pr merge 1 | cat", env=on)[1]["permissionDecision"], "deny")

    def test_other_tools_pass(self):
        payload = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "/etc/hosts"}})
        self.assertEqual(run_hook(None, payload=payload), (0, None))


class ManifestTest(unittest.TestCase):
    def test_manifests_are_valid_json(self):
        repo_root = os.path.dirname(os.path.dirname(PLUGIN_ROOT))
        paths = [
            os.path.join(PLUGIN_ROOT, ".claude-plugin", "plugin.json"),
            os.path.join(PLUGIN_ROOT, "hooks", "hooks.json"),
            os.path.join(repo_root, ".claude-plugin", "marketplace.json"),
        ]
        for path in paths:
            with self.subTest(path=path), open(path, encoding="utf-8") as f:
                json.load(f)


if __name__ == "__main__":
    unittest.main()
