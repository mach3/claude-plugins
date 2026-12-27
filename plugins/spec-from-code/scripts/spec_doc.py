#!/usr/bin/env python3
"""Find, check, stamp and install the documents of /spec-from-code:map and clarify.

usage:
  spec_doc.py find
      Print the directories that hold this plugin's documents, the documents, and the map's
      features. Without any, "candidates" lists other directories named spec or specs that
      hold Markdown.
  spec_doc.py prepare SCRATCHPAD (SLUG | map) [--dir DIR]
      Create a run directory with a draft of the document, and print where the draft is, which
      commit it describes, and where to read the source at that commit.
  spec_doc.py check RUN
      Check the draft against the format in skills/clarify/format.md.
  spec_doc.py excerpts RUN [ID...]
      Print the code the items cite, at the document's commit, and save it as RUN/excerpts.txt.
  spec_doc.py stamp RUN ID...
      Stamp the decisions of these items in the draft.
  spec_doc.py finish RUN
      Check the draft again and replace the document with it.

Exit codes: 0 on success; 1 when check found errors, or finish refused because of them; 2 when
the command could not run, with the reason on stderr.

Outside the run directory, the only file this script writes is the document, in finish. The only
external program is git, and it never changes the repository.
"""
import argparse
import datetime
import hashlib
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import traceback

DEFAULT_DIR = "docs/specs"
FORMAT = "1"
MARK = "spec-from-code"
STATE, DRAFT, ORIGINAL, EXCERPTS = "state.json", "draft.md", "original.md", "excerpts.txt"
# ls-remote can hang on an unresponsive origin.
LS_REMOTE_TIMEOUT_SECONDS = 20
HEAD_BYTES = 2048
LISTED = 50
# Without the LFS variable, copying a tree would download every large file. Without the locks
# variable, git status rewrites the index when only a file's time has changed.
GIT_ENV = dict(os.environ, LC_ALL="C", GIT_TERMINAL_PROMPT="0", GIT_LFS_SKIP_SMUDGE="1",
               GIT_OPTIONAL_LOCKS="0")

SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
RESERVED = ("map", "readme")
ID = re.compile(r"[BIUP]-\d{3,}")
SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
SECTION = re.compile(r"## (.*?)\s*<!--\s*([a-z]+)\s*-->")
ITEM = re.compile(r"### ([^\s:]+): (\S.*)")
FIELD = re.compile(r"- ([A-Z][A-Za-z]*(?: [A-Za-z]+)*):(?:\s+(.*))?")
COVERAGE = re.compile(r"- ([a-z]+): (\S.*)")
FENCE = re.compile(r" {0,3}(`{3,}(?=[^`]*$)|~{3,})(.*)")
STEP = re.compile(r"\s+\d+[.)] \S")
CITATION = re.compile(r"`([^`]+):(\d+)(?:-(\d+))?`")
COMMIT_REF = re.compile(r"`([0-9a-f]{7,64})`")
ENTRY = re.compile(r"(?:screen|api|batch|integration) \S.* (`[^`]+`)")

SECTIONS = {
    "scope": None, "assumptions": "B", "states": "B", "operations": "B", "contracts": "B",
    "rules": "B", "intent": "I", "unknowns": "U", "properties": "P", "coverage": None,
}
TOPICS = ("states", "operations", "transactions", "failures", "retries", "concurrency",
          "screens", "apis", "database", "batches", "integrations")
SECTION_FIELDS = {
    "states": ("Initial", "Transitions"),
    "operations": ("Actor", "Precondition", "Steps", "Failures", "Retries", "Concurrency"),
}
REQUIRED = {
    "B": ("Evidence",),
    "I": ("Evidence", "Status"),
    "U": ("Ask", "Related"),
    "P": ("Based on", "Kind", "Tool", "Current code", "Status"),
    "F": ("Status", "Reason"),
}
DECISION_FIELDS = {
    "B": ("Decision", "Target", "Reason", "By", "On", "Stamp"),
    "I": ("By", "On", "Stamp"),
    "U": ("Answer", "By", "On", "Stamp"),
    "P": ("By", "On", "Stamp"),
    "F": (),
}
OPTIONAL = {
    "B": ("Searched", "Suspected bug", "Withdrawn"),
    "I": ("Searched", "Withdrawn"),
    "U": ("Withdrawn",),
    "P": ("Withdrawn",),
    "F": ("Entry", "Order"),
}
REPEATABLE = ("Evidence", "Entry")
STATUSES = {"I": ("inferred", "confirmed", "rejected"),
            "P": ("candidate", "confirmed", "rejected"),
            "F": ("present", "removed")}
KINDS = ("state-ordering", "calculation", "data-permission", "coding-rule")
NOT_CONTENT = ("Status", "Decision", "Target", "Reason", "Answer", "By", "On", "Stamp",
               "Withdrawn")
NOT_STAMPED = ("Tool", "Current code", "Related", "Stamp", "Withdrawn")


class SpecError(Exception):
    pass


def run_git(root, *args, env=None, timeout=None, data=None):
    try:
        return subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=root,
                              env=env or GIT_ENV, capture_output=True, timeout=timeout,
                              input=data)
    except FileNotFoundError:
        raise SpecError("git is not installed, or the directory %s is gone" % root)


def git(root, *args, **kwargs):
    result = run_git(root, *args, **kwargs)
    if result.returncode != 0:
        raise SpecError(os.fsdecode(result.stderr).strip() or "git %s failed" % args[0])
    return result.stdout


def git_ok(root, *args, **kwargs):
    result = run_git(root, *args, **kwargs)
    return os.fsdecode(result.stdout).strip() if result.returncode == 0 else None


def read_blobs(root, names, env=None):
    # One git process per file took 9 seconds for 1,000 files; one for all takes 0.1.
    if not names:
        return []
    output = git(root, "cat-file", "--batch", env=env,
                 data=os.fsencode("".join(n + "\n" for n in names)))
    blobs, start = [], 0
    for _ in names:
        newline = output.index(b"\n", start)
        size = output[start:newline].split()[-1]
        start = newline + 1
        if size.isdigit():
            blobs.append(output[start:start + int(size)])
            start += int(size) + 1
        else:
            blobs.append(None)
    return blobs


def paths(output):
    return [os.fsdecode(raw) for raw in output.split(b"\0") if raw]


def toplevel():
    result = run_git(os.getcwd(), "rev-parse", "--show-toplevel")
    root = os.fsdecode(result.stdout).strip()
    if not root:
        raise SpecError("no git work tree here, and this plugin records the commit it read: %s"
                        % (os.fsdecode(result.stderr).strip() or "this is a bare repository"))
    if git_ok(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}") is None:
        raise SpecError("the repository has no commit yet; this plugin records the commit it read")
    return os.path.realpath(root)


def has_commit(root, commit):
    return git_ok(root, "cat-file", "-e", commit + "^{commit}") is not None


def default_branch(root):
    try:
        out = git_ok(root, "ls-remote", "--symref", "origin", "HEAD",
                     timeout=LS_REMOTE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        out = None
    m = re.search(r"^ref: refs/heads/(\S+)\tHEAD$", out or "", re.M)
    if m:
        return m.group(1)
    head = git_ok(root, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD")
    return head.removeprefix("refs/remotes/origin/") if head else None


def changed_paths(root, before, after):
    return paths(git(root, "diff", "--name-only", "-z", "--no-renames", "--no-ext-diff",
                     before, after, "--"))


def choose_commit(root, documents):
    head = git_ok(root, "rev-parse", "HEAD")
    branch = default_branch(root)
    base = branch and git_ok(root, "merge-base", "HEAD", "refs/remotes/origin/" + branch)
    if not base:
        return head
    return head if source_changes(root, base, changed_paths(root, base, head), documents) else base


def source_changes(root, commit, changed, documents):
    changed = set(changed) - documents
    return sorted(changed.difference(documents_at(root, (commit, "HEAD", ""), changed)))


def documents_at(root, revisions, files):
    names = [(p, "%s:%s" % (revision, p)) for p in files
             if p.endswith(".md") and "\n" not in p for revision in revisions]
    blobs = read_blobs(root, [name for _, name in names])
    return {p: blob for (p, _), blob in zip(names, blobs) if blob is not None and kind_in(blob)}


def work_tree_changes(root, commit, documents):
    # Not git diff, which rewrites the index whatever GIT_OPTIONAL_LOCKS says.
    status = paths(git(root, "status", "--porcelain", "-z", "--no-renames", "-uall"))
    changed = [entry[3:] for entry in status] + changed_paths(root, commit, "HEAD")
    return source_changes(root, commit, changed, documents)


def not_compared(root):
    # git status says nothing about files marked skip-worktree (S; sparse checkouts use it) or
    # assume-unchanged (lower case).
    return [entry[2:] for entry in paths(git(root, "ls-files", "-v", "-z"))
            if entry[0] == "S" or entry[0].islower()]


def export_tree(root, commit, run):
    # git archive would leave out export-ignore files.
    env = dict(GIT_ENV, GIT_INDEX_FILE=os.path.join(run, "index"))
    # ripgrep, which the Grep tool runs, applies the run's .gitignore to a search in here too.
    # One level up, this .ignore would also show the copy to searches of the whole repository.
    target = os.path.join(run, "export", "source")
    os.makedirs(target)
    write_bytes(os.path.join(run, "export", ".ignore"), b"!*\n")
    git(root, "read-tree", commit, env=env)
    git(root, "checkout-index", "--all", "--prefix=" + target + "/", env=env)
    return target


class Tree:
    def __init__(self, root, commit):
        self.root, self.commit = root, commit
        self.modes, self.objects, self.blobs = {}, {}, {}
        for entry in paths(git(root, "ls-tree", "-r", "-z", commit)):
            meta, _, path = entry.partition("\t")
            self.modes[path], _, self.objects[path] = meta.split()

    def problem(self, path, start, end):
        parts = path.split("/")
        for i in range(1, len(parts) + 1):
            mode = self.modes.get("/".join(parts[:i]))
            if mode == "160000":
                return "%s is in a submodule, which cannot be cited" % path
            if mode == "120000":
                return "%s is behind a symlink; cite the real file" % path
        if path not in self.modes:
            return "%s is not a file at commit %s" % (path, self.commit[:12])
        count = len(self.lines(path))
        if not 1 <= start <= end <= count:
            return "%s has %d lines, so %d-%d cannot be cited" % (path, count, start, end)
        return None

    def load(self, wanted):
        files = [p for p in wanted if self.modes.get(p, "").startswith("100")
                 and p not in self.blobs]
        for path, blob in zip(files, read_blobs(self.root, [self.objects[p] for p in files])):
            if blob is None:
                raise SpecError("git cannot read %s at commit %s" % (path, self.commit[:12]))
            self.blobs[path] = decode(blob).split("\n")
            if self.blobs[path][-1] == "":
                self.blobs[path].pop()

    def lines(self, path):
        if path not in self.blobs:
            self.load([path])
        return self.blobs[path]


def decode(data):
    # EUC-JP before CP932: CP932 reads EUC-JP katakana as other characters without an error.
    for encoding in ("utf-8", "euc_jp", "cp932"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


class Item:
    def __init__(self, ident, title, line, section):
        self.id, self.title, self.line, self.section = ident, title, line, section
        self.kind = "F" if section == "features" else ident[0]
        self.statement, self.fields, self.steps = [], [], []

    def all(self, name):
        return [(value, line) for n, value, line in self.fields if n == name]

    def get(self, name):
        return next((value for n, value, _ in self.fields if n == name), None)

    def line_of(self, name):
        return next((line for n, _, line in self.fields if n == name), self.line)

    def decided_field(self):
        if self.kind in ("I", "P"):
            return "Status" if self.get("Status") in ("confirmed", "rejected") else None
        name = {"B": "Decision", "U": "Answer"}.get(self.kind)
        return name if self.get(name) is not None else None

    def decided(self):
        return self.decided_field() is not None and self.get("Stamp") != "pending"

    def withdrawn(self):
        return self.get("Withdrawn") is not None

    def _digest(self, skip):
        def trim(lines):
            return "\n".join(line.strip() for line in lines).strip()
        fields = sorted(((n, v.strip()) for n, v, _ in self.fields if n not in skip),
                        key=lambda field: field[0])
        text = json.dumps([self.title.strip(), trim(self.statement), fields, trim(self.steps)],
                          ensure_ascii=False)
        return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()

    def content(self):
        return self._digest(NOT_CONTENT)

    def stamp(self):
        return self._digest(NOT_STAMPED)[:12]


class Document:
    def __init__(self, text):
        self.meta, self.title, self.legend = {}, None, False
        self.sections, self.items, self.coverage, self.problems = {}, [], [], []
        self._parse(text.removeprefix("\ufeff").replace("\r\n", "\n").split("\n"))

    def problem(self, line, message, ident=None):
        self.problems.append({"line": line, "id": ident, "message": message})

    def _parse(self, lines):
        start = 0
        if lines[0].strip() == "---":
            end = next((i for i, l in enumerate(lines[1:], 1) if l.strip() == "---"), None)
            if end is None:
                self.problem(1, "the frontmatter is not closed")
                return
            for i in range(1, end):
                key, colon, value = lines[i].partition(":")
                if colon:
                    self.meta[key.strip()] = value.strip()
            start = end + 1
        section, item, fence = None, None, None
        for number, line in enumerate(lines[start:], start + 1):
            m = FENCE.fullmatch(line.rstrip())
            if fence:
                if m and m.group(1).startswith(fence) and not m.group(2).strip():
                    fence = None
                self._text(section, item, line, number)
            elif m:
                fence = m.group(1)
                self._text(section, item, line, number)
            elif line.startswith("## "):
                section, item = self._section(line.rstrip(), number), None
            elif line.startswith("### ") and section not in (None, "scope", "coverage"):
                item = self._item(line.rstrip(), number, section)
            elif line.startswith("# ") and self.title is None and section is None:
                self.title = line[2:].strip()
            else:
                self._line(section, item, line.rstrip(), number)
        if fence:
            self.problem(len(lines), "a code fence is not closed")

    def _section(self, line, number):
        m = SECTION.fullmatch(line)
        if not m:
            self.problem(number, "section heading without its <!-- key --> comment")
            return "?"
        key = m.group(2)
        if key in self.sections:
            self.problem(number, "section %s appears twice" % key)
        self.sections[key] = number
        return key

    def _item(self, line, number, section):
        m = ITEM.fullmatch(line)
        if not m or not (section == "features" or ID.fullmatch(m.group(1))):
            self.problem(number, "item heading is not `### <ID>: <title>`")
            return None
        item = Item(m.group(1), m.group(2), number, section)
        self.items.append(item)
        return item

    def _line(self, section, item, line, number):
        m = FIELD.fullmatch(line)
        if item and m:
            item.fields.append((m.group(1), m.group(2) or "", number))
        elif item and item.fields and item.fields[-1][0] == "Steps" and line.startswith((" ", "\t")):
            item.steps.append(line)
        elif section == "coverage" and line:
            c = COVERAGE.fullmatch(line)
            if c:
                self.coverage.append((c.group(1), c.group(2), number))
            else:
                self.problem(number, "coverage line is not `- <topic>: <IDs>` or "
                                     "`- <topic>: none (<where>)`")
        else:
            self._text(section, item, line, number)

    def _text(self, section, item, line, number):
        if not line.strip():
            if item and not item.fields:
                item.statement.append("")
        elif section is None:
            self.legend = True
        elif item and item.fields:
            self.problem(number, "text after the fields; put it in the statement above them",
                         item.id)
        elif item:
            item.statement.append(line)
        elif section not in ("scope", "?"):
            self.problem(number, "text outside an item in section %s" % section)

    def by_id(self):
        return {item.id: item for item in self.items}


def parse_bytes(data, name):
    try:
        return Document(data.decode("utf-8"))
    except UnicodeDecodeError:
        raise SpecError("%s is not UTF-8" % name)


def ids_in(value):
    parts = [part.strip() for part in value.split(",")]
    return parts if all(ID.fullmatch(part) for part in parts) else None


def item_refs(item, name):
    value = item.get(name) or ""
    if name == "Current code":
        value = value[len("violated by "):] if value.startswith("violated by ") else ""
    return ids_in(value) or []


def cited_paths(doc):
    found = set()
    for item in doc.items:
        for value, _ in item.all("Evidence") + item.all("Entry"):
            m = CITATION.search(value)
            if m:
                found.add(m.group(1))
    return found


def frontmatter_kind(path):
    if os.path.islink(path) or not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        return kind_in(f.read(HEAD_BYTES))


def kind_in(data):
    head = data[:HEAD_BYTES].decode("utf-8", "replace").removeprefix("\ufeff")
    head = head.replace("\r\n", "\n")
    m = re.match(r"---\n(.*?)(?:\n---|\Z)", head, re.S)
    found = m and re.search(r"^%s:[ \t]*(\S+)" % MARK, m.group(1), re.M)
    return found.group(1) if found else None


def markdown_files(root):
    listed = paths(git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard"))
    return sorted({p for p in listed if p.endswith(".md")})


def own_documents(root, files):
    return {p for p in files if frontmatter_kind(os.path.join(root, p))}


def hidden_documents(root, unseen):
    files = [p for p in unseen if p.endswith(".md") and "\n" not in p
             and not os.path.lexists(os.path.join(root, p))]
    # In a partial clone git would download each of these files, one at a time.
    # GIT_NO_LAZY_FETCH stops that from git 2.45 on.
    blobs = dict(zip(files, read_blobs(root, [":" + p for p in files],
                                       dict(GIT_ENV, GIT_NO_LAZY_FETCH="1"))))
    return ({p: blob for p, blob in blobs.items() if blob is not None and kind_in(blob)},
            [p for p in files if blobs[p] is None])


def not_checked_out(rel):
    return ("%s is in the repository but not checked out here; check it out first (in a sparse "
            "checkout: `git sparse-checkout add %s`)" % (rel, posixpath.dirname(rel) or "."))


def find():
    root = toplevel()
    files = markdown_files(root)
    documents, features = [], []
    hidden, not_downloaded = hidden_documents(root, not_compared(root))
    for rel in sorted(own_documents(root, files).union(hidden)):
        try:
            doc = parse_bytes(hidden.get(rel) or read_bytes(os.path.join(root, rel)), rel)
        except SpecError as e:
            documents.append({"path": rel, "error": str(e)})
            continue
        kind = doc.meta.get(MARK)
        documents.append({"path": rel, "kind": kind, "slug": doc.meta.get("feature"),
                          "title": doc.title, "commit": doc.meta.get("commit")})
        if rel in hidden:
            documents[-1]["error"] = not_checked_out(rel)
        if kind == "map":
            features += [{"slug": i.id, "title": i.title, "status": i.get("Status"),
                          "order": i.get("Order"), "map": rel} for i in doc.items]
    specified = {(posixpath.dirname(d["path"]), d.get("slug")): d["path"] for d in documents}
    for feature in features:
        feature["document"] = specified.get((posixpath.dirname(feature["map"]), feature["slug"]))
    candidates = set()
    if not documents:
        for rel in files:
            parts = rel.split("/")[:-1]
            for i, part in enumerate(parts, 1):
                if part.lower() in ("spec", "specs"):
                    candidates.add("/".join(parts[:i]))
                    break
    return {"directories": sorted({posixpath.dirname(d["path"]) or "." for d in documents}),
            "documents": documents, "features": features, "default": DEFAULT_DIR,
            "default_has_markdown": DEFAULT_DIR in candidates,
            "candidates": sorted(candidates - {DEFAULT_DIR}),
            "not_downloaded": not_downloaded[:LISTED], "not_downloaded_count": len(not_downloaded)}


def resolve_dir(root, given, documents):
    if given is None:
        found = sorted({posixpath.dirname(p) for p in documents})
        if len(found) > 1:
            raise SpecError("several directories hold this plugin's documents; pass --dir with "
                            "one of: %s" % ", ".join(d or "." for d in found))
        given = found[0] if found else DEFAULT_DIR
    path = os.path.realpath(os.path.join(root, given))
    if path != root and not path.startswith(root + os.sep):
        raise SpecError("%s is outside the repository" % given)
    rel = os.path.relpath(path, root).replace(os.sep, "/")
    return "" if rel == "." else rel


def skeleton(slug, commit):
    kind = "map" if slug == "map" else "feature"
    lines = ["---", "%s: %s" % (MARK, kind), "format: " + FORMAT, "commit: " + commit]
    if kind == "feature":
        lines.append("feature: " + slug)
    lines += ["---", "", "# ", ""]
    for key in (["features"] if kind == "map" else SECTIONS):
        lines += ["## %s <!-- %s -->" % (key.capitalize(), key), ""]
    return "\n".join(lines).encode("utf-8")


def read_original(root, rel, kind, unseen):
    path = os.path.join(root, rel)
    if not os.path.lexists(path):
        if rel in unseen:
            raise SpecError(not_checked_out(rel))
        return None
    found = frontmatter_kind(path)
    if found != kind:
        raise SpecError("%s exists and is not a %s document of this plugin; choose another "
                        "directory or slug" % (rel, kind))
    return read_bytes(path)


def refuse_second_document(root, rel, slug, documents, hidden):
    for other in sorted(documents.union(hidden) - {rel}):
        if posixpath.dirname(other) == posixpath.dirname(rel) and slug != "map":
            data = hidden.get(other) or read_bytes(os.path.join(root, other))
            if Document(data.decode("utf-8", "replace")).meta.get("feature") == slug:
                hint = "; " + not_checked_out(other) if other in hidden else ""
                raise SpecError(
                    "%s and %s both hold the feature %s; remove one, or change its `feature:` and "
                    "file name%s" % (rel, other, slug, hint) if os.path.lexists(os.path.join(root, rel))
                    else "%s already holds the feature %s; rename the file to %s, or its "
                         "`feature:` to the file's name%s" % (other, slug, rel, hint))


def prepare(scratchpad, slug, given_dir):
    root = toplevel()
    if not SLUG.fullmatch(slug) or (slug in RESERVED and slug != "map"):
        raise SpecError("%r is not a usable slug; use lowercase words joined by hyphens, other "
                        "than %s" % (slug, " and ".join(RESERVED)))
    if not os.path.isdir(scratchpad):
        raise SpecError("%s is not a directory" % scratchpad)
    kind = "map" if slug == "map" else "feature"
    documents = own_documents(root, markdown_files(root))
    unseen = not_compared(root)
    hidden, _ = hidden_documents(root, unseen)
    directory = resolve_dir(root, given_dir, documents.union(hidden))
    rel = posixpath.join(directory, slug + ".md")
    original = read_original(root, rel, kind, unseen)
    refuse_second_document(root, rel, slug, documents, hidden)
    documents.add(rel)

    if original is None:
        commit = choose_commit(root, documents)
        draft, cited = skeleton(slug, commit), set()
    else:
        doc = parse_bytes(original, rel)
        if doc.meta.get("format") != FORMAT:
            raise SpecError("%s has format %s; this version of the plugin reads format %s"
                            % (rel, doc.meta.get("format"), FORMAT))
        commit = doc.meta.get("commit", "")
        if not SHA.fullmatch(commit):
            raise SpecError("%s has no full commit SHA in its frontmatter" % rel)
        draft, cited = original, cited_paths(doc)
        if kind == "map":
            commit = choose_commit(root, documents)
            draft = re.sub(rb"(?m)^commit:[^\r\n]*", b"commit: " + commit.encode(), original,
                           count=1)

    available = has_commit(root, commit)
    uncommitted = work_tree_changes(root, "HEAD", documents)
    present = [p for p in unseen if os.path.lexists(os.path.join(root, p))]
    run = tempfile.mkdtemp(prefix="spec-%s-" % slug, dir=os.path.realpath(scratchpad))
    # The scratchpad may be in the repository, where git would list this run's files.
    write_bytes(os.path.join(run, ".gitignore"), b"*\n")
    source, changed = None, []
    if available:
        same = not unseen and not work_tree_changes(root, commit, documents)
        source = root if same else export_tree(root, commit, run)
        changed = sorted(cited & set(changed_paths(root, commit, "HEAD")))
    if original is not None:
        write_bytes(os.path.join(run, ORIGINAL), original)
    write_bytes(os.path.join(run, DRAFT), draft)
    state = {"root": root, "document": rel, "slug": slug, "kind": kind, "commit": commit,
             "commit_available": available, "source_root": source, "changed_since": changed,
             "uncommitted": uncommitted[:LISTED], "uncommitted_count": len(uncommitted),
             "not_compared": present[:LISTED], "not_compared_count": len(present)}
    write_bytes(os.path.join(run, STATE), json.dumps(state).encode("utf-8"))
    return dict({"run": run, "draft": os.path.join(run, DRAFT), "new": original is None}, **state)


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def write_bytes(path, data):
    with open(path, "wb") as f:
        f.write(data)


def replace_file(path, data):
    mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else None
    if mode is None:
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o666 & ~umask
    handle, temporary = tempfile.mkstemp(prefix=".spec-", dir=os.path.dirname(path))
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(data)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


class Run:
    def __init__(self, path):
        self.path = path
        try:
            with open(os.path.join(path, STATE), encoding="utf-8") as f:
                self.state = json.load(f)
        except (OSError, ValueError):
            raise SpecError("%s is not a run directory made by prepare" % path)
        self.root = self.state["root"]
        slug, document = self.state["slug"], self.state["document"]
        if (self.root != toplevel() or not SHA.fullmatch(self.state["commit"])
                or not SLUG.fullmatch(slug) or posixpath.basename(document) != slug + ".md"
                or document != posixpath.normpath(document) or document.startswith(("/", "../"))):
            raise SpecError("%s was not made by prepare in this repository" % path)
        self.draft_path = os.path.join(path, DRAFT)
        self.draft = read_bytes(self.draft_path)
        self.doc = parse_bytes(self.draft, "the draft")
        original = os.path.join(path, ORIGINAL)
        self.original = read_bytes(original) if os.path.exists(original) else None
        self.before = parse_bytes(self.original, "the original") if self.original else None
        self._tree = None

    @property
    def tree(self):
        if self._tree is None:
            self._tree = Tree(self.root, self.state["commit"])
            self._tree.load(cited_paths(self.doc))
        return self._tree

    def committed(self):
        name = "HEAD:" + self.state["document"]
        result = run_git(self.root, "cat-file", "blob", name)
        if result.returncode != 0:
            return None
        doc = Document(result.stdout.decode("utf-8", "replace"))
        return doc if MARK in doc.meta else None


class Checker:
    def __init__(self, run):
        self.run, self.doc, self.state = run, run.doc, run.state
        self.before = run.before.by_id() if run.before else {}
        self.errors = list(run.doc.problems)
        self.unchecked = []

    def add(self, line, message, ident=None):
        self.errors.append({"line": line, "id": ident, "message": message})

    def error(self, item, message, field=None):
        self.add(item.line_of(field) if field else item.line, message, item.id)

    def doc_error(self, message, line=1):
        self.add(line, message)

    def check(self):
        self._frontmatter()
        self._sections()
        seen = set()
        for item in self.doc.items:
            if item.id in seen:
                self.error(item, "%s is used twice" % item.id)
            seen.add(item.id)
            self._fields(item)
            if item.kind == "F":
                self._feature(item)
            else:
                self._values(item)
                self._decision(item)
            self._citations(item)
        self._references()
        self._coverage(seen)
        self._kept(seen)
        changed = self._changed()
        now = self.doc.by_id()
        lost = [ident for ident, item in self.before.items() if item.kind != "F"
                and item.decided() and item.get("Stamp")
                and not (ident in now and now[ident].decided())]
        self.errors.sort(key=lambda e: e["line"])
        return {"errors": self.errors, "unchecked": self.unchecked, "changed_items": changed,
                "stamped": self._stamped(), "lost_decisions": lost, "open": self._open()}

    def _frontmatter(self):
        want = {MARK: self.state["kind"], "format": FORMAT, "commit": self.state["commit"]}
        if self.state["kind"] == "feature":
            want["feature"] = self.state["slug"]
        for key, value in want.items():
            if self.doc.meta.get(key) != value:
                self.doc_error("frontmatter %s must be %s" % (key, value))
        if not self.doc.title:
            self.doc_error("the document has no `# ` title")
        if not self.doc.legend:
            self.doc_error("the document has no legend under its title")

    def _sections(self):
        known = ("features",) if self.state["kind"] == "map" else tuple(SECTIONS)
        for key in known:
            if key not in self.doc.sections:
                self.doc_error("section %s is missing" % key)
        for key, line in self.doc.sections.items():
            if key not in known:
                self.doc_error("unknown section %s" % key, line)

    def _fields(self, item):
        if item.section in SECTIONS and SECTIONS[item.section] != item.kind:
            self.error(item, "%s does not belong in section %s" % (item.id, item.section))
        if item.kind != "F" and not "".join(item.statement).strip():
            self.error(item, "%s has no statement" % item.id)
        required = REQUIRED[item.kind] + SECTION_FIELDS.get(item.section, ())
        allowed = required + OPTIONAL[item.kind] + DECISION_FIELDS[item.kind]
        for name in required:
            if item.get(name) is None:
                self.error(item, "%s has no %s:" % (item.id, name))
        counted = set()
        for name, value, line in item.fields:
            message = None
            if name not in allowed:
                message = "unknown field %s:" % name
            elif name in counted and name not in REPEATABLE:
                message = "%s: appears twice" % name
            elif name == "Steps":
                if value or not any(STEP.match(step) for step in item.steps):
                    message = "Steps: takes an indented numbered list below it"
            elif not value:
                message = "%s: is empty" % name
            counted.add(name)
            if message:
                self.add(line, message, item.id)

    def _one_of(self, item, name, values):
        value = item.get(name)
        if value and value not in values:
            self.error(item, "%s: must be %s" % (name, " or ".join(values)), name)

    def _values(self, item):
        self._one_of(item, "Status", STATUSES.get(item.kind, ()))
        self._one_of(item, "Kind", KINDS)
        if item.get("Based on") and not item_refs(item, "Based on"):
            self.error(item, "Based on: must be a list of IDs", "Based on")
        related = item.get("Related")
        if related and related != "none" and not item_refs(item, "Related"):
            self.error(item, "Related: must be a list of IDs or none", "Related")
        code = item.get("Current code")
        if code and code not in ("holds", "unknown") and not item_refs(item, "Current code"):
            self.error(item, "Current code: must be holds, unknown, or violated by <IDs>",
                       "Current code")

    def _decision(self, item):
        field, stamp = item.decided_field(), item.get("Stamp")
        if field is None:
            for name in ("Target", "Reason", "By", "On", "Stamp"):
                if item.get(name) is not None:
                    self.error(item, "%s: without a decision" % name, name)
            return
        if stamp == "pending":
            if field == "Status":
                self.error(item, "Status: cannot be pending; set it back to %s until it is "
                                 "confirmed" % STATUSES[item.kind][0], "Stamp")
            return
        self._one_of(item, "Decision", ("keep", "change", "drop"))
        if (item.get("Decision") == "change") != (item.get("Target") is not None):
            self.error(item, "Target: goes with Decision: change, and only with it", "Target")
        on = item.get("On")
        if on and not valid_date(on):
            self.error(item, "On: must be a date like 2026-01-31", "On")
        missing = [name for name in ("By", "On", "Stamp") if item.get(name) is None]
        if missing:
            self.error(item, "%s: %s without %s:" % (field, item.get(field), ":, ".join(missing)),
                       field)
        elif stamp and stamp != item.stamp():
            self.error(item, "the text changed after the decision was stamped", "Stamp")

    def _feature(self, item):
        if not SLUG.fullmatch(item.id) or item.id in RESERVED:
            self.error(item, "%s is not a usable slug" % item.id)
        self._one_of(item, "Status", STATUSES["F"])
        order = item.get("Order")
        if item.get("Status") == "removed":
            for name in ("Entry", "Order"):
                if item.get(name) is not None:
                    self.error(item, "a removed feature has no %s:" % name, name)
            return
        for name in ("Entry", "Order"):
            if item.get(name) is None:
                self.error(item, "%s has no %s:" % (item.id, name))
        if order and not re.fullmatch(r"[1-9]\d*", order):
            self.error(item, "Order: must be a number from 1", "Order")
        elif order and any(other.get("Order") == order for other in self.doc.items
                           if other is not item):
            self.error(item, "Order: %s is used twice" % order, "Order")

    def _citations(self, item):
        available = self.state["commit_available"]
        for name in ("Evidence", "Entry"):
            for value, line in item.all(name):
                problem, target = parse_citation(item, name, value) if value else (None, None)
                unknown = not available
                if not problem and value:
                    problem = citation_problem(self.run, problem, target)
                    saved = item.id in self.before and value in [
                        v for v, _ in self.before[item.id].all(name)]
                    if problem and isinstance(target, str) and saved \
                            and is_shallow(self.run.root):
                        problem, unknown = None, True
                if problem:
                    self.add(line, problem, item.id)
                elif unknown:
                    self.unchecked.append({"line": line, "id": item.id, "citation": value})

    def _references(self):
        known = self.doc.by_id()
        for item in self.doc.items:
            for name in ("Based on", "Related", "Current code"):
                for ref in item_refs(item, name):
                    if ref not in known:
                        self.error(item, "%s: names %s, which does not exist" % (name, ref), name)
            if item.kind == "P" and item.get("Status") == "confirmed" and not item.withdrawn():
                gone = [r for r in item_refs(item, "Based on") if r in known and known[r].withdrawn()]
                if gone:
                    self.error(item, "confirmed, but based on withdrawn %s" % ", ".join(gone),
                               "Based on")

    def _coverage(self, known):
        if self.state["kind"] == "map":
            return
        seen = set()
        for topic, value, line in self.doc.coverage:
            if topic not in TOPICS:
                self.doc_error("unknown coverage topic %s" % topic, line)
            elif topic in seen:
                self.doc_error("coverage topic %s appears twice" % topic, line)
            seen.add(topic)
            if re.fullmatch(r"none \(.+\)", value):
                continue
            refs = ids_in(value)
            items = self.doc.by_id()
            if refs and all(ref in items and items[ref].withdrawn() for ref in refs):
                self.doc_error("coverage of %s names only withdrawn items" % topic, line)
            if refs is None:
                self.doc_error("coverage of %s must be IDs, or none (<where it looked>)" % topic,
                               line)
            for ref in refs or []:
                if ref not in known:
                    self.doc_error("coverage of %s names %s, which does not exist" % (topic, ref),
                                   line)
        for topic in TOPICS:
            if topic not in seen:
                self.doc_error("coverage topic %s is missing" % topic,
                               self.doc.sections.get("coverage", 1))

    def _kept(self, known):
        for where, doc in (("the document", self.run.before),
                           ("the committed document", self.run.committed())):
            for item in doc.items if doc else []:
                if item.id not in known:
                    known.add(item.id)
                    self.doc_error("%s is in %s but not in the draft; %s" % (
                        item.id, where, "set Status: removed instead" if item.kind == "F"
                        else "add Withdrawn: instead of deleting it"))

    def _changed(self):
        changed = [item for item in self.doc.items if item.kind in "BI"
                   and (item.id not in self.before or self.before[item.id].content() != item.content())]
        if not self.state["commit_available"]:
            for item in changed:
                self.error(item, "%s is new or changed, but commit %s is gone, so nothing can be "
                                 "read at it" % (item.id, self.state["commit"][:12]))
        return [item.id for item in changed]

    def _stamped(self):
        return [item.id for item in self.doc.items
                if item.kind != "F" and item.decided() and item.get("Stamp")
                and (item.id not in self.before or self.before[item.id].get("Stamp") != item.get("Stamp"))]

    def _open(self):
        live = [item for item in self.doc.items if item.kind != "F" and not item.withdrawn()]
        undecided = {kind: [i for i in live if i.kind == kind and not i.decided()]
                     for kind in "BIUP"}
        questions = []
        for item in undecided["U"]:
            related = set(item_refs(item, "Related"))
            blocks = related | {p.id for p in live if p.kind == "P" and (
                item.id in item_refs(p, "Based on") or related & set(item_refs(p, "Based on")))}
            questions.append({"id": item.id, "ask": item.get("Ask"), "blocks": sorted(blocks)})
        questions.sort(key=lambda q: (-len(q["blocks"]), q["id"]))
        resting = {p.id: [q["id"] for q in questions if p.id in q["blocks"]] for p in live
                   if p.kind == "P" and p.get("Status") == "confirmed"}
        return {
            "unanswered": questions,
            "pending": [i.id for i in live if i.get("Stamp") == "pending"],
            "undecided_behavior": [i.id for i in undecided["B"]],
            "suspected_bugs": [i.id for i in undecided["B"] if i.get("Suspected bug")],
            "undecided_intent": [i.id for i in undecided["I"]],
            "candidate_properties": [i.id for i in undecided["P"]],
            "confirmed_on_open_unknowns": [{"id": ident, "unknowns": unknowns}
                                           for ident, unknowns in resting.items() if unknowns],
        }


def valid_date(value):
    try:
        return datetime.datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d") == value
    except ValueError:
        return False


def parse_citation(item, name, value):
    if name == "Entry":
        m = ENTRY.fullmatch(value)
        if not m:
            return "Entry: is not `<screen, api, batch or integration> <name> `path:line``", None
        value = m.group(1)
    m = COMMIT_REF.fullmatch(value) if item.kind == "I" else None
    if m:
        return None, m.group(1)
    m = CITATION.fullmatch(value)
    if not m:
        return "%s: is not `path:line` or `path:first-last` in backticks" % name, None
    return None, (m.group(1), int(m.group(2)), int(m.group(3) or m.group(2)))


def citation_problem(run, problem, target):
    if problem or not run.state["commit_available"]:
        return problem
    if isinstance(target, str):
        return commit_problem(run.root, target, run.state["commit"])
    return run.tree.problem(*target)


def is_shallow(root):
    return git_ok(root, "rev-parse", "--is-shallow-repository") == "true"


def commit_problem(root, ref, commit):
    if not has_commit(root, ref):
        return "commit %s does not exist" % ref
    if run_git(root, "merge-base", "--is-ancestor", ref, commit).returncode != 0:
        return "commit %s is not in the history of %s" % (ref, commit[:12])
    return None


def excerpts(run, idents):
    if not run.state["commit_available"]:
        raise SpecError("commit %s is gone, so its code cannot be shown" % run.state["commit"])
    known = run.doc.by_id()
    for ident in idents:
        if ident not in known:
            raise SpecError("%s is not in the draft" % ident)
    out = []
    for item in run.doc.items:
        cited = [(name, value) for name, value, _ in item.fields if name in REPEATABLE]
        if (idents and item.id not in idents) or not cited:
            continue
        out.append("=== %s: %s" % (item.id, item.title))
        for name, value in cited:
            out.append("--- " + value)
            problem, target = parse_citation(item, name, value)
            problem = citation_problem(run, problem, target)
            if problem:
                out.append("(%s)" % problem)
            elif isinstance(target, str):
                out.append(decode(git(run.root, "log", "-1", "--format=%B", target)).strip())
            else:
                path, start, end = target
                lines = run.tree.lines(path)[start - 1:end]
                out += ["%d\t%s" % (n, l.rstrip("\r")) for n, l in enumerate(lines, start)]
        out.append("")
    return "\n".join(out)


def stamp(run, idents):
    lines = run.draft.decode("utf-8").split("\n")
    items = []
    for ident in dict.fromkeys(idents):
        found = [item for item in run.doc.items if item.id == ident]
        if len(found) != 1:
            raise SpecError("%s is in the draft %d times" % (ident, len(found)))
        item = found[0]
        missing = [name for name in ("By", "On") if not item.get(name)]
        if item.kind == "F" or item.decided_field() is None or missing:
            raise SpecError("%s has no decision with By: and On: to stamp" % ident)
        items.append(item)
    for item in sorted(items, key=lambda item: -item.line):
        on = item.line_of("On")
        ending = "\r" if lines[on - 1].endswith("\r") else ""
        new = "- Stamp: " + item.stamp() + ending
        if item.get("Stamp") is None:
            lines.insert(on, new)
        else:
            lines[item.line_of("Stamp") - 1] = new
    replace_file(run.draft_path, "\n".join(lines).encode("utf-8"))
    return {"stamped": {item.id: item.stamp() for item in items}}


def finish(run):
    result = Checker(run).check()
    if result["errors"]:
        return result, 1
    rel = run.state["document"]
    path = os.path.join(run.root, rel)
    directory = os.path.dirname(path)
    if os.path.realpath(directory) != directory:
        raise SpecError("%s is now behind a symlink" % rel)
    current = None
    if os.path.lexists(path):
        if os.path.islink(path) or not os.path.isfile(path):
            raise SpecError("%s is no longer a regular file" % rel)
        current = read_bytes(path)
    if current != run.draft:
        if current != run.original:
            raise SpecError("%s changed after prepare; nothing was written. Run prepare again "
                            "and carry the changes over" % rel)
        os.makedirs(directory, exist_ok=True)
        replace_file(path, run.draft)
    if run.state["source_root"] == run.root:
        documents = own_documents(run.root, markdown_files(run.root)) | {rel}
        changed = work_tree_changes(run.root, run.state["commit"], documents)
        if changed:
            print("warning: these files changed during this run, so what the document says about "
                  "them may not be the code at commit %s: %s"
                  % (run.state["commit"][:12], ", ".join(changed[:LISTED])), file=sys.stderr)
    if result["lost_decisions"]:
        print("warning: these decisions were stamped before this run and are no longer stamped: %s"
              % ", ".join(result["lost_decisions"]), file=sys.stderr)
    ignored = run_git(run.root, "check-ignore", "-q", "--", rel).returncode == 0
    if ignored:
        print("warning: git ignores %s, so it will not be committed or found again" % rel,
              file=sys.stderr)
    return dict(result, document=rel, ignored=ignored), 0


def main(argv):
    parser = argparse.ArgumentParser(prog="spec_doc.py")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("find")
    p = commands.add_parser("prepare")
    p.add_argument("scratchpad")
    p.add_argument("slug")
    p.add_argument("--dir")
    for name in ("check", "excerpts", "stamp", "finish"):
        p = commands.add_parser(name)
        p.add_argument("run")
        if name in ("excerpts", "stamp"):
            p.add_argument("ids", nargs="+" if name == "stamp" else "*")
    args = parser.parse_args(argv)
    code = 0
    if args.command == "find":
        result = find()
    elif args.command == "prepare":
        result = prepare(args.scratchpad, args.slug, args.dir)
    else:
        run = Run(args.run)
        if args.command == "check":
            result = Checker(run).check()
            code = 1 if result["errors"] else 0
        elif args.command == "excerpts":
            text = excerpts(run, args.ids)
            replace_file(os.path.join(run.path, EXCERPTS), (text + "\n").encode("utf-8"))
            print(text)
            return 0
        elif args.command == "stamp":
            result = stamp(run, args.ids)
        else:
            result, code = finish(run)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    # Source lines can hold what the locale's encoding cannot.
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        sys.exit(main(sys.argv[1:]))
    except SpecError as e:
        print(e, file=sys.stderr)
        sys.exit(2)
    except Exception:
        traceback.print_exc()
        sys.exit(2)
