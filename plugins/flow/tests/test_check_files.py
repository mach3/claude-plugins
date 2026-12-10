import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "..", "skills", "commit", "scripts")
sys.path.insert(0, SCRIPTS)

from check_files import content_findings, path_findings  # noqa: E402

# Fake secrets are assembled from pieces so this file does not trip the
# check it tests, or secret scanners.
PASSWORD = "pass" + "word"
API_KEY = "api" + "_key = 'abcdefgh12345678'"


class RulesTest(unittest.TestCase):
    def test_paths(self):
        flagged = {
            ".env": "secret",
            "certs/server.PEM": "secret",  # case is ignored
            "dist/app.js": "build",  # any directory in the path
            "src/.DS_Store": "os-editor",
            ".vscode/settings.json": "os-editor",  # a whole path
            "release.tar.gz": "binary",
            "debug.log": "log-db",
        }
        for path, category in flagged.items():
            with self.subTest(path=path):
                self.assertIn(category, [f["category"] for f in path_findings(path)])
        for path in ("src/app.ts", "docs/build-notes.md", ".vscode/extensions.json"):
            with self.subTest(path=path):
                self.assertEqual(path_findings(path), [])

    def test_secrets(self):
        cases = {
            "key = '" + "AKIA" + "ABCDEFGHIJKLMNOP'": "AWS access key",
            "GH=ghp_" + "a" * 36: "GitHub token",
            "OPENAI=sk-" + "b" * 24: "API key (sk-)",
            "-----BEGIN RSA " + "PRIVATE KEY-----": "private key",
            PASSWORD + ' = "hunter2hunter2"': "hard-coded credential",
            PASSWORD + ": hunter2hunter2": "hard-coded credential",
            "DB_PASS" + "WORD = 'hunter2hunter2'": "hard-coded credential",
            "AWS_SECRET" + "_ACCESS_KEY=abcdefgh1234": "hard-coded credential",
        }
        for text, reason in cases.items():
            with self.subTest(text=text):
                self.assertEqual([f["reason"] for f in content_findings("f", text)], [reason])

    def test_not_secrets(self):
        for text in ("const " + PASSWORD + " = process.env.PASSWORD",
                     "api_key = getenv('API_KEY')",
                     "secret: ${{ secrets.TOKEN }}",
                     "PASSWORD_FIELD = '" + PASSWORD + "'"):
            with self.subTest(text=text):
                self.assertEqual(content_findings("f", text), [])


class CliTest(unittest.TestCase):
    """Runs the script against a scratch repository."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.repo = self.dir.name
        self.git("init", "-q")

    def tearDown(self):
        self.dir.cleanup()

    def write(self, name, text):
        path = os.path.join(self.repo, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "-c", "commit.gpgsign=false", *args],
                       cwd=self.repo, check=True, capture_output=True)

    def commit(self, *files):
        self.git("add", "--", *files)
        self.git("commit", "-q", "-m", "init")

    def run_script(self, *args, cwd=None):
        result = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "check_files.py"), *args],
            cwd=cwd or self.repo, capture_output=True, text=True, check=True)
        return json.loads(result.stdout)

    def test_untracked_files(self):
        self.write("app.ts", "export const a = 1;\n")
        self.write(".env", "TOKEN=x\n")
        self.write("conf.py", API_KEY + "\n")
        out = self.run_script("app.ts", ".env", "conf.py", "missing.txt")
        self.assertEqual(out["checked"], 3)
        found = {(f["file"], f["category"]) for f in out["findings"]}
        self.assertEqual(found, {(".env", "secret"), ("conf.py", "secret")})

    def test_tracked_file_checks_only_lines_added_since_head(self):
        self.write("conf.py", PASSWORD + " = 'aaaaaaaa1'\n")
        self.commit("conf.py")
        # A line starting with "++" shows as "+++" in the diff, like a file header.
        self.write("conf.py", PASSWORD + " = 'aaaaaaaa1'\n++" + API_KEY + "\n")
        out = self.run_script("conf.py")
        self.assertEqual([f["match"] for f in out["findings"]], ["api_ke…"])

    def test_staged_checks_only_staged_lines(self):
        self.write("conf.py", "ok = 1\n")
        self.commit("conf.py")
        self.write("conf.py", "ok = 1\n" + API_KEY + "\n")
        self.git("add", "conf.py")
        self.write("conf.py", "ok = 1\n" + API_KEY + "\n" + PASSWORD + " = 'bbbbbbbb2'\n")
        out = self.run_script("--staged")
        self.assertEqual([f["match"] for f in out["findings"]], ["api_ke…"])

    def test_staged_names(self):
        self.write(".env", "X=1\n")
        self.commit(".env")
        self.git("rm", "-q", "--cached", ".env")  # a deletion is skipped
        self.write("秘密.key", "x\n")  # git quotes non-ASCII names by default
        self.git("add", "--", "秘密.key")
        out = self.run_script("--staged")
        self.assertEqual((out["checked"], {(f["file"], f["category"]) for f in out["findings"]}),
                         (1, {("秘密.key", "secret")}))
        # Named explicitly, the deleted file is skipped too.
        self.assertEqual(self.run_script("--staged", ".env"), {"checked": 0, "findings": []})

    def test_external_diff_settings_are_ignored(self):
        self.write("conf.py", "ok = 1\n")
        self.commit("conf.py")
        self.git("config", "diff.external", "true")  # an external diff that prints nothing
        self.write("conf.py", "ok = 1\n" + API_KEY + "\n")
        out = self.run_script("conf.py")
        self.assertEqual([f["match"] for f in out["findings"]], ["api_ke…"])

    def test_file_name_is_not_a_pattern(self):
        self.write("app/[id]/page.tsx", "ok\n")
        self.write("app/i/page.tsx", "ok\n")
        self.commit(":(literal)app/[id]/page.tsx", "app/i/page.tsx")
        self.write("app/[id]/page.tsx", "ok\nfine\n")
        self.write("app/i/page.tsx", "ok\n" + API_KEY + "\n")
        self.assertEqual(self.run_script("app/[id]/page.tsx")["findings"], [])

    def test_large_file_is_flagged(self):
        with open(os.path.join(self.repo, "data.bin"), "wb") as f:
            f.truncate(5 * 1024 * 1024 + 1)
        for args in (["data.bin"], ["--staged"]):
            if args == ["--staged"]:
                self.git("add", "data.bin")
            with self.subTest(args=args):
                out = self.run_script(*args)
                self.assertIn(("data.bin", "binary"),
                              {(f["file"], f["category"]) for f in out["findings"]})

    def test_git_failure_stops_instead_of_reporting_clean(self):
        # A path outside the repository makes `git diff` fail.
        result = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "check_files.py"), "--staged", "../x"],
            cwd=self.repo, capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout), (1, ""))

    def test_paths_relative_to_subdirectory(self):
        self.write("sub/.env", "X=1\n")
        out = self.run_script(".env", cwd=os.path.join(self.repo, "sub"))
        self.assertEqual([f["file"] for f in out["findings"]], ["sub/.env"])


if __name__ == "__main__":
    unittest.main()
