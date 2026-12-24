"""D1–D3: commands, paths and the package manager named in the harness against the project.
Commands are checked for existence only and never run."""
import os
import re

import report

from .harness import code_tokens, commands, finding, inside, load_json

SCRIPT = re.compile(r"^(npm|pnpm|yarn|bun)\s+run\s+([^\s-]\S*)")
NPM_LIFECYCLE = re.compile(r"^npm\s+(test|start)(?:\s|$)")
PACKAGE_OPTIONS = {"--workspace", "--workspaces", "--prefix", "--cwd", "--dir", "--filter"}
ELSEWHERE = re.compile(r"(?:^|\s)(?:%s)(?:[=\s]|$)"
                       % "|".join(["-w", "-C"] + sorted(PACKAGE_OPTIONS)))
MAKE_RULE = re.compile(r"^([^\s:#=][^:#=]*?)\s*::?(?!=)", re.M)
MAKE_INCLUDE = re.compile(r"^\s*-?s?include\s", re.M)
MAKE_DIRECTORY = re.compile(r"^(?:-C|--directory=)(.+)$")
SHELL_QUOTING = re.compile(r"[\"'`$]")
MAKE_BUNDLED = re.compile(r"^-[^-]*[fC]")
MAKE_LONG = ("--directory", "--file", "--makefile")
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


def _up_to_root(h, directory):
    while inside(directory, h.root):
        yield directory
        directory = os.path.dirname(directory)


def _make_targets(h, directory):
    name = next((n for n in MAKEFILES if os.path.isfile(os.path.join(directory, n))), None)
    if name is None:
        return None
    rel = h.rel(os.path.join(directory, name))
    text = h.read_project_file(rel)
    if text is None or MAKE_INCLUDE.search(text):
        return rel, None
    targets = {t for m in MAKE_RULE.finditer(text) for t in m.group(1).split()}
    if ".DEFAULT" in targets or any("%" in t or "$" in t for t in targets):
        return rel, None
    return rel, targets


def _abbreviates(word, options):
    name = word.split("=")[0]
    return len(name) > 2 and name.startswith("--") and any(o.startswith(name) for o in options)


def _make_command(cmd):
    words = iter(cmd.split())
    if next(words, None) != "make":
        return None
    target, directories = None, []
    for word in words:
        if word.startswith("#") or word == "&":
            break
        if target is None and SHELL_QUOTING.search(word):
            return None
        m = MAKE_DIRECTORY.match(word)
        if m:
            directories.append(m.group(1))
        elif word in ("-C", "--directory"):
            directories.append(next(words, "."))
        elif (word.endswith("\\") or MAKE_BUNDLED.match(word) or _abbreviates(word, MAKE_LONG)
              or (word.startswith("-") and target is None)):
            return None
        elif target is None and not word.startswith("-") and "=" not in word:
            target = word
    if target is None or len(directories) > 1 \
            or any(PLACEHOLDER.search(w) for w in [target] + directories):
        return None
    return target, directories[0] if directories else None


def _makefiles_without(h, rel, target, directory, cache):
    base = os.path.dirname(h.abs(rel))
    if directory is None:
        places = _up_to_root(h, base)
    else:
        places = dict.fromkeys(os.path.realpath(os.path.join(b, directory))
                               for b in (base, h.root))
    found = []
    for place in places:
        if not inside(place, h.root):
            continue
        if place not in cache:
            cache[place] = _make_targets(h, place)
        if cache[place] is None:
            continue
        makefile, targets = cache[place]
        if targets is None or target in targets:
            return []
        found.append(makefile)
    return found


def _script(cmd):
    m = SCRIPT.match(cmd)
    if m:
        manager, name = m.groups()
        return None if manager == "bun" and ("/" in name or "." in name) else (manager, name)
    m = NPM_LIFECYCLE.match(cmd)
    return ("npm", m.group(1)) if m else None


def _runs_without_script(h, cmd, manager, name, directory):
    if name == "env" and manager in ("npm", "yarn"):
        return True
    if manager == "npm" and "--if-present" in cmd.split(" -- ")[0].split():
        return True
    if manager in ("npm", "pnpm"):
        return name == "start" and os.path.isfile(os.path.join(directory, "server.js"))
    bins = [os.path.join(d, "node_modules", ".bin") for d in _up_to_root(h, directory)]
    bins = [b for b in bins if os.path.isdir(b)]
    return not bins or any(os.path.exists(os.path.join(b, name)) for b in bins)


def d1(h):
    out = []
    packages, makefiles, evidences = {}, {}, {}
    for rel in h.md_files():
        for lineno, cmd in commands(h.markdown[rel]):
            script = _script(cmd)
            if script is not None:
                manager, name = script
                if ELSEWHERE.search(cmd) or PLACEHOLDER.search(name):
                    continue
                package, data = _nearest_package(h, os.path.dirname(h.abs(rel)), packages)
                scripts = data.get("scripts") if data else None
                if data is None or (isinstance(scripts, dict) and name in scripts):
                    continue
                if _runs_without_script(h, cmd, manager, name, os.path.dirname(h.abs(package))):
                    continue
                evidence = "%s defines no %r script" % (package, name)
                if manager in ("yarn", "bun"):
                    evidence += ", and no node_modules/.bin has it"
                out.append(finding("D1", "error", "Command names a script that package.json lacks",
                                   [(rel, lineno, cmd)], evidence + ".",
                                   "Point to an existing script, or remove the line if the "
                                   "script was dropped on purpose."))
                continue
            make = _make_command(cmd)
            missing = _makefiles_without(h, rel, *make, makefiles) if make else []
            if missing:
                f = finding("D1", "error", "Command names a make target the Makefile lacks",
                            [(rel, lineno, cmd)],
                            "No %r target in %s." % (make[0], ", ".join(missing)),
                            "Point to an existing target, or remove the line if the "
                            "target was dropped on purpose.")
                # Two -C directories that redact alike share an ID, and the report is rejected
                # when findings with one ID differ.
                f["evidence"] = evidences.setdefault(report.finding_id(f), f["evidence"])
                out.append(f)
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
