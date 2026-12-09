#!/usr/bin/env python3
"""Flag files that probably should not be committed.

usage: check_files.py FILE...         check these files in the working tree
       check_files.py --staged        check everything staged
       check_files.py --staged FILE...  check these files as staged

Paths are taken relative to the current directory. Deleted files are skipped.
Prints one JSON object: {"checked": N, "findings": [...]}. Each finding has
"file", "category" and "reason", and "match" (masked) for secrets found in
the content. Findings are candidates for the user to decide on; the exit
status is 0 whether or not there are any.
"""
import fnmatch
import json
import os
import re
import subprocess
import sys

LARGE_BYTES = 5 * 1024 * 1024
MAX_READ_BYTES = 1024 * 1024

# (category, kind, pattern, reason). kind "name" matches the file name,
# "dir" any directory in the path, "path" the whole path. Case is ignored.
PATH_RULES = (
    ("secret", "name", ".env*", "environment file"),
    ("secret", "name", "credentials.json", "credentials file"),
    ("secret", "name", "*secret*", "name contains 'secret'"),
    ("secret", "name", "*.key", "private key file"),
    ("secret", "name", "*.pem", "certificate or key file"),
    ("secret", "name", "*.p12", "certificate or key file"),
    ("secret", "name", "token.json", "token file"),
    ("secret", "name", "serviceaccount*.json", "service account key"),
    ("build", "dir", "node_modules", "installed dependencies"),
    ("build", "dir", "dist", "build output"),
    ("build", "dir", "build", "build output"),
    ("build", "dir", "vendor", "vendored dependencies"),
    ("build", "dir", "__pycache__", "Python bytecode cache"),
    ("build", "name", "*.min.js", "minified file"),
    ("build", "name", "*.min.css", "minified file"),
    ("build", "name", "*.pyc", "Python bytecode"),
    ("os-editor", "name", ".DS_Store", "macOS metadata"),
    ("os-editor", "name", "Thumbs.db", "Windows metadata"),
    ("os-editor", "name", "*.swp", "editor swap file"),
    ("os-editor", "name", "*.swo", "editor swap file"),
    ("os-editor", "dir", ".idea", "JetBrains settings"),
    ("os-editor", "path", ".vscode/settings.json", "personal VS Code settings"),
    ("binary", "name", "*.zip", "archive"),
    ("binary", "name", "*.tar.gz", "archive"),
    ("binary", "name", "*.mp4", "video"),
    ("binary", "name", "*.mov", "video"),
    ("binary", "name", "*.iso", "disk image"),
    ("log-db", "name", "*.log", "log file"),
    ("log-db", "name", "*.sql", "SQL dump"),
    ("log-db", "name", "*.sqlite", "database file"),
    ("log-db", "name", "*.db", "database file"),
)

CONTENT_RULES = (
    ("AWS access key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,}")),
    ("API key (sk-)", re.compile(r"sk-[A-Za-z0-9_-]{20,}")),
    ("Slack token", re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("hard-coded credential", re.compile(
        r"(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token)\b"
        # A quoted literal, or a bare value with no '.', '(', '$' or '{', so
        # that references such as process.env.PASSWORD are not flagged.
        r"\s*[:=]\s*(?:['\"][^\s'\"]{8,}['\"]|[^\s'\"().${}]{8,}(?=\s|$))")),
)


def path_findings(path):
    parts = path.replace(os.sep, "/").split("/")
    name, dirs = parts[-1].lower(), [p.lower() for p in parts[:-1]]
    whole = "/".join(parts).lower()
    found = []
    for category, kind, pattern, reason in PATH_RULES:
        pattern = pattern.lower()
        if kind == "name":
            hit = fnmatch.fnmatchcase(name, pattern)
        elif kind == "dir":
            hit = pattern in dirs
        else:
            hit = whole == pattern or whole.endswith("/" + pattern)
        if hit:
            found.append({"file": path, "category": category, "reason": reason})
    return found


def mask(text):
    return text[:6] + "…" if len(text) > 6 else "…"


def content_findings(path, text):
    found = []
    for reason, pattern in CONTENT_RULES:
        for match in pattern.finditer(text):
            found.append({"file": path, "category": "secret",
                          "reason": reason, "match": mask(match.group(0))})
    return found


def added_lines(diff):
    """The lines a unified diff adds, without the leading '+'."""
    return "\n".join(
        line[1:] for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )


def git(*args):
    result = subprocess.run(["git", *args], capture_output=True,
                            text=True, errors="replace", check=False)
    return result.returncode, result.stdout


def read_text(path):
    with open(path, "rb") as f:
        data = f.read(MAX_READ_BYTES)
    if b"\0" in data:
        return ""
    return data.decode("utf-8", errors="replace")


def check(paths, staged):
    has_head = git("rev-parse", "--verify", "--quiet", "HEAD")[0] == 0
    findings = []
    checked = 0
    for path in paths:
        if staged:
            _, diff = git("diff", "--staged", "--no-color", "--", path)
            if not diff:
                continue
            text = added_lines(diff)
        else:
            if not os.path.isfile(path):
                continue  # deleted, or not a file
            tracked = git("ls-files", "--error-unmatch", "--", path)[0] == 0
            if tracked and has_head:
                text = added_lines(git("diff", "HEAD", "--no-color", "--", path)[1])
            else:
                text = read_text(path)
            if os.path.getsize(path) > LARGE_BYTES:
                findings.append({"file": path, "category": "binary",
                                 "reason": "larger than 5 MB"})
        checked += 1
        findings.extend(path_findings(path))
        findings.extend(content_findings(path, text))
    return {"checked": checked, "findings": findings}


def main(argv):
    args = argv[1:]
    staged = "--staged" in args
    files = [a for a in args if a != "--staged"]
    if not files and not staged:
        sys.stderr.write(__doc__.split("\n\n")[1] + "\n")
        return 2

    code, top = git("rev-parse", "--show-toplevel")
    if code != 0:
        sys.stderr.write("not inside a git repository\n")
        return 1
    top = top.strip()
    paths = [os.path.relpath(os.path.abspath(f), top) for f in files]
    os.chdir(top)
    if staged and not paths:
        _, out = git("diff", "--staged", "--name-only", "--diff-filter=d")
        paths = [p for p in out.splitlines() if p]

    print(json.dumps(check(paths, staged), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
