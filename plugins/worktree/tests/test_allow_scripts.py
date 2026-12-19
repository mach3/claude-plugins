import json
import os
import subprocess
import sys
import tempfile
import unittest

from helpers import PLUGIN_ROOT, script

HOOK = script("hooks", "allow_scripts.py")
FILES = script("skills", "setup", "scripts", "worktree_files.py")


def decide(command, root=PLUGIN_ROOT, tool="Bash"):
    env = dict(os.environ)
    env.pop("CLAUDE_PLUGIN_ROOT", None)
    if root is not None:
        env["CLAUDE_PLUGIN_ROOT"] = root
    payload = json.dumps({"tool_name": tool, "tool_input": {"command": command}})
    r = subprocess.run([sys.executable, "-I", HOOK], input=payload, capture_output=True,
                       text=True, env=env, timeout=30)
    if r.returncode != 0:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] if r.stdout else None


class AllowScriptsTest(unittest.TestCase):
    def test_allows_own_scripts(self):
        for command in [
            "python3 %s" % FILES,
            "python3 %s scan --source ../main" % FILES,
            "python3 %s copy .env" % FILES,
            "python3 %s copy 'a dir/.env'" % FILES,
        ]:
            with self.subTest(command=command):
                self.assertEqual(decide(command), "allow")

    def test_leaves_other_commands_to_the_rules(self):
        cases = {
            "shell syntax": ["python3 %s %s x" % (FILES, c) for c in ";&|<>$`(){}*?[]!#~\\"]
            + ["python3 %s\nrm x" % FILES, "python3 %s; rm x" % FILES],
            "not python3": ["python %s" % FILES, "sh %s" % FILES, "python3 -c 'print(1)'",
                            "python3 -I %s" % FILES, "python3"],
            "not a plugin script": ["python3 %s" % script("tests", "helpers.py"),
                                  "python3 %s" % script("hooks", "allow_scripts.py"),
                                  "python3 %s" % script("skills", "setup", "scripts", "missing.py"),
                                  "python3 %s/../x/scripts/worktree_files.py" % PLUGIN_ROOT,
                                  "python3 %s /tmp/wt work"
                                  % script("skills", "exit", "bin", "worktree_remove.py")],
            "unbalanced quote": ["python3 %s 'x" % FILES],
        }
        for kind, commands in cases.items():
            for command in commands:
                with self.subTest(kind=kind, command=command):
                    self.assertIsNone(decide(command))

    def test_script_outside_the_plugin_root(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "scripts"))
            self.assertIsNone(decide("python3 %s" % FILES, root=root))

    def test_without_plugin_root_or_for_other_tools(self):
        self.assertIsNone(decide("python3 %s" % FILES, root=None))
        self.assertIsNone(decide("python3 %s" % FILES, tool="Write"))

    def test_bad_input_prints_nothing(self):
        r = subprocess.run([sys.executable, "-I", HOOK], input="not json", capture_output=True,
                           text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
