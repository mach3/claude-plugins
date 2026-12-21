#!/usr/bin/env python3
"""Report where the session started, which is where ExitWorktree returns, and where it is now.

Read-only. Git runs only in the current directory; the start directory's repository is read
as files, its config through `git config --file`.

usage:
  session_dirs.py
      Print one JSON object:
        start_dir  the directory the session was started in, or null when it cannot be
                   determined; read from the session's transcript, an internal Claude Code
                   format: originalCwd of the last worktree-state record that holds a
                   worktree session, else cwd of the first record that has one
        status     ok       start_dir is in no linked worktree (or in no repository)
                   linked   start_dir is in a linked worktree
                   bare     start_dir is in a linked worktree of a repository whose main
                            worktree is bare
                   missing  start_dir no longer exists
                   unknown  start_dir could not be determined; `reason` says why
        reason     why status is unknown, otherwise null
        worktree   for linked and bare, the linked worktree start_dir is in, otherwise null
        current    the current directory's worktree, or null outside one
        lock       {reason, holder} when current is a locked linked worktree, otherwise null;
                   holder is self when the reason names the pid in CLAUDE_PID or, without
                   CLAUDE_PID, an ancestor of this process; other when it names another
                   running process, unless the lock's start time shows the pid was reused;
                   stale when it names no pid or a process that has ended or been replaced
"""
import calendar
import glob
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import worktree_list  # noqa: E402

LOCK_PID = re.compile(r"\bpid (\d+)\b")
LOCK_START = re.compile(r"\bstart (\w{3} \w{3} +\d+ \d\d:\d\d:\d\d \d{4})")
CTIME = "%a %b %d %H:%M:%S %Y"


def transcript_path(env):
    session = env.get("CLAUDE_CODE_SESSION_ID")
    if not session:
        return None, "CLAUDE_CODE_SESSION_ID is not set"
    config = env.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    # The transcript moves to the project directory of the worktree the session enters.
    found = glob.glob(os.path.join(glob.escape(config), "projects", "*",
                                   glob.escape(session) + ".jsonl"))
    if len(found) != 1:
        return None, "%d transcripts match session %s under %s" % (len(found), session, config)
    return found[0], None


def parse(line):
    try:
        record = json.loads(line)
    except ValueError:
        return {}
    return record if isinstance(record, dict) else {}


def start_dir_from(path):
    """A stranded ExitWorktree rewrites the record to null first, so a null record never
    replaces the start directory an earlier one named."""
    original = first_cwd = None
    with open(path, "rb") as f:
        # A transcript can run to tens of megabytes; parse only the lines that can matter.
        for line in f:
            if first_cwd is None and b'"cwd"' in line:
                cwd = parse(line).get("cwd")
                if isinstance(cwd, str):
                    first_cwd = cwd
            if b'"worktree-state"' in line:
                record = parse(line)
                session = record.get("worktreeSession") if record.get("type") == "worktree-state" else None
                if isinstance(session, dict) and isinstance(session.get("originalCwd"), str):
                    original = session["originalCwd"]
    return original or first_cwd


def read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def is_bare(cwd, common_dir):
    out = git(cwd, "config", "--file", os.path.join(common_dir, "config"), "--bool", "core.bare")
    return (out or "").strip() == "true"


def linked_worktree(path):
    """Skips .git directories and submodules' .git files, whose git directory has no commondir."""
    directory = path
    while True:
        text = read_text(os.path.join(directory, ".git"))
        if text and text.startswith("gitdir:"):
            gitdir = os.path.join(directory, text[len("gitdir:"):].strip())
            common = read_text(os.path.join(gitdir, "commondir"))
            if common is not None:
                return directory, os.path.normpath(os.path.join(gitdir, common.strip()))
        parent = os.path.dirname(directory)
        if parent == directory:
            return None
        directory = parent


def classify(cwd, start_dir):
    if not os.path.isdir(start_dir):
        return "missing", None
    found = linked_worktree(os.path.realpath(start_dir))
    if found is None:
        return "ok", None
    worktree, common = found
    return ("bare" if is_bare(cwd, common) else "linked"), worktree


def git(cwd, *args):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=False)
    return r.stdout.decode("utf-8", "surrogateescape") if r.returncode == 0 else None


def current_worktree(cwd):
    out = git(cwd, "rev-parse", "--show-toplevel")
    return os.path.realpath(out.strip()) if out and out.strip() else None


def ps(pid, field):
    try:
        r = subprocess.run(["ps", "-o", field + "=", "-p", str(pid)], capture_output=True, check=False)
    except OSError:
        return None
    return r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else None


def ancestors(pid):
    seen = set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        parent = ps(pid, "ppid")
        if not parent or not parent.isdigit():
            break
        pid = int(parent)
    return seen


def same_start(pid, reason):
    """Whether pid still runs the process the lock names, judged by the lock's start time.

    Claude Code writes that time in UTC, and ps prints local time; a time that cannot be
    compared counts as the same process, so a live session's lock is never called stale."""
    match = LOCK_START.search(reason)
    started = ps(pid, "lstart")
    if match is None or not started:
        return True
    try:
        locked = time.strptime(" ".join(match.group(1).split()), CTIME)
        actual = time.mktime(time.strptime(" ".join(started.split()), CTIME))
    except ValueError:
        return True
    return any(abs(actual - t) <= 2 for t in (calendar.timegm(locked), time.mktime(locked)))


def running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def holder(reason, own_pid):
    match = LOCK_PID.search(reason)
    if match is None:
        return "stale"
    pid = int(match.group(1))
    # CLAUDE_PID is undocumented; without it, the session's claude process is an ancestor of
    # this one. With it, an ancestor can be another session that started this one with claude -p.
    if own_pid:
        is_self = str(pid) == own_pid
    else:
        is_self = pid in ancestors(os.getppid())
    if is_self:
        return "self"
    return "other" if running(pid) and same_start(pid, reason) else "stale"


def lock_of(cwd, current, own_pid):
    out = git(cwd, "worktree", "list", "--porcelain", "-z")
    for entry in worktree_list.parse(out or "")[1:]:
        if os.path.realpath(entry["worktree"]) == current and "locked" in entry:
            return {"reason": entry["locked"], "holder": holder(entry["locked"], own_pid)}
    return None


def report(cwd, env):
    path, reason = transcript_path(env)
    start_dir = None
    if path:
        try:
            start_dir = start_dir_from(path)
        except OSError as e:
            reason = "cannot read %s: %s" % (path, e.strerror)
        else:
            if start_dir is None:
                reason = "%s has no record with a working directory" % path
    if start_dir is None:
        status, worktree = "unknown", None
    else:
        status, worktree = classify(cwd, start_dir)
    current = current_worktree(cwd)
    return {
        "start_dir": start_dir,
        "status": status,
        "reason": reason,
        "worktree": worktree,
        "current": current,
        "lock": lock_of(cwd, current, env.get("CLAUDE_PID")) if current else None,
    }


def main(argv):
    if argv:
        sys.stderr.write("usage: session_dirs.py\n")
        return 2
    print(json.dumps(report(os.getcwd(), os.environ), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
