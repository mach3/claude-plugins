"""Judge whether the target of rm -r / find -delete is a dangerous place.

Only deletions too broad to recover from are denied:
top-level directories, home and its children, ancestors of home, the working directory and its ancestors,
and /Volumes/<disk>. Targets decided by a variable or command substitution ask. Any other rm -r is let through.
"""
import os
import re

from .decision import Decision

GLOB_CHARS = re.compile(r"[*?\[]")
FIND_LEADING_OPTS = {"-H", "-L", "-P", "-E", "-X", "-s", "-x", "-d"}
FIND_LEADING_OPTS_WITH_ARG = {"-D"}
FIND_OPTIMIZE = re.compile(r"^-O\d*$")
FIND_EXEC = {"-exec", "-execdir", "-ok", "-okdir"}


def _norm(path):
    """normpath, plus collapsing a leading "//": POSIX normpath keeps it, but the kernel treats it as "/"."""
    return "/" + os.path.normpath(path).lstrip("/") if path.startswith("/") else os.path.normpath(path)


def _is_ancestor(parent, child):
    return parent == "/" or child.startswith(parent.rstrip("/") + "/")


def classify(target, cwd, include_cwd=True, origin=None):
    """Judge the deletion target. Return a deny / ask Decision, or None when it is fine.

    cwd is the working directory after tracking cd (None when it cannot be tracked). origin is the working
    directory the hook received when the command started, so cd .. && rm -rf repo, which deletes the original
    working directory, is stopped too. With include_cwd=False (the starting point of find), deleting inside the
    working directory is allowed.
    """
    home = _norm(os.path.expanduser("~"))
    if "`" in target or "$(" in target:
        return Decision("ask", f"recursive delete of a target decided by command substitution: {target}")
    expanded = re.sub(r"\$\{HOME\}|\$HOME\b", lambda _: home, target)
    if "$" in expanded:
        return Decision("ask", f"recursive delete of a target decided by a variable: {target}")
    if expanded == "~" or expanded.startswith("~/"):
        expanded = home + expanded[1:]
    elif expanded.startswith("~"):
        return Decision("ask", f"recursive delete of another user's home: {target}")

    # Globs:
    # - A glob that matches everything in a directory (* or ~/*) counts as deleting that directory
    # - A glob with a name prefix (build-* or ~/D*) counts as deleting a child of that directory
    #   (build-* in the working directory passes; ~/D* in home and /us* at the root are denied)
    m = GLOB_CHARS.search(expanded)
    if m:
        prefix = expanded[:m.start()]
        name_prefix = prefix.rsplit("/", 1)[-1]
        if name_prefix in ("", "."):
            expanded = prefix[:len(prefix) - len(name_prefix)] or "."
        else:
            expanded = os.path.join(os.path.dirname(prefix) or ".", "<glob>")

    if os.path.isabs(expanded):
        path = _norm(expanded)
    elif cwd is None:
        return Decision("ask", f"cannot judge the deletion target because the working directory cannot be tracked: {target}")
    else:
        path = _norm(os.path.join(cwd, expanded))

    here = _norm(cwd) if cwd is not None else None
    origin = _norm(origin) if origin else None
    # Directories that must not be deleted themselves, and directories whose ancestors must not be deleted either
    protected = {d for d in (here if include_cwd else None, origin if origin != here else None) if d}
    guarded = {d for d in (here, origin) if d}
    hits_workdir = path in protected or any(_is_ancestor(path, d) for d in guarded)

    if not include_cwd and here is not None and not hits_workdir:
        here_is_broad = here.count("/") <= 1 or here == home or _is_ancestor(here, home)
        if not here_is_broad and (path == here or _is_ancestor(here, path)):
            return None
    dangerous = (
        path.count("/") <= 1
        or path == home
        or _is_ancestor(path, home)
        or os.path.dirname(path) == home
        or (path.startswith("/Volumes/") and path.count("/") == 2)
        or hits_workdir
    )
    if dangerous:
        return Decision("deny", f"recursive delete of a broad location: {target}")
    return None


def check_rm(args, cwd, verdict, from_stdin=False, origin=None):
    """Check rm. from_stdin means the targets come from standard input through xargs."""
    recursive = False
    targets = []
    options_done = False
    for a in args:
        if not options_done and a == "--":
            options_done = True
        elif not options_done and a.startswith("--"):
            # GNU rm accepts unique abbreviations (--r is --recursive, --n is --no-preserve-root)
            if len(a) >= 3 and "--no-preserve-root".startswith(a):
                verdict.add(Decision("deny", "rm --no-preserve-root is not allowed"))
            elif len(a) >= 3 and "--recursive".startswith(a):
                recursive = True
        elif not options_done and a.startswith("-") and len(a) > 1:
            if set(a[1:]) & {"r", "R"}:
                recursive = True
        else:
            targets.append(a)
    if not recursive:
        return
    if from_stdin:
        verdict.add(Decision("ask", "cannot judge the targets of rm -r run through xargs"))
    for t in targets:
        result = classify(t, cwd, origin=origin)
        if result:
            verdict.add(result)


def split_find(args):
    """Split find's arguments into (starting paths, commands run by -exec and friends, whether -delete is present)."""
    i = 0
    paths = []
    while i < len(args):
        a = args[i]
        if a in FIND_LEADING_OPTS or FIND_OPTIMIZE.match(a):
            i += 1
        elif a in FIND_LEADING_OPTS_WITH_ARG:
            i += 2
        elif a == "-f" and i + 1 < len(args):  # BSD find: -f <path>
            paths.append(args[i + 1])
            i += 2
        else:
            break
    while i < len(args) and not args[i].startswith(("-", "(", "!")):
        paths.append(args[i])
        i += 1
    rest = args[i:]
    execs = []
    j = 0
    while j < len(rest):
        if rest[j] in FIND_EXEC:
            k = j + 1
            while k < len(rest) and rest[k] not in (";", "+"):
                k += 1
            if k > j + 1:
                execs.append(rest[j + 1:k])
            j = k
        j += 1
    return paths or ["."], execs, "-delete" in rest


def check_find(args, cwd, verdict, origin=None):
    """Deny find -delete / -exec rm whose starting point is dangerous. Searches inside the working directory are fine."""
    paths, execs, deletes = split_find(args)
    removes = deletes or any(os.path.basename(e[0]) == "rm" for e in execs)
    if not removes:
        return
    for p in paths:
        result = classify(p, cwd, include_cwd=False, origin=origin)
        if result:
            verdict.add(result)
