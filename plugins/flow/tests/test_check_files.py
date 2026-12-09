import os
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "..", "skills", "commit", "scripts")
sys.path.insert(0, SCRIPTS)

from check_files import added_lines, content_findings, path_findings  # noqa: E402


# Fake secrets are assembled from pieces so this file does not trip the
# check it tests, or secret scanners.
PASSWORD = "pass" + "word"


def categories(path):
    return [f["category"] for f in path_findings(path)]


class PathTest(unittest.TestCase):
    def test_flagged(self):
        cases = {
            ".env": "secret",
            ".env.local": "secret",
            "config/my-secret.yml": "secret",
            "certs/server.PEM": "secret",
            "web/node_modules/x/index.js": "build",
            "dist/app.js": "build",
            "assets/app.min.js": "build",
            "src/.DS_Store": "os-editor",
            ".vscode/settings.json": "os-editor",
            "release.tar.gz": "binary",
            "debug.log": "log-db",
            "data/app.sqlite": "log-db",
        }
        for path, category in cases.items():
            with self.subTest(path=path):
                self.assertIn(category, categories(path))

    def test_not_flagged(self):
        for path in ("src/app.ts", "docs/build-notes.md", ".vscode/extensions.json",
                     "src/environment.ts", "distance.py"):
            with self.subTest(path=path):
                self.assertEqual(categories(path), [])


class ContentTest(unittest.TestCase):
    def test_secrets_are_found_and_masked(self):
        cases = {
            "key = '" + "AKIA" + "ABCDEFGHIJKLMNOP'": "AWS access key",
            "GH=ghp_" + "a" * 36: "GitHub token",
            "OPENAI=sk-" + "b" * 24: "API key (sk-)",
            "-----BEGIN RSA " + "PRIVATE KEY-----": "private key",
            PASSWORD + ' = "hunter2hunter2"': "hard-coded credential",
            PASSWORD + ": hunter2hunter2": "hard-coded credential",
        }
        for text, reason in cases.items():
            with self.subTest(text=text):
                found = content_findings("f", text)
                self.assertIn(reason, [f["reason"] for f in found])
                for f in found:
                    self.assertLessEqual(len(f["match"]), 7)

    def test_plain_code_is_clean(self):
        text = ("const password = process.env.PASSWORD\n"
                "api_key = getenv('API_KEY')\n"
                "token: ${{ secrets.TOKEN }}\n"
                "let risk = 'skip-this'")
        self.assertEqual(content_findings("f", text), [])

    def test_added_lines_only(self):
        diff = "--- a/f\n+++ b/f\n@@ -1 +1 @@\n-old secret\n+new line\n context"
        self.assertEqual(added_lines(diff), "new line")


class CliTest(unittest.TestCase):
    """Runs the script against a scratch repository. Uses no commits."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.repo = self.dir.name
        subprocess.run(["git", "init", "-q", self.repo], check=True)

    def tearDown(self):
        self.dir.cleanup()

    def write(self, name, text):
        path = os.path.join(self.repo, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def run_script(self, *args):
        import json
        result = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "check_files.py"), *args],
            cwd=self.repo, capture_output=True, text=True, check=True)
        return json.loads(result.stdout)

    def test_untracked_files(self):
        self.write("app.ts", "export const a = 1;\n")
        self.write(".env", "TOKEN=x\n")
        self.write("conf.py", "api" + "_key = 'abcdefgh12345678'\n")
        out = self.run_script("app.ts", ".env", "conf.py", "missing.txt")
        self.assertEqual(out["checked"], 3)
        found = {(f["file"], f["category"]) for f in out["findings"]}
        self.assertEqual(found, {(".env", "secret"), ("conf.py", "secret")})

    def test_staged(self):
        self.write("a.ts", "ok\n")
        self.write("dist/out.js", "x\n")
        subprocess.run(["git", "add", "a.ts", "dist/out.js"], cwd=self.repo, check=True)
        out = self.run_script("--staged")
        self.assertEqual(out["checked"], 2)
        self.assertEqual([f["file"] for f in out["findings"]], ["dist/out.js"])

    def test_paths_relative_to_subdirectory(self):
        self.write("sub/.env", "X=1\n")
        result = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "check_files.py"), ".env"],
            cwd=os.path.join(self.repo, "sub"), capture_output=True, text=True, check=True)
        self.assertIn('"sub/.env"', result.stdout)

    def test_usage_error(self):
        result = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "check_files.py")],
            cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
