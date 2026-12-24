"""Judge a whole command string.

Each segment goes through the git push analysis, the declarative rules and the rm / find checks.
The strongest decision (deny > ask) is returned, or None (let through) when nothing matched.
"""
import os
import re
import shlex

from . import filesystem, git_push, github, sandbox
from .decision import Decision, Verdict
from .rules import command_name
from .shell import (
    COMMAND_ENV_VARS, DIR_CHANGERS, SHELLS, preprocess, split_segments, strip_prefix, substitution_text,
)

MAX_DEPTH = 4

# Commands run through a package runner (npx wrangler deploy, pnpm exec prisma ...).
# Value: None means the command follows the runner directly. A set means it follows one of those subcommands.
# A set containing "*" also takes the first word as the command when no subcommand is given
# (pnpm wrangler is the same as pnpm exec wrangler).
RUNNERS = {
    "npx": None, "bunx": None, "pnpx": None, "uvx": None,
    "pnpm": {"exec", "dlx", "*"}, "yarn": {"exec", "dlx", "*"},
    "npm": {"exec", "x"}, "bun": {"x"}, "bundle": {"exec"},
    "uv": {"run"}, "poetry": {"run"}, "pipx": {"run"},
}
RUNNER_OPTS_WITH_ARG = {"-p", "--package", "--filter", "-F", "-C", "--dir", "--cwd", "--from", "--with",
                        "--workspace", "-w", "--python", "--project"}
EXPORTERS = {"export", "declare", "typeset", "readonly", "local"}
# GNU -i / -l / -e take their value attached (-i{}), so the next word is not consumed as a value
XARGS_OPTS_WITH_ARG = {"-I", "-J", "-L", "-n", "-P", "-R", "-S", "-s", "-d", "-E", "-a",
                       "--max-args", "--max-procs", "--max-lines", "--max-chars", "--delimiter", "--arg-file",
                       "--process-slot-var"}
GIT_ENV_SENSITIVE_NAME = re.compile(r"^-*GIT_(DIR|WORK_TREE|NAMESPACE|EXEC_PATH|COMMON_DIR|INDEX_FILE|CONFIG\w*)\b")
# git itself, or a program or script named git-<...> (git-push, /usr/libexec/git-core/git-push, git-push.sh),
# but not a file that merely starts with git (git_push.py, github.py)
GIT_PROGRAM = re.compile(r"^git(-.*)?$")


def evaluate(command, cwd, config, disable_sandbox=False):
    """disable_sandbox: whether the call asks to run outside the sandbox (dangerouslyDisableSandbox)."""
    verdict = Verdict()
    verdict.origin_cwd = cwd
    git_push.start_budget()
    _check_command(command, cwd, config, verdict, 0)
    if verdict.best is not None and verdict.best.decision == "deny":
        return verdict.best
    sandboxed = sandbox.check(command, cwd, config, disable_sandbox)
    if sandboxed:
        return sandboxed
    if verdict.best is None or not (config.trust_own_issues_and_prs
                                    or config.trust_own_issues_and_prs_unrecognized is not None):
        return verdict.best
    return _trust_own_issues_and_prs(command, cwd, config, verdict)


def _trust_own_issues_and_prs(command, cwd, config, verdict):
    """Apply the trust_own_issues_and_prs exemption to a command whose every decision came from gh.pr-write or
    gh.issue-write. Returns None when the ask is removed, otherwise the best decision with the reason extended."""
    best = verdict.best
    kind = github.kind_of(verdict.decisions)
    if kind is None:
        return best
    unrecognized = config.trust_own_issues_and_prs_unrecognized
    if unrecognized is not None:
        why = f'value "{unrecognized}" not recognized'
    else:
        exempt, why = github.check(command, cwd, kind)
        if exempt:
            return None
    return Decision(best.decision, f"{best.reason} [trust_own_issues_and_prs: {why}]", rule=best.rule)


def _mentions_guarded(text, config):
    names = {"git", "rm", "find", "sudo", "doas"}
    for rule in config.rules:
        names.update(c for c in rule.commands if re.fullmatch(r"[\w.-]+", c))
    return re.search(r"(?<![\w.-])(" + "|".join(map(re.escape, sorted(names))) + r")(?![\w.-])", text) is not None


def _check_command(command, cwd, config, verdict, depth):
    if depth > MAX_DEPTH:
        verdict.add(Decision("ask", "cannot judge: nesting is too deep"))
        return
    command, shell_bodies = preprocess(command)
    for body in shell_bodies:
        _check_command(body, cwd, config, verdict, depth + 1)
    try:
        segments = list(split_segments(command))
    except ValueError:
        if _mentions_guarded(command, config):
            verdict.add(Decision("ask", "cannot judge: the command could not be parsed"))
        return

    state = {
        "cwd": cwd,
        "mentions_push": "push" in command or any("push" in tok for seg in segments for tok in seg),
        # A cd inside a subshell does not leak out, so the working directory is not tracked when parentheses appear
        "has_subshell": "(" in command,
        "command": command,
    }
    previous = None
    for raw in segments:
        try:
            _check_segment(raw, previous, state, config, verdict, depth)
        except Decision as d:
            verdict.add(d)
        previous = raw


def _check_segment(raw, previous, state, config, verdict, depth):
    cwd = state["cwd"]
    # Values such as GIT_PAGER=... or export GIT_SSH_COMMAND=... are run as commands by git and others
    for tok in raw:
        name, eq, value = tok.lstrip("-").partition("=")
        if eq and name in COMMAND_ENV_VARS and value:
            _check_command(value, cwd, config, verdict, depth + 1)
    # Check the contents of command substitutions, including those inside assignments (x=$(...)).
    # shlex does not treat backticks as quotes and splits their contents into several tokens,
    # so the whole segment is joined back together for them.
    if any("`" in tok for tok in raw):
        _check_command(substitution_text(" ".join(raw)), cwd, config, verdict, depth + 1)
    for tok in raw:
        if "$(" in tok:
            _check_command(substitution_text(tok), cwd, config, verdict, depth + 1)

    seg, privileged = strip_prefix(raw)
    if privileged and "system" not in config.disabled:
        verdict.add(Decision("ask", "running with administrator rights through sudo / doas needs confirmation"))
    if not seg:
        return

    head = os.path.basename(seg[0])
    if "$" in seg[0] or "`" in seg[0]:
        # When the first word is a variable and it is empty, the second word onwards runs as the command
        if state["mentions_push"] or "git" in state["command"].lower() \
                or _mentions_guarded(" ".join(seg[1:]), config):
            raise Decision("ask", f"cannot judge: the command to run is decided dynamically: {seg[0]}")
        return
    if head in EXPORTERS and any(GIT_ENV_SENSITIVE_NAME.match(tok) for tok in seg[1:]):
        raise Decision("ask", "setting git environment variables needs confirmation")
    if head in SHELLS:
        _check_shell(seg, previous, state, config, verdict, depth)
        return
    if head == "eval":
        _check_command(" ".join(seg[1:]), cwd, config, verdict, depth + 1)
        return
    if head in DIR_CHANGERS:
        state["cwd"] = None
        return
    if seg[0] == "cd":
        target = seg[1] if len(seg) > 1 else "~"
        if cwd is None or state["has_subshell"] or "$" in target or "`" in target or target == "-":
            state["cwd"] = None
        else:
            state["cwd"] = os.path.normpath(os.path.join(cwd, os.path.expanduser(target)))
        return

    _check_rules(seg, cwd, config, verdict, depth, from_stdin=False)

    if head == "git":
        for embedded in _git_embedded_commands(seg) + git_push.config_override_commands(seg):
            _check_command(embedded, cwd, config, verdict, depth + 1)
        git_push.check_git(seg, cwd, config.protected)
    elif state["mentions_push"] and any(_names_git(tok) for tok in seg[1:]):
        raise Decision("ask", f"git push may be run through {head}")


def _names_git(token):
    """Whether the first word of token runs git (watch git push ..., parallel ::: 'git push ...')."""
    words = token.split(None, 1)
    return GIT_PROGRAM.match(os.path.basename(words[0] if words else "")) is not None


def _check_shell(seg, previous, state, config, verdict, depth):
    cwd = state["cwd"]
    for j in range(1, len(seg)):
        tok = seg[j]
        if tok.startswith("-") and not tok.startswith("--") and "c" in tok[1:]:
            if j + 1 < len(seg):
                _check_command(seg[j + 1], cwd, config, verdict, depth + 1)
            return
    # No -c: the shell reads a script file, a here-string or standard input
    if "<<<" in seg:
        i = seg.index("<<<")
        if i + 1 < len(seg):
            _check_command(seg[i + 1], cwd, config, verdict, depth + 1)
    if previous and os.path.basename(previous[0]) in ("echo", "printf") and len(previous) > 1:
        _check_command(" ".join(previous[1:]), cwd, config, verdict, depth + 1)
    if "git" in state["command"] and state["mentions_push"]:
        verdict.add(Decision("ask", f"cannot judge the commands passed to {os.path.basename(seg[0])}"))


def _unwrap_runner(seg):
    """Return the tokens with the package runner removed, or None when seg is not a runner."""
    spec = RUNNERS.get(command_name(seg[0]), False)
    if spec is False:
        return None
    rest = seg[1:]
    while rest and rest[0].startswith("-"):
        rest = rest[2:] if rest[0] in RUNNER_OPTS_WITH_ARG else rest[1:]
    if not rest:
        return None
    if spec is None:
        return rest
    if rest[0] in spec:
        rest = rest[1:]
        while rest and rest[0].startswith("-"):
            rest = rest[2:] if rest[0] in RUNNER_OPTS_WITH_ARG else rest[1:]
        return rest or None
    return rest if "*" in spec else None


def _git_embedded_commands(seg):
    """Return the shell commands git runs internally (submodule foreach, rebase --exec, bisect run)."""
    commands = []
    words = [t for t in seg[1:] if not t.startswith("-")]
    if "submodule" in words and "foreach" in seg:
        rest = seg[seg.index("foreach") + 1:]
        while rest and rest[0].startswith("-"):
            rest = rest[1:]
        if rest:
            commands.append(" ".join(rest))
    if "rebase" in words:
        for i, tok in enumerate(seg):
            if tok in ("-x", "--exec") and i + 1 < len(seg):
                commands.append(seg[i + 1])
            elif tok.startswith("--exec="):
                commands.append(tok[len("--exec="):])
            elif tok.startswith("-x") and len(tok) > 2:
                commands.append(tok[2:])
    if "bisect" in words and "run" in seg:
        rest = seg[seg.index("run") + 1:]
        if rest:
            commands.append(shlex.join(rest))
    return commands


def _strip_xargs(args):
    while args and args[0].startswith("-"):
        opt = args[0]
        if opt == "--":
            return args[1:]
        args = args[2:] if opt in XARGS_OPTS_WITH_ARG else args[1:]
    return args


def _check_rules(seg, cwd, config, verdict, depth, from_stdin):
    if depth > MAX_DEPTH:
        verdict.add(Decision("ask", "cannot judge: nesting is too deep"))
        return
    candidates = [seg]
    unwrapped = _unwrap_runner(seg)
    if unwrapped:
        candidates.append(unwrapped)
    for cand in candidates:
        name = command_name(cand[0])
        args = cand[1:]
        for rule in config.rules:
            if rule.matches(name, args):
                verdict.add(Decision(rule.decision, f"{rule.reason} ({rule.id})", rule=rule))
        if name == "rm" and "filesystem" not in config.disabled:
            filesystem.check_rm(args, cwd, verdict, from_stdin=from_stdin, origin=verdict.origin_cwd)
        elif name == "find":
            if "filesystem" not in config.disabled:
                filesystem.check_find(args, cwd, verdict, origin=verdict.origin_cwd)
            for sub in filesystem.split_find(args)[1]:
                _check_subcommand(sub, cwd, config, verdict, depth, from_stdin=False)
        elif name == "xargs":
            sub = _strip_xargs(args)
            if sub:
                _check_subcommand(sub, cwd, config, verdict, depth, from_stdin=True)


def _check_subcommand(sub, cwd, config, verdict, depth, from_stdin):
    """Check a command started by find -exec / xargs, looking through wrappers, shells and eval."""
    try:
        sub, privileged = strip_prefix(sub)
    except Decision as d:
        verdict.add(d)
        return
    if privileged and "system" not in config.disabled:
        verdict.add(Decision("ask", "running with administrator rights through sudo / doas needs confirmation"))
    if not sub:
        return
    if command_name(sub[0]) in SHELLS or sub[0] == "eval":
        _check_command(shlex.join(sub), cwd, config, verdict, depth + 1)
        return
    _check_rules(sub, cwd, config, verdict, depth + 1, from_stdin=from_stdin)
