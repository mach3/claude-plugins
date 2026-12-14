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


def repo_with_worktree(tmp, files=None, gitignore=""):
    """A main checkout with one commit and a linked worktree on branch `work`.

    files are written to the main checkout after the commit, as untracked files."""
    main = os.path.join(tmp, "main")
    os.makedirs(main)
    git(main, "init", "-q")
    write(os.path.join(main, ".gitignore"), gitignore)
    write(os.path.join(main, "README.md"), "readme\n")
    git(main, "add", ".")
    git(main, "commit", "-q", "-m", "init")
    worktree = os.path.join(tmp, "wt")
    git(main, "worktree", "add", "-q", "-b", "work", worktree)
    for rel, text in (files or {}).items():
        write(os.path.join(main, rel), text)
    return os.path.realpath(main), os.path.realpath(worktree)


def bare_layout(tmp):
    """A bare repository with two linked worktrees, `main` and `feature`."""
    seed = os.path.join(tmp, "seed")
    os.makedirs(seed)
    git(seed, "init", "-q")
    write(os.path.join(seed, ".gitignore"), ".env\n")
    git(seed, "add", ".")
    git(seed, "commit", "-q", "-m", "init")
    bare = os.path.join(tmp, "repo.git")
    git(tmp, "clone", "-q", "--bare", seed, bare)
    main = os.path.join(tmp, "main")
    feature = os.path.join(tmp, "feature")
    git(bare, "worktree", "add", "-q", main, "main")
    git(bare, "worktree", "add", "-q", "-b", "feature", feature)
    return os.path.realpath(main), os.path.realpath(feature)
