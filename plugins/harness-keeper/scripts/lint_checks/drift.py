"""D1–D3: commands, paths and the package manager named in the harness against the project.
Commands are checked for existence only and never run."""
import os
import re

import report

from .harness import code_tokens, commands, finding, inside, load_json

SCRIPT = re.compile(r"^(npm|pnpm|yarn|bun)\s+run\s+([^\s-]\S*)")
NPM_LIFECYCLE = re.compile(r"^npm\s+(test|start)(?:\s|$)")
MAKE = re.compile(r"^make\s+(?:\S+=\S*\s+)*([^\s=-][^\s=]*)(?=\s|$)")
PACKAGE_OPTIONS = {"--workspace", "--workspaces", "--prefix", "--cwd", "--dir", "--filter"}
ELSEWHERE = re.compile(r"(?:^|\s)(?:%s)(?:[=\s]|$)"
                       % "|".join(["-w", "-C"] + sorted(PACKAGE_OPTIONS)))
MAKE_RULE = re.compile(r"^([^\s:#=][^:#=]*?)\s*::?(?!=)", re.M)
MAKE_INCLUDE = re.compile(r"^\s*-?s?include\s", re.M)
MAKEFILES = ("GNUmakefile", "makefile", "Makefile")
PLACEHOLDER = re.compile(r"[<>{}$\[\]]|\.\.\.")
PATH_EXCLUDED = set(" *?[]{}<>$~:@")
LOCKFILES = {"pnpm-lock.yaml": "pnpm", "yarn.lock": "yarn", "package-lock.json": "npm",
             "bun.lock": "bun", "bun.lockb": "bun"}
MANAGERS = ("npm", "pnpm", "yarn", "bun")
GLOBAL_FLAGS = {"-g", "--global", "global"}


def _nearest_package(h, directory, cache):
    if directory not in cache:
        candidate = os.path.join(directory, "package.json")
        if os.path.isfile(candidate):
            cache[directory] = (h.rel(candidate), load_json(candidate))
        elif directory == h.root or not inside(directory, h.root):
            cache[directory] = (None, None)
        else:
            cache[directory] = _nearest_package(h, os.path.dirname(directory), cache)
    return cache[directory]


def _make_targets(h):
    for name in MAKEFILES:
        text = h.read_project_file(name)
        if text is None:
            continue
        if MAKE_INCLUDE.search(text):
            return name, None
        targets = set()
        for m in MAKE_RULE.finditer(text):
            targets.update(m.group(1).split())
        if any("%" in t or "$" in t for t in targets):
            return name, None
        return name, targets
    return None, None


def _script(cmd):
    m = SCRIPT.match(cmd)
    if m:
        name = m.group(2)
        return None if m.group(1) == "bun" and ("/" in name or "." in name) else name
    m = NPM_LIFECYCLE.match(cmd)
    return m.group(1) if m else None


def d1(h):
    out = []
    make_file, targets = _make_targets(h)
    packages = {}
    for rel in h.md_files():
        for lineno, cmd in commands(h.markdown[rel]):
            if ELSEWHERE.search(cmd):
                continue
            name = _script(cmd)
            if name is not None:
                if PLACEHOLDER.search(name):
                    continue
                package, data = _nearest_package(h, os.path.dirname(h.abs(rel)), packages)
                scripts = data.get("scripts") if data else None
                if data is None or (isinstance(scripts, dict) and name in scripts):
                    continue
                out.append(finding("D1", "error", "Command names a script that package.json lacks",
                                   [(rel, lineno, cmd)],
                                   "%s defines no %r script." % (package, name),
                                   "Point to an existing script, or remove the line if the "
                                   "script was dropped on purpose."))
                continue
            m = MAKE.match(cmd)
            if (m and targets is not None and m.group(1) not in targets
                    and not PLACEHOLDER.search(m.group(1))):
                out.append(finding("D1", "error", "Command names a make target the Makefile lacks",
                                   [(rel, lineno, cmd)],
                                   "%s defines no %r target." % (make_file, m.group(1)),
                                   "Point to an existing target, or remove the line if the "
                                   "target was dropped on purpose."))
    return out


def _path_token(token):
    token = report.normalize_file(token.rstrip(".,;)").split("#")[0]).rstrip("/")
    if "/" not in token or token.startswith(("/", "-")) or PLACEHOLDER.search(token):
        return None
    if PATH_EXCLUDED & set(token):
        return None
    return token


def d2(h):
    out = []
    for rel in h.md_files():
        bases = [h.root, os.path.dirname(h.abs(rel))]
        for lineno, raw in code_tokens(h.markdown[rel]):
            token = _path_token(raw)
            if token is None:
                continue
            first = token.split("/")[0]
            checked = [b for b in bases if os.path.exists(os.path.join(b, first))]
            if not checked or any(os.path.exists(os.path.join(b, token)) for b in checked):
                continue
            out.append(finding("D2", "warning", "Path does not exist", [(rel, lineno, token)],
                               "%s exists, but %s does not." % (first, token),
                               "Point to the current path, or remove the reference."))
    return out


def _manager(h):
    found = {m for name, m in LOCKFILES.items() if os.path.isfile(h.abs(name))}
    if not found:
        data = load_json(h.abs("package.json"))
        declared = data.get("packageManager") if data else None
        if isinstance(declared, str) and declared.split("@")[0] in MANAGERS:
            found = {declared.split("@")[0]}
    return found.pop() if len(found) == 1 else None


def _names_another_package(words):
    # -w counts only right after the manager: later it is usually a tool's watch flag (tsc -w).
    own = words[:words.index("--")] if "--" in words else words
    return words[1:2] in (["-w"], ["-C"]) or any(w.split("=")[0] in PACKAGE_OPTIONS for w in own)


def d3(h):
    manager = _manager(h)
    if manager is None:
        return []
    out = []
    for rel in h.md_files():
        block_lines = {lineno for lineno, _ in h.markdown[rel].shell_lines}
        for lineno, cmd in commands(h.markdown[rel]):
            words = cmd.split()
            if len(words) < 2 and lineno not in block_lines:
                continue
            if (words[0] not in MANAGERS or words[0] == manager
                    or GLOBAL_FLAGS & set(words[1:]) or _names_another_package(words)):
                continue
            out.append(finding("D3", "warning", "Command uses a different package manager",
                               [(rel, lineno, cmd)],
                               "The lockfile shows this project uses %s." % manager,
                               "Use %s, or remove the line." % manager))
    return out
