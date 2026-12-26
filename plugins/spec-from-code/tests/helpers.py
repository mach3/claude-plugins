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


def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(content if isinstance(content, bytes) else content.encode("utf-8"))


def read(path):
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def run(path, *args, cwd=None):
    return subprocess.run([sys.executable, path, *args], cwd=cwd, capture_output=True,
                          encoding="utf-8")


def output(result):
    return json.loads(result.stdout) if result.stdout.strip() else None
