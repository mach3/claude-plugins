import json
import os
import subprocess
import sys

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
    """Run a script, assert it exits 0, and return its JSON output (None when it prints nothing)."""
    result = run(path, *args, cwd=cwd, env=env)
    test.assertEqual(result.returncode, 0, result.stderr)
    return json.loads(result.stdout) if result.stdout else None
