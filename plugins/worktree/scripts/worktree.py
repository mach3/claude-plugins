#!/usr/bin/env python3
"""Set up, launch and remove task worktrees for the worktree plugin.

Layout: <dir>/<name>/worktree.json beside <dir>/<name>/<repo_name>/ (the worktree).
Every subcommand prints one JSON object on stdout. Errors print
``error: <message>`` on stderr and exit 1.

Python 3.9 compatible, standard library only.
"""

import argparse
import datetime
import errno
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

META = "worktree.json"
DEFAULT_DIR = ".worktrees"
DEFAULT_PORT_RANGE = "3001-3999"
FETCH_TIMEOUT = 30
LAUNCH_WAIT_SECONDS = 60
NAME_RE = re.compile(r"[A-Za-z0-9._/-]+\Z")
KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
# Differences in this file are reported but never block removal.
REPORT_ONLY = ".claude/settings.local.json"


class Fail(Exception):
    """An error reported to the user as is."""


class Interrupted(BaseException):
    """SIGINT or SIGTERM arrived while create was running."""


# --- external commands --------------------------------------------------------


def git(args, cwd, check=True, env=None, timeout=None):
    # type: (List[str], str, bool, Optional[Dict[str, str]], Optional[float]) -> subprocess.CompletedProcess
    full_env = None
    if env:
        full_env = dict(os.environ)
        full_env.update(env)
    proc = subprocess.run(["git"] + list(args), cwd=cwd, env=full_env,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, timeout=timeout)
    if check and proc.returncode != 0:
        raise Fail("git {} failed: {}".format(" ".join(args), proc.stderr.strip()))
    return proc


def git_out(args, cwd):
    # type: (List[str], str) -> str
    return git(args, cwd).stdout.strip()


def git_ok(args, cwd):
    # type: (List[str], str) -> bool
    return git(args, cwd, check=False).returncode == 0


def run_external(argv, timeout=None):
    # type: (List[str], Optional[float]) -> subprocess.CompletedProcess
    """Run a non-git command (lsof, herdr). Tests replace this function."""
    return subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, timeout=timeout)


def sleep(seconds):
    # type: (float) -> None
    time.sleep(seconds)


# --- paths ------------------------------------------------------------------


def real(path):
    # type: (str) -> str
    return os.path.realpath(os.path.expanduser(path))


def inside(path, root):
    # type: (str, str) -> bool
    """Whether path is root or below it, compared by path components."""
    p = real(path).split(os.sep)
    r = real(root).split(os.sep)
    return p[:len(r)] == r


def check_relpath(rel):
    # type: (str) -> str
    if not rel or os.path.isabs(rel):
        raise Fail("not a relative path: {}".format(rel))
    parts = rel.replace("\\", "/").split("/")
    if ".." in parts:
        raise Fail("path must not contain '..': {}".format(rel))
    return os.path.normpath(rel)


def write_atomic(path, data, mode=None):
    # type: (str, bytes, Optional[int]) -> None
    directory = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def write_json(path, obj):
    # type: (str, object) -> None
    write_atomic(path, (json.dumps(obj, indent=2) + "\n").encode("utf-8"))


def sha256(path):
    # type: (str) -> str
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def remove_empty_dirs(start, stop):
    # type: (str, str) -> None
    """rmdir start and its parents while empty, never stop itself or above."""
    current = start
    while inside(current, stop) and real(current) != real(stop):
        try:
            os.rmdir(current)
        except OSError:
            return
        current = os.path.dirname(current)


# --- names ------------------------------------------------------------------


def validate_name(name, cwd):
    # type: (str, str) -> str
    if not NAME_RE.match(name) or name.startswith("-"):
        raise Fail("invalid name {!r}: use only letters, digits, '.', '_', '/' and '-', "
                   "and do not start with '-'".format(name))
    parts = name.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise Fail("invalid name {!r}: empty, '.' or '..' path component".format(name))
    proc = git(["check-ref-format", "--branch", name], cwd, check=False)
    if proc.returncode != 0 or proc.stdout.strip() != name:
        raise Fail("invalid name {!r}: not a valid branch name".format(name))
    return name


# --- repository -------------------------------------------------------------


class Repo(NamedTuple):
    main: str        # main worktree, real path
    common_dir: str  # git common dir, real path
    name: str        # directory name of the main worktree


def resolve_repo(path):
    # type: (str) -> Repo
    if not os.path.isdir(path):
        raise Fail("not a directory: {}".format(path))
    proc = git(["rev-parse", "--show-toplevel"], path, check=False)
    if proc.returncode != 0:
        raise Fail("not inside a git worktree: {}".format(path))
    main = None
    for line in git_out(["worktree", "list", "--porcelain"], path).splitlines():
        if line.startswith("worktree "):
            main = real(line[len("worktree "):])
            break
    if main is None:
        raise Fail("cannot find the main worktree of {}".format(path))
    common = git_out(["rev-parse", "--git-common-dir"], path)
    if not os.path.isabs(common):
        common = os.path.join(path, common)
    return Repo(main=main, common_dir=real(common), name=os.path.basename(main))


class Worktree(NamedTuple):
    path: str
    branch: Optional[str]  # None when detached


def list_worktrees(repo):
    # type: (Repo) -> List[Worktree]
    result = []  # type: List[Worktree]
    path = None  # type: Optional[str]
    branch = None  # type: Optional[str]
    for line in git_out(["worktree", "list", "--porcelain"], repo.main).splitlines() + [""]:
        if line.startswith("worktree "):
            path = real(line[len("worktree "):])
            branch = None
        elif line.startswith("branch refs/heads/"):
            branch = line[len("branch refs/heads/"):]
        elif line == "" and path is not None:
            result.append(Worktree(path, branch))
            path = None
    return result


def resolve_dir(repo, opt):
    # type: (Repo, Optional[str]) -> str
    value = opt
    if not value:
        proc = git(["config", "--get", "worktree-plugin.dir"], repo.main, check=False)
        value = proc.stdout.strip() or DEFAULT_DIR
    value = os.path.expanduser(value)
    if not os.path.isabs(value):
        value = os.path.join(repo.main, value)
    return real(value)


# --- worktree.json ------------------------------------------------------------


class Meta(NamedTuple):
    name: str
    branch: str
    port: int
    from_: str
    created_at: str
    copied: List[Dict[str, str]]

    def to_json(self):
        # type: () -> Dict[str, object]
        return {"name": self.name, "branch": self.branch, "port": self.port,
                "from": self.from_, "created_at": self.created_at,
                "copied": self.copied}


def read_meta(path):
    # type: (str) -> Meta
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("not an object")
        copied = data.get("copied", [])
        if not isinstance(copied, list) or not all(
                isinstance(c, dict) and isinstance(c.get("path"), str)
                and isinstance(c.get("sha256"), str) for c in copied):
            raise ValueError("copied")
        port = data["port"]
        if not isinstance(port, int) or isinstance(port, bool):
            raise ValueError("port")
        for key in ("name", "branch", "from", "created_at"):
            if not isinstance(data[key], str):
                raise ValueError(key)
        return Meta(name=data["name"], branch=data["branch"], port=port,
                    from_=data["from"], created_at=data["created_at"],
                    copied=[{"path": c["path"], "sha256": c["sha256"]} for c in copied])
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Fail("cannot read {}: {}".format(path, e))


class Managed(NamedTuple):
    """A worktree this plugin created: <root>/<name>/<repo_name>."""
    root: str
    container: str
    path: str
    meta_path: str
    meta: Meta


def load_managed(path):
    # type: (str) -> Optional[Managed]
    """The managed worktree at path, or None when path is not one."""
    path = real(path)
    container = os.path.dirname(path)
    meta_path = os.path.join(container, META)
    if not os.path.isfile(meta_path):
        return None
    meta = read_meta(meta_path)
    parts = meta.name.split("/")
    container_parts = container.split(os.sep)
    if container_parts[-len(parts):] != parts:
        raise Fail("{} names {!r}, which does not match its location".format(meta_path, meta.name))
    root = os.sep.join(container_parts[:-len(parts)]) or os.sep
    return Managed(root=root, container=container, path=path, meta_path=meta_path, meta=meta)


# --- registry -----------------------------------------------------------------


class Registry:
    """Paths of every <dir>/<name> across repositories. worktree.json stays the source of truth."""

    def __init__(self, path):
        # type: (str) -> None
        self.path = os.path.abspath(os.path.expanduser(path))
        self._lock = None  # type: Optional[int]

    def __enter__(self):
        # type: () -> Registry
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._lock = os.open(self.path + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(self._lock, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        # type: (object) -> None
        assert self._lock is not None
        fcntl.flock(self._lock, fcntl.LOCK_UN)
        os.close(self._lock)
        self._lock = None

    def load(self):
        # type: () -> List[str]
        """Live entries: those whose worktree.json still exists."""
        assert self._lock is not None, "load the registry under its lock"
        if not os.path.exists(self.path):
            return []
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            entries = data["worktrees"]
            if data.get("version") != 1 or not isinstance(entries, list) or \
                    not all(isinstance(e, str) for e in entries):
                raise ValueError("unexpected shape")
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise Fail("the registry {} is malformed ({}); fix or remove it".format(self.path, e))
        return [e for e in entries if os.path.isfile(os.path.join(e, META))]

    def save(self, entries):
        # type: (List[str]) -> None
        assert self._lock is not None, "save the registry under its lock"
        write_json(self.path, {"version": 1, "worktrees": list(dict.fromkeys(entries))})


def drop_from_registry(registry_path, container):
    # type: (Optional[str], str) -> None
    if not registry_path:
        return
    with Registry(registry_path) as reg:
        reg.save([e for e in reg.load() if real(e) != real(container)])


# --- ports ------------------------------------------------------------------


def parse_port_range(text):
    # type: (str) -> Tuple[int, int]
    m = re.match(r"\s*(\d+)\s*-\s*(\d+)\s*\Z", text)
    if not m:
        raise Fail("invalid port range {!r}: use <low>-<high>".format(text))
    low, high = int(m.group(1)), int(m.group(2))
    if not 1 <= low <= high <= 65535:
        raise Fail("invalid port range {!r}".format(text))
    return low, high


def port_free(port):
    # type: (int) -> bool
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            s = socket.socket(family, socket.SOCK_STREAM)
        except OSError:
            continue  # no IPv6
        try:
            s.bind((host, port))
        except OSError as e:
            if family == socket.AF_INET6 and e.errno in (errno.EADDRNOTAVAIL, errno.EAFNOSUPPORT):
                continue
            return False
        finally:
            s.close()
    return True


def allocate_port(used, port_range):
    # type: (set, Tuple[int, int]) -> int
    for port in range(port_range[0], port_range[1] + 1):
        if port not in used and port_free(port):
            return port
    raise Fail("no free port in {}-{}".format(*port_range))


def ports_in_use(repo, entries):
    # type: (Repo, List[str]) -> set
    used = set()
    containers = set(real(e) for e in entries)
    for wt in list_worktrees(repo):
        containers.add(os.path.dirname(wt.path))
    for c in containers:
        meta_path = os.path.join(c, META)
        if os.path.isfile(meta_path):
            used.add(read_meta(meta_path).port)
    return used


# --- create -------------------------------------------------------------------


def ref_sha(repo, ref):
    # type: (Repo, str) -> Optional[str]
    proc = git(["rev-parse", "--verify", "--quiet", ref + "^{commit}"], repo.main, check=False)
    return proc.stdout.strip() if proc.returncode == 0 else None


def default_branch_name(repo):
    # type: (Repo) -> Optional[str]
    proc = git(["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], repo.main, check=False)
    if proc.returncode == 0 and proc.stdout.strip().startswith("origin/"):
        return proc.stdout.strip()[len("origin/"):]
    for b in ("main", "master"):
        if ref_sha(repo, "refs/remotes/origin/" + b):
            return b
    return None


def local_default(repo):
    # type: (Repo) -> str
    for b in ("main", "master"):
        if ref_sha(repo, "refs/heads/" + b):
            return b
    raise Fail("cannot find a default branch (main or master)")


def default_start(repo, fetch):
    # type: (Repo, bool) -> Tuple[str, List[str]]
    """The default branch's ref to branch from, and warnings."""
    has_origin = "origin" in git_out(["remote"], repo.main).split()
    if not has_origin:
        return local_default(repo), []
    branch = default_branch_name(repo)
    warnings = []  # type: List[str]
    if branch:
        if fetch:
            try:
                proc = git(["fetch", "--quiet", "origin", branch], repo.main, check=False,
                           env={"GIT_TERMINAL_PROMPT": "0"}, timeout=FETCH_TIMEOUT)
                fetched = proc.returncode == 0
                reason = proc.stderr.strip()
            except subprocess.TimeoutExpired:
                fetched, reason = False, "timed out"
            if fetched:
                return "origin/" + branch, []
            warnings.append("fetch of origin/{} failed ({})".format(branch, reason))
        if ref_sha(repo, "refs/remotes/origin/" + branch):
            if fetch:
                warnings.append("using the cached origin/{}".format(branch))
            return "origin/" + branch, warnings
    local = local_default(repo)
    warnings.append("using the local branch {}".format(local))
    return local, warnings


class Undo:
    def __init__(self):
        # type: () -> None
        self.steps = []  # type: List[Tuple[str, Callable[[], None]]]

    def push(self, label, fn):
        # type: (str, Callable[[], None]) -> None
        self.steps.append((label, fn))

    def run(self):
        # type: () -> List[str]
        warnings = []
        for label, fn in reversed(self.steps):
            try:
                fn()
            except Exception as e:  # keep undoing the rest
                warnings.append("rollback: {}: {}".format(label, e))
        self.steps = []
        return warnings


def delete_branch_if_unmoved(repo, branch, sha):
    # type: (Repo, str, str) -> None
    proc = git(["update-ref", "-d", "refs/heads/" + branch, sha], repo.main, check=False)
    if proc.returncode != 0:
        raise Fail("branch {} moved since creation; left as is".format(branch))
    git(["config", "--remove-section", "branch." + branch], repo.main, check=False)


def branch_checked_out(repo, branch):
    # type: (Repo, str) -> bool
    return any(wt.branch == branch for wt in list_worktrees(repo))


def prepare_branch(repo, name, start, start_sha, default_sha, explicit_from, undo, warnings):
    # type: (Repo, str, str, str, str, bool, Undo, List[str]) -> str
    """Create, fast-forward or reuse the branch; returns where it now starts from."""
    ref = "refs/heads/" + name
    old = ref_sha(repo, ref)
    if old:
        if branch_checked_out(repo, name):
            raise Fail("branch {} is checked out in another worktree".format(name))
        has_upstream = git_ok(["rev-parse", "--abbrev-ref", name + "@{upstream}"], repo.main)
        own = not git_ok(["merge-base", "--is-ancestor", old, start_sha], repo.main)
        outside = not git_ok(["merge-base", "--is-ancestor", old, default_sha], repo.main)
        if has_upstream or own or outside:
            warnings.append("branch {} already exists with its own history; used as is".format(name))
            return name
        if old != start_sha:
            git(["update-ref", ref, start_sha, old], repo.main)

            def restore():
                # type: () -> None
                proc = git(["update-ref", ref, old, start_sha], repo.main, check=False)
                if proc.returncode != 0:
                    raise Fail("branch {} moved since the fast-forward; left as is".format(name))
            undo.push("fast-forward of " + name, restore)
        return start
    if not explicit_from and ref_sha(repo, "refs/remotes/origin/" + name):
        git(["branch", "--track", name, "origin/" + name], repo.main)
        start = "origin/" + name
    else:
        git(["branch", "--no-track", name, start_sha], repo.main)
    created = ref_sha(repo, ref)
    assert created
    undo.push("branch " + name, lambda: delete_branch_if_unmoved(repo, name, created))
    return start


def add_exclude(repo, root):
    # type: (Repo, str) -> None
    if not inside(root, repo.main) or real(root) == repo.main:
        return
    line = "/" + os.path.relpath(root, repo.main).replace(os.sep, "/") + "/"
    path = os.path.join(repo.common_dir, "info", "exclude")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            text = f.read()
    if line in (l.strip() for l in text.splitlines()):
        return
    if text and not text.endswith("\n"):
        text += "\n"
    write_atomic(path, (text + line + "\n").encode("utf-8"))


def check_nesting(root, container):
    # type: (str, str) -> None
    if os.path.lexists(container):
        raise Fail("{} already exists".format(container))
    current = os.path.dirname(container)
    while inside(current, root):
        if os.path.exists(os.path.join(current, META)):
            raise Fail("{} would nest inside the worktree directory {}".format(container, current))
        if real(current) == real(root):
            break
        current = os.path.dirname(current)


def missing_dirs(path):
    # type: (str) -> List[str]
    """path and its ancestors that do not exist yet, outermost first."""
    result = []
    current = path
    while not os.path.exists(current):
        result.append(current)
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return list(reversed(result))


def is_ignored(worktree, rel):
    # type: (str, str) -> bool
    return git(["check-ignore", "-q", "--", rel], worktree, check=False).returncode == 0


def copy_files(repo, worktree, rels):
    # type: (Repo, str, List[str]) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]
    copied = []  # type: List[Dict[str, str]]
    skipped = []  # type: List[Dict[str, str]]

    def copy_one(rel):
        # type: (str) -> None
        src = os.path.join(repo.main, rel)
        dest = os.path.join(worktree, rel)
        if os.path.lexists(dest):
            skipped.append({"path": rel, "reason": "exists in the worktree"})
            return
        if not inside(os.path.dirname(dest), worktree):
            raise Fail("{} leaves the worktree".format(rel))
        if not is_ignored(worktree, rel):
            raise Fail("{} would not be ignored by git in the worktree".format(rel))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copy2(src, dest)
        copied.append({"path": rel, "sha256": sha256(dest)})

    for raw in rels:
        rel = check_relpath(raw)
        src = os.path.join(repo.main, rel)
        if not os.path.lexists(src):
            raise Fail("{} does not exist in {}".format(rel, repo.main))
        if not inside(os.path.dirname(src), repo.main):
            raise Fail("{} leaves {}".format(rel, repo.main))
        if os.path.islink(src):
            skipped.append({"path": rel, "reason": "symlink"})
        elif os.path.isdir(src):
            for dirpath, dirnames, filenames in os.walk(src):
                for d in list(dirnames):
                    if os.path.islink(os.path.join(dirpath, d)):
                        skipped.append({"path": os.path.relpath(os.path.join(dirpath, d), repo.main),
                                        "reason": "symlink"})
                        dirnames.remove(d)
                for fn in sorted(filenames):
                    full = os.path.join(dirpath, fn)
                    sub = os.path.relpath(full, repo.main)
                    if os.path.islink(full) or not os.path.isfile(full):
                        skipped.append({"path": sub, "reason": "not a regular file"})
                    else:
                        copy_one(sub)
        elif os.path.isfile(src):
            copy_one(rel)
        else:
            skipped.append({"path": rel, "reason": "not a regular file"})
    return copied, skipped


def remove_created_worktree(repo, path):
    # type: (Repo, str) -> None
    """Undo `git worktree add` of this run, finished or not (a locked, half checkout too)."""
    if any(wt.path == real(path) for wt in list_worktrees(repo)):
        git(["worktree", "remove", "--force", "--force", path], repo.main)
    git(["worktree", "prune"], repo.main)


def _raise_interrupted(signum, frame):
    raise Interrupted()


def cmd_create(args):
    # type: (argparse.Namespace) -> Dict[str, object]
    repo = resolve_repo(real(args.repo or os.getcwd()))
    name = validate_name(args.name, repo.main)
    root = resolve_dir(repo, args.dir)
    container = os.path.join(root, *name.split("/"))
    path = os.path.join(container, repo.name)
    port_range = parse_port_range(
        git(["config", "--get", "worktree-plugin.portRange"], repo.main, check=False).stdout.strip()
        or DEFAULT_PORT_RANGE)
    check_nesting(root, container)

    warnings = []  # type: List[str]
    if args.from_:
        if args.from_.startswith("-"):
            raise Fail("invalid start point {!r}".format(args.from_))
        start = args.from_
        try:
            default_ref, w = default_start(repo, fetch=False)  # type: Tuple[Optional[str], List[str]]
        except Fail:  # no default branch to compare with; the start point stands in
            default_ref, w = None, []
        warnings.extend(w)
    else:
        start, w = default_start(repo, fetch=True)
        default_ref = start
        warnings.extend(w)
    start_sha = ref_sha(repo, start)
    if not start_sha:
        raise Fail("unknown start point {}".format(start))
    default_sha = ref_sha(repo, default_ref) if default_ref and default_ref != start else start_sha
    assert default_sha

    undo = Undo()
    old_handlers = {s: signal.signal(s, _raise_interrupted) for s in (signal.SIGINT, signal.SIGTERM)}
    try:  # rolls back on any failure, including SIGINT and SIGTERM
        add_exclude(repo, root)
        start = prepare_branch(repo, name, start, start_sha, default_sha, bool(args.from_),
                               undo, warnings)

        created_dirs = missing_dirs(container)
        undo.push("directories", lambda: [os.rmdir(d) for d in reversed(created_dirs)
                                          if os.path.isdir(d) and not os.listdir(d)])
        # Registered before the add, so an interrupted checkout is removed too.
        undo.push("worktree", lambda: remove_created_worktree(repo, path))
        git(["worktree", "add", "--quiet", path, name], repo.main)

        copied, skipped = copy_files(repo, path, args.copy or [])

        meta_path = os.path.join(container, META)
        with Registry(args.registry) as reg:
            entries = reg.load()
            port = allocate_port(ports_in_use(repo, entries), port_range)
            meta = Meta(name=name, branch=name, port=port, from_=start,
                        created_at=datetime.datetime.now(datetime.timezone.utc)
                        .isoformat(timespec="seconds"),
                        copied=copied)
            write_json(meta_path, meta.to_json())
            undo.push("worktree.json", lambda: os.unlink(meta_path))
            reg.save(entries + [container])
            undo.push("registry", lambda: drop_from_registry(args.registry, container))
    except BaseException as e:
        for s in old_handlers:
            signal.signal(s, signal.SIG_IGN)
        rollback = "".join("\n" + r for r in undo.run())
        if isinstance(e, Interrupted):
            raise Fail("interrupted; rolled back" + rollback)
        if isinstance(e, (Fail, OSError)):
            raise Fail(str(e) + "; rolled back" + rollback)
        raise
    finally:
        for s, h in old_handlers.items():
            signal.signal(s, h)
    return {"path": path, "branch": name, "port": port, "from": start,
            "copied": [c["path"] for c in copied], "skipped": skipped, "warnings": warnings}


# --- set-env ----------------------------------------------------------------


def find_managed_from(path):
    # type: (str) -> Managed
    proc = git(["rev-parse", "--show-toplevel"], path, check=False)
    if proc.returncode != 0:
        raise Fail("not inside a git worktree: {}".format(path))
    m = load_managed(proc.stdout.strip())
    if m is None:
        raise Fail("{} is not a worktree created by this plugin".format(proc.stdout.strip()))
    return m


def cmd_set_env(args):
    # type: (argparse.Namespace) -> Dict[str, object]
    m = find_managed_from(real(args.worktree or os.getcwd()))
    if not KEY_RE.match(args.key):
        raise Fail("invalid key {!r}".format(args.key))
    rel = check_relpath(args.file)
    target = os.path.join(m.path, rel)
    if not inside(os.path.dirname(target), m.path):
        raise Fail("{} leaves the worktree".format(rel))
    if os.path.islink(target):
        raise Fail("{} is a symlink".format(rel))
    if not is_ignored(m.path, rel):
        raise Fail("{} is not ignored by git; refusing to write the port into it".format(rel))

    line = "{}={}".format(args.key, m.meta.port)
    pattern = re.compile(r"^(\s*(?:export\s+)?)" + re.escape(args.key) + r"\s*=")
    if os.path.exists(target):
        if not os.path.isfile(target):
            raise Fail("{} is not a regular file".format(rel))
        with open(target, "rb") as f:
            text = f.read().decode("utf-8", "surrogateescape")
        mode = os.stat(target).st_mode & 0o7777  # type: Optional[int]
        lines = text.splitlines(True)
        status = ""
        for i, l in enumerate(lines):  # every match: some loaders let the last one win
            mt = pattern.match(l)
            if mt:
                ending = l[len(l.rstrip("\r\n")):]
                lines[i] = mt.group(1) + line + ending
                status = "updated"
        if not status:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
            lines.append(line + "\n")
            status = "appended"
        new = "".join(lines)
    else:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        new, status, mode = line + "\n", "created", None
    data = new.encode("utf-8", "surrogateescape")
    write_atomic(target, data, mode)

    digest = hashlib.sha256(data).hexdigest()
    copied = [c for c in m.meta.copied if c["path"] != rel] + [{"path": rel, "sha256": digest}]
    write_json(m.meta_path, m.meta._replace(copied=copied).to_json())
    return {"status": status}


# --- launch -------------------------------------------------------------------


def _herdr(argv, timeout=30):
    # type: (List[str], float) -> Optional[subprocess.CompletedProcess]
    """Run herdr; None when it cannot run or exits non-zero."""
    try:
        proc = run_external(["herdr"] + argv, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc if proc.returncode == 0 else None


def _herdr_json(argv, timeout=30):
    # type: (List[str], float) -> Optional[dict]
    proc = _herdr(argv, timeout)
    if proc is None:
        return None
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _id(value, key):
    # type: (object, str) -> Optional[str]
    if isinstance(value, str) and value:
        return value
    if isinstance(value, dict) and isinstance(value.get(key), str):
        return value[key]
    return None


def _is_claude(pane):
    # type: (str) -> bool
    data = _herdr_json(["agent", "get", pane], timeout=2)  # keeps the 60-second wait near 60 s
    agent = ((data or {}).get("result") or {}).get("agent")
    return isinstance(agent, dict) and agent.get("agent") == "claude"


def cmd_launch(args):
    # type: (argparse.Namespace) -> Dict[str, object]
    m = find_managed_from(real(args.worktree))
    command = "cd {} && WORKTREE_PORT={} claude".format(shlex.quote(m.path), m.meta.port)
    manual = {"status": "manual", "command": command, "prompt": args.prompt}  # type: Dict[str, object]
    workspace = os.environ.get("HERDR_WORKSPACE_ID")
    if os.environ.get("HERDR_ENV") != "1" or not workspace:
        return manual

    created = _herdr_json(["tab", "create", "--workspace", workspace, "--cwd", m.path,
                           "--label", m.meta.name, "--env", "WORKTREE_PORT={}".format(m.meta.port),
                           "--focus"])
    if created is None:
        manual["error"] = "herdr tab create failed"
        return manual
    result = created.get("result") or {}
    tab = _id(result.get("tab"), "tab_id")
    pane = _id(result.get("root_pane"), "pane_id")
    report = {"status": "failed", "tab": tab, "pane": pane, "command": command,
              "prompt": args.prompt}  # type: Dict[str, object]
    if not pane:
        report["stage"] = "tab create returned no root pane"
        return report
    if _herdr(["pane", "run", pane, "claude"]) is None:
        report["stage"] = "pane run claude"
        return report
    if args.prompt:
        for _ in range(LAUNCH_WAIT_SECONDS):
            if _is_claude(pane):
                break
            sleep(1)
        else:
            report["stage"] = "claude did not start within {} seconds; prompt not sent".format(
                LAUNCH_WAIT_SECONDS)
            return report
        if _herdr_json(["agent", "wait", pane, "--until", "idle",
                        "--timeout", str(LAUNCH_WAIT_SECONDS * 1000)]) is None:
            report["stage"] = "agent wait; prompt not sent"
            return report
        if _herdr_json(["agent", "prompt", pane, "--", args.prompt]) is None:
            report["stage"] = "agent prompt"
            return report
    return {"status": "launched", "tab": tab, "pane": pane,
            "prompt_sent": bool(args.prompt)}


# --- release / list / remove --------------------------------------------------


class Blocker(NamedTuple):
    reason: str
    forceable: bool


def changed_files(m):
    # type: (Managed) -> Tuple[List[str], List[str]]
    """(blocking, report_only) paths placed at creation that changed or vanished."""
    blocking, report = [], []
    for c in m.meta.copied:
        full = os.path.join(m.path, c["path"])
        if os.path.isfile(full) and sha256(full) == c["sha256"]:
            continue
        (report if c["path"] == REPORT_ONLY else blocking).append(c["path"])
    return blocking, report


def blockers(m, repo):
    # type: (Managed, Repo) -> Tuple[List[Blocker], List[str]]
    """What stops removing m, and notes that do not."""
    result = []  # type: List[Blocker]
    notes = []  # type: List[str]
    if m.path == repo.main:
        result.append(Blocker("this is the main worktree", False))
        return result, notes
    if not git_ok(["symbolic-ref", "--quiet", "HEAD"], m.path):
        head = git_out(["rev-parse", "HEAD"], m.path)
        refs = git_out(["for-each-ref", "--count=1", "--contains", head,
                        "refs/heads", "refs/remotes", "refs/tags"], m.path)
        if not refs:
            result.append(Blocker("detached HEAD {} is not reachable from any ref".format(head[:12]),
                                  False))
    if git_out(["status", "--porcelain"], m.path):
        result.append(Blocker("uncommitted changes", True))
    blocking, report = changed_files(m)
    if blocking:
        result.append(Blocker("files placed at creation changed or are missing: " +
                              ", ".join(blocking), True))
    if report:
        notes.append("changed since creation: " + ", ".join(report))
    if os.path.exists(os.path.join(m.path, ".gitmodules")):
        result.append(Blocker("the worktree has submodules", True))
    upstream = git(["rev-parse", "--abbrev-ref", "HEAD@{upstream}"], m.path, check=False)
    if upstream.returncode != 0:
        notes.append("the branch has no upstream")
    else:
        ahead = git_out(["rev-list", "--count", "HEAD@{upstream}..HEAD"], m.path)
        if ahead != "0":
            notes.append("{} commit(s) not pushed to {}".format(ahead, upstream.stdout.strip()))
    return result, notes


def forget_managed(m, registry):
    # type: (Managed, Optional[str]) -> None
    """Remove worktree.json, the directories left empty, and the registry entry."""
    os.unlink(m.meta_path)
    remove_empty_dirs(m.container, m.root)
    drop_from_registry(registry, m.container)


def remove_managed(m, repo, force, registry):
    # type: (Managed, Repo, bool, Optional[str]) -> None
    git(["worktree", "remove"] + (["--force"] if force else []) + [m.path], repo.main)
    forget_managed(m, registry)


def force_command(sub, path, repo, registry):
    # type: (str, str, Repo, Optional[str]) -> str
    """A command a human can paste into any terminal."""
    argv = ["python3", os.path.abspath(__file__), sub] + \
        (["--worktree", path] if sub == "release" else [path, "--repo", repo.main])
    if registry:
        argv += ["--registry", registry]
    return shlex.join(argv + ["--force"])


def decide(m, repo, force, registry, sub, running=None):
    # type: (Managed, Repo, bool, Optional[str], str, Optional[List[str]]) -> Dict[str, object]
    found, notes = blockers(m, repo)
    if running:
        found.append(Blocker("processes have their working directory inside: " +
                             ", ".join(running), False))
    hard = [b.reason for b in found if not b.forceable]
    soft = [b.reason for b in found if b.forceable]
    out = {"path": m.path, "branch": current_branch(m.path), "notes": notes}  # type: Dict[str, object]
    if hard or (soft and not force):
        out.update(status="refused", blockers=hard + soft)
        if not hard:
            out["force_command"] = force_command(sub, m.path, repo, registry)
        return out
    remove_managed(m, repo, force, registry)
    out["status"] = "removed"
    return out


def current_branch(path):
    # type: (str) -> Optional[str]
    proc = git(["symbolic-ref", "--quiet", "--short", "HEAD"], path, check=False)
    return proc.stdout.strip() if proc.returncode == 0 else None


def cmd_release(args):
    # type: (argparse.Namespace) -> Dict[str, object]
    m = find_managed_from(real(args.worktree or os.getcwd()))
    repo = resolve_repo(m.path)
    return decide(m, repo, args.force, args.registry, "release")


def processes_by_cwd():
    # type: () -> List[Tuple[str, str, str]]
    """(pid, command, cwd) of every process lsof can see. Raises Fail when lsof fails."""
    try:
        proc = run_external(["lsof", "-n", "-d", "cwd", "-Fpcn"], timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Fail("cannot list processes with lsof: {}".format(e))
    if proc.returncode != 0:
        raise Fail("lsof failed: {}".format(proc.stderr.strip()))
    result = []
    pid = cmd = ""
    for line in proc.stdout.splitlines():
        if line.startswith("p"):
            pid, cmd = line[1:], ""
        elif line.startswith("c"):
            cmd = line[1:]
        elif line.startswith("n") and pid:
            result.append((pid, cmd, line[1:]))
    return result


def running_in(path, procs):
    # type: (str, List[Tuple[str, str, str]]) -> List[str]
    return ["{} ({})".format(cmd, pid) for pid, cmd, cwd in procs if inside(cwd, path)]


def herdr_agents():
    # type: () -> List[dict]
    if os.environ.get("HERDR_ENV") != "1":
        return []
    data = _herdr_json(["agent", "list"])
    agents = ((data or {}).get("result") or {}).get("agents")
    return [a for a in agents if isinstance(a, dict)] if isinstance(agents, list) else []


def find_orphans(repo, root, registered):
    # type: (Repo, str, set) -> List[str]
    orphans = []  # type: List[str]
    # worktree.json does not name its repository, so a directory shared by several
    # repositories cannot tell whose orphan it is: look only inside this repository.
    if not os.path.isdir(root) or not inside(root, repo.main):
        return orphans
    for dirpath, dirnames, filenames in os.walk(root):
        if META in filenames:
            dirnames[:] = []
            children = set(d for d in os.listdir(dirpath) if os.path.isdir(os.path.join(dirpath, d)))
            path = real(os.path.join(dirpath, repo.name))
            if not children and path not in registered:
                orphans.append(path)
    return sorted(orphans)


def cmd_list(args):
    # type: (argparse.Namespace) -> Dict[str, object]
    repo = resolve_repo(real(args.repo or os.getcwd()))
    try:
        procs = processes_by_cwd()  # type: Optional[List[Tuple[str, str, str]]]
        lsof_error = None
    except Fail as e:
        procs, lsof_error = None, str(e)
    agents = herdr_agents()
    items = []
    registered = set()
    for wt in list_worktrees(repo):
        registered.add(wt.path)
        if wt.path == repo.main:
            continue
        try:
            m = load_managed(wt.path)
        except Fail as e:
            items.append({"path": wt.path, "error": str(e)})
            continue
        if m is None:
            continue
        exists = os.path.isdir(m.path)
        item = {
            "path": m.path, "name": m.meta.name, "branch": wt.branch, "port": m.meta.port,
            "dirty": bool(git_out(["status", "--porcelain"], m.path)) if exists else None,
            "last_commit": git_out(["log", "-1", "--format=%cI"], m.path) if exists else None,
            "processes": running_in(m.path, procs) if procs is not None else None,
            "agents": [{"pane": a.get("pane_id"), "status": a.get("agent_status")}
                       for a in agents
                       if any(isinstance(a.get(k), str) and inside(a[k], m.path)
                              for k in ("cwd", "foreground_cwd"))],
        }  # type: Dict[str, object]
        items.append(item)
    root = resolve_dir(repo, args.dir)
    return {"worktrees": items, "orphans": find_orphans(repo, root, registered),
            "lsof_error": lsof_error}


def cmd_remove(args):
    # type: (argparse.Namespace) -> Dict[str, object]
    repo = resolve_repo(real(args.repo or os.getcwd()))
    target = real(args.path)
    if target in (wt.path for wt in list_worktrees(repo)):
        m = load_managed(target)
        if m is None:
            raise Fail("{} is not a worktree created by this plugin".format(target))
        if not os.path.isdir(m.path):  # moved or deleted outside git
            git(["worktree", "prune"], repo.main)
            forget_managed(m, args.registry)
            return {"path": target, "status": "cleaned"}
        running = running_in(m.path, processes_by_cwd())
        return decide(m, repo, args.force, args.registry, "remove", running)
    # An orphan: worktree.json left without its git worktree.
    container = os.path.dirname(target)
    if os.path.basename(target) != repo.name or not os.path.isfile(os.path.join(container, META)) \
            or not inside(container, repo.main):
        raise Fail("{} is not a worktree of this repository".format(target))
    if os.path.lexists(target):
        raise Fail("{} exists but is not a registered worktree; inspect it yourself".format(target))
    m = load_managed(target)
    assert m is not None  # its worktree.json exists
    forget_managed(m, args.registry)
    return {"path": target, "status": "cleaned"}


# --- CLI ----------------------------------------------------------------------


def build_parser():
    # type: () -> argparse.ArgumentParser
    parser = argparse.ArgumentParser(prog="worktree.py", allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name):
        # type: (str) -> argparse.ArgumentParser
        return sub.add_parser(name, allow_abbrev=False)

    p = add("create")
    p.add_argument("name")
    p.add_argument("--from", dest="from_")
    p.add_argument("--dir")
    p.add_argument("--repo")
    p.add_argument("--copy", action="append")
    p.add_argument("--registry", required=True)
    p.set_defaults(func=cmd_create)

    p = add("set-env")
    p.add_argument("file")
    p.add_argument("key")
    p.add_argument("--worktree")
    p.set_defaults(func=cmd_set_env)

    p = add("launch")
    p.add_argument("worktree")
    p.add_argument("--prompt")
    p.set_defaults(func=cmd_launch)

    p = add("release")
    p.add_argument("--worktree")
    p.add_argument("--registry")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_release)

    p = add("list")
    p.add_argument("--repo")
    p.add_argument("--dir")
    p.set_defaults(func=cmd_list)

    p = add("remove")
    p.add_argument("path")
    p.add_argument("--repo")
    p.add_argument("--registry")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_remove)
    return parser


def main(argv=None):
    # type: (Optional[List[str]]) -> int
    args = build_parser().parse_args(argv)
    try:
        # Before any other check, for every subcommand that takes --force.
        if getattr(args, "force", False) and "CLAUDECODE" in os.environ:
            raise Fail("--force is for humans only; run the command yourself outside Claude")
        out = args.func(args)
    except (Fail, OSError, subprocess.TimeoutExpired) as e:
        print("error: {}".format(e), file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 1 if out.get("status") == "refused" else 0


if __name__ == "__main__":
    sys.exit(main())
