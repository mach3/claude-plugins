import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Keep the user's git settings (diff.renames, hooks, ...) out of the scratch repositories.
os.environ.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})


def script(*parts):
    return os.path.join(PLUGIN_ROOT, *parts)


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
         "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main", *args],
        cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def run(path, *args, cwd=None, env=None):
    return subprocess.run([sys.executable, path, *args], cwd=cwd, env=env,
                          capture_output=True, text=True)


def run_json(test, path, *args, cwd=None, env=None):
    """Assert it exits 0 and return its parsed JSON stdout (None when it prints nothing)."""
    result = run(path, *args, cwd=cwd, env=env)
    test.assertEqual(result.returncode, 0, result.stderr)
    return json.loads(result.stdout) if result.stdout else None


def fake_bin(directory, gh=None):
    """A PATH directory holding only git and, when its source is given, a fake gh."""
    os.makedirs(directory)
    os.symlink(shutil.which("git"), os.path.join(directory, "git"))
    if gh:
        path = os.path.join(directory, "gh")
        write(path, gh)
        os.chmod(path, 0o755)
    return directory


def snapshot(root, skip=(".git",)):
    """{path: digest} of every file under root, outside directories named in skip."""
    out = {}
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in skip]
        for name in files:
            path = os.path.join(base, name)
            with open(path, "rb") as f:
                out[path] = hashlib.sha256(f.read()).hexdigest()
    return out


LINT = script("scripts", "lint.py")
DEFAULT_IGNORE = ".claude/settings.local.json\n.claude/harness-keeper/\n"


class Project:
    """A fixture project in a temporary directory: files is {relative path: str or bytes}.
    lint runs with CLAUDE_CONFIG_DIR pointed at an empty directory of its own, so the user's
    real ~/.claude never leaks into a test."""

    def __init__(self, files=None, in_git=True, commit=True):
        self.tmp = tempfile.TemporaryDirectory()
        base = os.path.realpath(self.tmp.name)
        self.root = os.path.join(base, "project")
        self.config = os.path.join(base, "config")
        os.makedirs(self.root)
        os.makedirs(self.config)
        files = dict(files or {})
        if in_git:
            files.setdefault(".gitignore", DEFAULT_IGNORE)
            git(self.root, "init", "-q")
        for rel, content in files.items():
            self.write(rel, content)
        if in_git and commit:
            git(self.root, "add", "-A")
            git(self.root, "commit", "-q", "--allow-empty", "-m", "init")

    def path(self, rel):
        return os.path.join(self.root, *rel.split("/"))

    def write(self, rel, content):
        path = self.path(rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        mode = "wb" if isinstance(content, bytes) else "w"
        with open(path, mode, **({} if mode == "wb" else {"encoding": "utf-8"})) as f:
            f.write(content)

    def env(self, **extra):
        env = dict(os.environ, CLAUDE_CONFIG_DIR=self.config)
        env.update(extra)
        return env

    def lint(self, *args, cwd=None, env=None):
        """(exit code, stdout JSON or None, stderr)."""
        result = run(LINT, *args, cwd=cwd or self.root, env=env or self.env())
        out = json.loads(result.stdout) if result.stdout.strip() else None
        return result.returncode, out, result.stderr

    def report(self, test, *args):
        return written(test, self, *args)[0]

    def close(self):
        self.tmp.cleanup()


def written(test, p, *args):
    """Lint p; its parsed report, and the raw text of the JSON and Markdown files together."""
    code, out, err = p.lint(*args)
    test.assertIn(code, (0, 1), err)
    raw = read(out["json"])
    return json.loads(raw), raw + read(out["markdown"])


def of(report, check):
    return [f for f in report["findings"] if f["check"] == check]


def coverage(report, check):
    return next(c for c in report["coverage"] if c["check"] == check)


def lint(test, files=None, **kwargs):
    """A fixture project cleaned up after the test, and its lint report."""
    p = Project(files, **kwargs)
    test.addCleanup(p.close)
    return p, p.report(test)


def lint_report(test, files=None, **kwargs):
    return lint(test, files, **kwargs)[1]


# No known token prefix, so report.redact does not mask it.
SECRET = "hunter2hunter2"


def report_without_secret(test, files):
    """The lint report of a fixture project, after asserting that SECRET is nowhere in it."""
    p = Project(files)
    test.addCleanup(p.close)
    r, raw = written(test, p)
    test.assertNotIn(SECRET, raw)
    return r


def quotes(report, check):
    return sorted(loc["quote"] for f in of(report, check) for loc in f["locations"])
