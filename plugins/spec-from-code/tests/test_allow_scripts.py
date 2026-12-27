import json
import os
import subprocess
import sys
import tempfile
import unittest

from helpers import PLUGIN_ROOT, script

HOOK = script("hooks", "allow_scripts.py")
SPEC_DOC = script("scripts", "spec_doc.py")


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
    def test_allows_own_script(self):
        for command in ["python3 %s find" % SPEC_DOC,
                        "python3 %s prepare /tmp/scratch checkout --dir docs/specs" % SPEC_DOC,
                        "python3 %s stamp '/tmp/a dir/run' B-001 P-002" % SPEC_DOC]:
            with self.subTest(command=command):
                self.assertEqual(decide(command), "allow")

    def test_leaves_other_commands_to_the_rules(self):
        cases = ["python3 %s %s x" % (SPEC_DOC, c) for c in ";&|<>$`(){}*?[]!#~\\"] + [
            "python3 %s\nrm x" % SPEC_DOC,
            "python %s find" % SPEC_DOC,
            "python3 -c 'print(1)'",
            "python3 -Wx%s /tmp/other.py" % os.path.join("/..", os.path.relpath(SPEC_DOC)),
            "python3",
            "python3 %s" % script("tests", "helpers.py"),
            "python3 %s" % script("scripts", "missing.py"),
            "python3 %s/../x/scripts/spec_doc.py" % PLUGIN_ROOT,
            "python3 %s 'x" % SPEC_DOC,
        ]
        for command in cases:
            with self.subTest(command=command):
                self.assertIsNone(decide(command))

    def test_script_outside_the_plugin_root(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "scripts"))
            self.assertIsNone(decide("python3 %s find" % SPEC_DOC, root=root))

    def test_without_plugin_root_or_for_other_tools(self):
        self.assertIsNone(decide("python3 %s find" % SPEC_DOC, root=None))
        self.assertIsNone(decide("python3 %s find" % SPEC_DOC, tool="Write"))


if __name__ == "__main__":
    unittest.main()
