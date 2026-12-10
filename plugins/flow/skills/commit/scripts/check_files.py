#!/usr/bin/env python3
"""Flag files that probably should not be committed.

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

USAGE = """\
usage: check_files.py FILE...         check these files in the working tree
       check_files.py --staged        check everything staged
       check_files.py --staged FILE...  check these files as staged
"""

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
PATH_RULES = tuple((c, k, p.lower(), r) for c, k, p, r in PATH_RULES)

CONTENT_RULES = (
    ("AWS access key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,}")),
    ("API key (sk-)", re.compile(r"sk-[A-Za-z0-9_-]{20,}")),
    ("Slack token", re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("hard-coded credential", re.compile(
        # Also as part of a longer name such as DB_PASSWORD or AWS_SECRET_ACCESS_KEY.
        r"(?i)(?<![a-z0-9])(?:[a-z0-9]+_)*"
        r"(?:password|passwd|secret|api[_-]?key|access[_-]?token)(?:_(?:access_)?(?:key|token))?\b"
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
    return text[:6] + "…"  # every content rule matches more than 6 characters


def content_findings(path, text):
    found = []
    for reason, pattern in CONTENT_RULES:
        for match in pattern.finditer(text):
            found.append({"file": path, "category": "secret",
                          "reason": reason, "match": mask(match.group(0))})
    return found


def added_lines(diff):
    """The lines a unified diff adds, without the leading '+'."""
    added, in_hunk = [], False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False  # file headers follow, up to the first @@
        elif line.startswith("@@"):
            in_hunk = True
        elif in_hunk and line.startswith("+"):
            added.append(line[1:])
    return "\n".join(added)


# File names are paths, not patterns: app/[id]/page.tsx must not match app/i/page.tsx.
GIT_ENV = {**os.environ, "GIT_LITERAL_PATHSPECS": "1"}


def git(*args):
    result = subprocess.run(["git", *args], capture_output=True, env=GIT_ENV,
                            text=True, errors="replace", check=False)
    return result.returncode, result.stdout


def git_diff(*args):
    """A diff that must succeed: an empty diff on failure would hide findings."""
    code, out = git("diff", "--no-color", "--no-ext-diff", "--no-textconv", *args)
    if code != 0:
        raise SystemExit("git diff %s failed" % " ".join(args))
    return out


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
            diff = git_diff("--staged", "--diff-filter=d", "--", path)
            if not diff:
                continue
            text = added_lines(diff)
            code, size = git("cat-file", "-s", ":" + path)
            large = code == 0 and int(size) > LARGE_BYTES
        else:
            if not os.path.isfile(path):
                continue  # deleted, or not a file
            tracked = git("ls-files", "--error-unmatch", "--", path)[0] == 0
            if tracked and has_head:
                text = added_lines(git_diff("HEAD", "--", path))
            else:
                text = read_text(path)
            large = os.path.getsize(path) > LARGE_BYTES
        if large:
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
        sys.stderr.write(USAGE)
        return 2

    code, top = git("rev-parse", "--show-toplevel")
    if code != 0:
        sys.stderr.write("not inside a git repository\n")
        return 1
    top = top.strip()
    paths = [os.path.relpath(os.path.abspath(f), top) for f in files]
    os.chdir(top)
    if staged and not paths:
        # -z: names come back unquoted, even with non-ASCII characters.
        out = git_diff("--staged", "--name-only", "-z", "--diff-filter=d")
        paths = [p for p in out.split("\0") if p]

    print(json.dumps(check(paths, staged), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
