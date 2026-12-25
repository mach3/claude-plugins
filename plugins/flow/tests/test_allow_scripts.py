import json
import os
import subprocess
import sys
import tempfile
import unittest

from helpers import PLUGIN_ROOT, script

HOOK = script("hooks", "allow_scripts.py")
SCOPE = script("scripts", "scope.py")
SNAPSHOT = script("skills", "comment-optimize", "scripts", "snapshot.py")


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
    def test_allows_flow_scripts(self):
        for command in [
            "python3 %s" % SCOPE,
            "python3 %s --base HEAD" % SCOPE,
            "python3 %s save /tmp/snap a.txt" % SNAPSHOT,
            "python3 %s read '/tmp/a dir/body.md'" % SCOPE,
            "python3 %s 'app/(auth)/[id]/page.tsx' 'a;b&c|d<e>f$g`h{i}*?!#~\\\\'" % SCOPE,
            "python3 %s \"it's.md\" '[id].md'" % SCOPE,
        ]:
            with self.subTest(command=command):
                self.assertEqual(decide(command), "allow")

    def test_leaves_other_commands_to_the_rules(self):
        cases = {
            "shell syntax": ["python3 %s %s x" % (SCOPE, c) for c in ";&|<>$`(){}*?[]!#~\\"]
            + ["python3 %s\nrm x" % SCOPE, "python3 %s; rm x" % SCOPE],
            "not python3": ["python %s" % SCOPE, "sh %s" % SCOPE, "python3 -c 'print(1)'",
                            "python3 -I %s" % SCOPE, "python3"],
            "not a flow script": ["python3 %s" % script("tests", "helpers.py"),
                                  "python3 %s" % script("hooks", "allow_scripts.py"),
                                  "python3 %s" % script("scripts", "missing.py"),
                                  "python3 %s/../x/scripts/scope.py" % PLUGIN_ROOT],
            "unbalanced quote": ["python3 %s 'x" % SCOPE, "python3 %s 'x' '; rm x" % SCOPE],
            "python option that resolves to a flow script": [
                "python3 '-cprint(1)#/%s%s'" % ("../" * 40, SCOPE.lstrip("/")),
                "python3 -X/%s%s" % ("../" * 40, SCOPE.lstrip("/"))],
            "syntax the shell still reads": [
                "python3 %s %s" % (SCOPE, arg) for arg in [
                    "'a' $(x)", "'a'$(x)'b'", "\"'$(x)'\"", "\"'`x`'\"", "\"a'\" $(x) \"'b\"",
                    "\\'$(x)\\'", "\"\\\"'$(x)'\"", "$'a'", "'a'; rm x", "'a\nb'", "'a\rb'"]],
        }
        for kind, commands in cases.items():
            for command in commands:
                with self.subTest(kind=kind, command=command):
                    self.assertIsNone(decide(command))

    def test_script_outside_the_plugin_root(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "scripts"))
            self.assertIsNone(decide("python3 %s" % SCOPE, root=root))

    def test_without_plugin_root_or_for_other_tools(self):
        self.assertIsNone(decide("python3 %s" % SCOPE, root=None))
        self.assertIsNone(decide("python3 %s" % SCOPE, tool="Write"))

    def test_bad_input_prints_nothing(self):
        r = subprocess.run([sys.executable, "-I", HOOK], input="not json", capture_output=True,
                           text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
