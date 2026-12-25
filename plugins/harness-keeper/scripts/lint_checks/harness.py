"""The project layer as the lint checks see it: which files are in scope, their parsed
JSON and their Markdown, read once.
"""
import json
import os
import re
import subprocess

import report

READ_AS_TEXT = (".md", ".json")
SETTINGS = (".claude/settings.json", ".claude/settings.local.json")
LOCAL_FILES = (".claude/settings.local.json", "CLAUDE.local.md")
MEMORY_NAMES = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md")
NESTED_DIRS = ("skills", "rules", "commands", "agents")
EXCLUDED_DIRS = (report.DATA_DIR.split("/")[-1], "worktrees")
SHELL_INFOS = ("", "sh", "bash", "shell", "zsh", "console")
IMPORT_HOPS = 4

FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*([^`\s]*)")
SPAN = re.compile(r"(`+)(.+?)\1")
IMPORT = re.compile(r"(?:(?<=\s)|^)@((?:\\ |\S)+)")
TRAILING_COMMA = re.compile(r",(\s*[}\]])")
SKILL = re.compile(r"(?:^|/)\.claude/skills/([^/]+)/SKILL\.md$")
SKILL_FILE = re.compile(r"^(.*?\.claude/skills/[^/]+)/.+\.md$")
AGENT = re.compile(r"(?:^|/)\.claude/agents/.+\.md$")
COMMAND = re.compile(r"(?:^|/)\.claude/commands/(.+)\.md$")

ACTIONS = {
    "S1": "rewrite", "S2": "rewrite", "S3": "rewrite", "D3": "rewrite", "P1": "rewrite",
    "P6": "rewrite",
    "S4": "fix_reference", "S5": "fix_reference", "D1": "fix_reference", "D2": "fix_reference",
    "P7": "fix_reference",
    "P2": "remove", "P5": "remove", "M1": "remove", "M2": "remove", "M3": "remove",
    "C13": "merge",
}

# Checks whose quote is only a path with list positions: when an entry is removed, the next one
# takes over its quote, and with it its finding ID.
POSITION_CHECKS = ("S2", "P6")
POSITION = re.compile(r"\[\d+\]")


class Skip(Exception):
    """Raised by a check that cannot run; the message is its coverage reason."""


def config_dir():
    return os.path.realpath(os.path.expanduser(
        os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join("~", ".claude")))


def git(root, *args):
    try:
        return subprocess.run(["git", "-C", root, *args], capture_output=True,
                              env=report.git_env())
    except OSError:
        return None


def ls_files(root, *args):
    """Raises OSError when git fails."""
    result = git(root, "ls-files", "-z", *args)
    if result is None or result.returncode != 0:
        raise OSError("git ls-files failed in %s" % root)
    return [os.fsdecode(name) for name in result.stdout.split(b"\0") if name]


def is_utf8(name):
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def inside(path, root):
    return path == root or path.startswith(root + os.sep)


def load_json(path):
    """The parsed JSON object at path, or None when it cannot be read or is not an object."""
    try:
        with open(path, encoding="utf-8") as f:
            value = json.load(f)
    except (OSError, ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def join_path(path, key):
    if isinstance(key, int):
        return "%s[%d]" % (path, key)
    return "%s.%s" % (path, key) if path else key


def without_positions(quote):
    return POSITION.sub("[]", quote)


def finding(check, severity, title, locations, evidence, detail):
    """locations: (file, line, quote) tuples. title, evidence and detail must depend only on
    the check, file and quote, so that findings with one ID are identical."""
    return {
        "check": check, "source": "lint", "severity": severity, "kind": "defect",
        "status": "open", "title": title,
        "locations": [{"file": f, "line": line, "quote": report.redact(quote)}
                      for f, line, quote in locations],
        "evidence": report.redact(evidence),
        "suggestion": {"action": ACTIONS[check], "detail": detail, "reduction_rejected": None},
        "origin": None, "derived_from": None,
    }


def json_quote(path, value):
    """Whole, never shortened: report.py derives a finding's ID from its quotes, so a cut
    quote gives two different values one ID and the report is rejected. The value can be a
    secret; a check that does not need it quotes the path alone."""
    return "%s: %s" % (path, value)


class Markdown:
    def __init__(self, text):
        self.frontmatter = None
        self.frontmatter_closed = True
        self.spans = []
        self.shell_lines = []
        self.prose = []
        self.body = []
        self._scan(text.split("\n"))

    def _scan(self, lines):
        start = 0
        if lines and lines[0].strip() == "---":
            for i in range(1, len(lines)):
                if lines[i].strip() == "---":
                    self.frontmatter = lines[1:i]
                    start = i + 1
                    break
            else:
                self.frontmatter = lines[1:]
                self.frontmatter_closed = False
        fence, info, shell_open, in_comment = None, "", False, False
        for n in range(start, len(lines)):
            line, lineno = lines[n], n + 1
            self.body.append((lineno, line))
            m = FENCE.match(line)
            if fence:
                if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) \
                        and not m.group(2):
                    fence = None
                elif info in SHELL_INFOS and shell_open:
                    stripped = line.strip()
                    if stripped.startswith("$ "):
                        stripped = stripped[2:].lstrip()
                    if stripped:
                        self.shell_lines.append((lineno, stripped))
                    if any(_is_cd(part) for part in _parts(stripped)):
                        shell_open = False
                continue
            if m:
                fence, info, shell_open = m.group(1), m.group(2).lower(), True
                continue
            text, in_comment = _strip_comments(line, in_comment)
            for s in SPAN.finditer(text):
                content = s.group(2).strip()
                if content:
                    self.spans.append((lineno, content))
            self.prose.append((lineno, SPAN.sub(lambda s: " " * len(s.group(0)), text)))

    def code(self):
        return self.spans + self.shell_lines


def _strip_comments(line, in_comment):
    out, i = [], 0
    while i < len(line):
        if in_comment:
            end = line.find("-->", i)
            if end < 0:
                return "".join(out), True
            i, in_comment = end + 3, False
        else:
            begin = line.find("<!--", i)
            if begin < 0:
                out.append(line[i:])
                break
            out.append(line[i:begin])
            i, in_comment = begin + 4, True
    return "".join(out), in_comment


def _parts(text):
    return [part.strip().strip("()").strip() for part in re.split(r"&&|\|\||;|\|", text)]


def _is_cd(part):
    return part == "cd" or part.startswith("cd ")


def commands(md):
    """(line, command) for each command in code spans and shell blocks, split at && || ; |,
    up to the first cd: what follows runs in another directory."""
    out = []
    for lineno, text in md.code():
        for part in _parts(text):
            if _is_cd(part):
                break
            if part:
                out.append((lineno, part))
    return out


def code_tokens(md):
    return [(lineno, tok.strip("'\"")) for lineno, cmd in commands(md) for tok in cmd.split()]


def imports(md):
    out = []
    for lineno, text in md.prose:
        for m in IMPORT.finditer(text):
            written = m.group(1)
            if written[0] in "\"'" or written.startswith("~") or written.startswith("/"):
                continue
            out.append((lineno, "@" + written, written.replace("\\ ", " ")))
    return out


class JsonFile:
    def __init__(self, state, value=None, line=None, message=None):
        self.state = state
        self.value = value
        self.line = line
        self.message = message


def parse_json(text):
    try:
        return JsonFile("ok", json.loads(text))
    except (ValueError, RecursionError) as e:
        line, message = getattr(e, "lineno", None), getattr(e, "msg", str(e))
    try:
        return JsonFile("trailing", json.loads(TRAILING_COMMA.sub(r"\1", text)), line, message)
    except (ValueError, RecursionError):
        return JsonFile("error", None, line, message)


def is_harness(rel, in_git):
    parts = rel.split("/")
    if parts[-1] in MEMORY_NAMES and (in_git or len(parts) == 1):
        return True
    if rel == ".mcp.json":
        return True
    if parts[0] == ".claude":
        return len(parts) > 1 and not (len(parts) > 2 and parts[1] in EXCLUDED_DIRS)
    if in_git:
        for i in range(1, len(parts) - 2):
            if parts[i] == ".claude" and parts[i + 1] in NESTED_DIRS:
                return True
    return False


class Harness:
    def __init__(self, root, in_git):
        self.root = os.path.realpath(root)
        self.in_git = in_git
        self.config_dir = config_dir()
        self.files = []
        self._seen = set()
        self.skipped = []
        self.text = {}
        self.undecodable = []
        self.json = {}
        self.markdown = {}
        self.import_files = set()
        self.transcripts = None
        self._discover()

    def abs(self, rel):
        return os.path.join(self.root, *rel.split("/"))

    def rel(self, path):
        return os.path.relpath(path, self.root).replace(os.sep, "/")

    def exists(self, rel):
        return os.path.exists(self.abs(rel))

    def _candidates(self):
        if self.in_git:
            names = ls_files(self.root, "--cached", "--others", "--exclude-standard")
        else:
            names = [n for n in os.listdir(self.root) if os.path.isfile(os.path.join(self.root, n))]
            names += self._walk(".claude")
        return names + [rel for rel in LOCAL_FILES if self.exists(rel)]

    def _walk(self, top):
        out = []
        for dirpath, dirnames, filenames in os.walk(self.abs(top)):
            rel_dir = self.rel(dirpath)
            if rel_dir == ".claude":
                dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS]
            out += ["%s/%s" % (rel_dir, f) for f in filenames]
        return out

    def _accept(self, rel):
        if not is_utf8(rel):
            self.skipped.append({"path": rel.encode("utf-8", "backslashreplace").decode("utf-8"),
                                 "reason": "the name cannot be written as UTF-8"})
            return False
        if "\\" in rel:
            self.skipped.append({"path": rel, "reason": "the name contains a backslash"})
            return False
        if not inside(os.path.realpath(self.abs(rel)), self.root):
            self.skipped.append({"path": rel, "reason": "it resolves outside the root"})
            return False
        return os.path.isfile(self.abs(rel))

    def add(self, rel):
        if rel in self._seen:
            return
        self._seen.add(rel)
        if not rel.endswith(READ_AS_TEXT):
            self.files.append(rel)
            return
        try:
            with open(self.abs(rel), "rb") as f:
                data = f.read()
        except OSError as e:
            self.skipped.append({"path": rel, "reason": "it cannot be read: %s" % e.strerror})
            return
        self.files.append(rel)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            self.undecodable.append(rel)
            return
        self.text[rel] = text
        if rel.endswith(".json"):
            self.json[rel] = parse_json(text)
        else:
            self.markdown[rel] = Markdown(text)

    def _discover(self):
        for rel in sorted(set(self._candidates())):
            if is_harness(rel, self.in_git) and self._accept(rel):
                self.add(rel)
        queue = [rel for rel in self.files if rel.split("/")[-1] in MEMORY_NAMES]
        self.import_files.update(queue)
        for _ in range(IMPORT_HOPS):
            found = []
            for rel in queue:
                for _, _, target, _ in self.import_targets(rel):
                    if target and target not in self.import_files and self.exists(target) \
                            and self._accept(target):
                        self.add(target)
                        self.import_files.add(target)
                        found.append(target)
            queue = found
        self.files.sort()

    def import_targets(self, rel):
        """(line, written, target, full) for each import candidate in rel: target is relative
        to the root, or None when the import points outside it; full is the absolute path."""
        md = self.markdown.get(rel)
        if md is None:
            return []
        base = os.path.dirname(self.abs(rel))
        out = []
        for lineno, written, path in imports(md):
            full = os.path.normpath(os.path.join(base, path))
            if not (path.endswith(".md") or os.path.exists(full)):
                continue
            target = self.rel(full) if inside(full, self.root) else None
            out.append((lineno, written, target, full))
        return out

    def md_files(self):
        return sorted(self.markdown)

    def json_value(self, rel, skip=True):
        """The parsed value of rel, or None when it is not in the set. When rel did not
        parse or is not valid UTF-8, raises Skip so the check is not recorded as having run
        on it, or returns None with skip=False."""
        parsed = self.json.get(rel)
        if rel in self.undecodable:
            problem = "is not valid UTF-8"
        elif parsed is not None and parsed.state == "error":
            problem = "did not parse"
        else:
            return parsed.value if parsed is not None else None
        if skip:
            raise Skip("%s %s (S1)" % (rel, problem))
        return None

    def json_get(self, rel, key, kind, skip=True):
        """rel's top-level key when the file is an object and the value is of kind, else
        None; raises Skip like json_value."""
        data = self.json_value(rel, skip)
        value = data.get(key) if isinstance(data, dict) else None
        return value if isinstance(value, kind) else None

    def read_project_file(self, rel):
        try:
            with open(self.abs(rel), encoding="utf-8") as f:
                return f.read()
        except (OSError, UnicodeDecodeError):
            return None
