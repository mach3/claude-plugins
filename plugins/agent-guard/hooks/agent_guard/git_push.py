"""Analyse where a git push goes and which options it uses.

Policy: let through only the forms known to be safe, deny the dangerous ones, and ask about anything
that cannot be judged.

- deny: force pushes (the --force family and its abbreviations, -f, +refspec)
- deny: deleting remote branches and bulk pushes (--delete / --mirror / --all / --branches / --prune and
        their abbreviations, -d, :refspec)
- deny: pushes whose destination is the default branch (origin/HEAD), main / master, or an extra protected branch
- ask : options not on the known-safe list, config overrides through -c / GIT_CONFIG_*, aliases that may push,
        command substitution, push.default=matching or remote.*.push / mirror settings, detached HEAD,
        and commands that cannot be parsed

Ref names are not normalised here; git resolves them (rev-parse --symbolic-full-name).
"""
import os
import re
import subprocess
import time

from .decision import Decision

ALWAYS_PROTECTED = {"main", "master"}

DENY_FORCE = ("--force", "--force-with-lease", "--force-if-includes")
DENY_BULK = ("--delete", "--mirror", "--all", "--branches", "--prune")
ASK_LONG = ("--tags",)
SAFE_LONG = {
    "--set-upstream", "--dry-run", "--verbose", "--quiet", "--no-verify", "--verify",
    "--follow-tags", "--no-follow-tags", "--porcelain", "--progress", "--no-progress",
    "--atomic", "--no-atomic", "--no-force-with-lease",
}
SAFE_SHORT = set("unvq")
GIT_OPTS_WITH_ARG = {"-C", "--exec-path"}
GIT_REPO_OVERRIDES = {"--git-dir", "--work-tree", "--namespace"}
GIT_CONFIG_OPTS = {"-c", "--config-env"}
CONFIG_SENSITIVE_KEY = re.compile(r"^(alias|remote|push|branch|url|include|includeif)\.", re.IGNORECASE)
# Keys that are known to be safe to override with -c (an allowlist).
SAFE_CONFIG_KEY = re.compile(
    r"^(commit\.gpgsign|tag\.gpgsign|color\.[\w.-]+|core\.quotepath|advice\.[\w.-]+|user\.(name|email)"
    r"|init\.defaultbranch|log\.[\w.-]+|pull\.(rebase|ff)|rebase\.(autosquash|autostash|updaterefs)"
    r"|merge\.(ff|conflictstyle)|status\.[\w.-]+|diff\.(noprefix|renames|algorithm|colormoved)"
    r"|protocol\.version|gc\.auto|maintenance\.auto|fetch\.prune|credential\.interactive)=",
    re.IGNORECASE,
)
# Keys whose value git runs as a command. The engine checks the value itself as a command.
COMMAND_CONFIG_KEY = re.compile(
    r"^(core\.(pager|editor|sshcommand|fsmonitor|askpass)|sequence\.editor|pager\.[\w.-]+|diff\.external"
    r"|diff\.[\w.-]+\.(command|textconv)|gpg\.(program|[\w-]+\.program)|credential\.([^=]+\.)?helper"
    r"|filter\.[\w.-]+\.(clean|smudge|process)|merge\.[\w.-]+\.driver|interactive\.difffilter)=",
    re.IGNORECASE,
)
PLAIN_REF = re.compile(r"^[A-Za-z0-9._/-]+$")
# git's built-in subcommands. git ignores aliases that share a built-in's name, so these need no alias lookup.
BUILTIN_SUBCOMMANDS = {
    "add", "am", "apply", "archive", "bisect", "blame", "branch", "bundle", "cat-file", "check-ignore",
    "checkout", "cherry", "cherry-pick", "clean", "clone", "commit", "config", "count-objects", "describe",
    "diff", "difftool", "fetch", "for-each-ref", "format-patch", "fsck", "gc", "grep", "help", "init", "log",
    "ls-files", "ls-remote", "ls-tree", "merge", "merge-base", "mergetool", "mv", "notes", "pull", "push",
    "range-diff", "rebase", "reflog", "remote", "reset", "restore", "rev-list", "rev-parse", "revert", "rm",
    "shortlog", "show", "show-ref", "sparse-checkout", "stash", "status", "submodule", "switch",
    "symbolic-ref", "tag", "update-ref", "version", "whatchanged", "worktree",
}
# Time allowed for git queries in one check, in seconds. Kept well below the hook timeout (15 seconds).
GIT_BUDGET = 8.0
GIT_CALL_TIMEOUT = 3.0
_deadline = None


def start_budget(seconds=GIT_BUDGET):
    global _deadline
    _deadline = time.monotonic() + seconds


def ask(reason):
    return Decision("ask", reason)


def deny(reason):
    return Decision("deny", reason)


def config_override_commands(seg):
    """Return the values of `git -c key=value` whose value is run as a command (a leading ! is removed)."""
    commands = []
    i = 1
    while i < len(seg) and seg[i].startswith("-"):
        opt = seg[i]
        if opt == "-c" and i + 1 < len(seg):
            value = seg[i + 1]
            i += 2
        elif opt.startswith("-c") and len(opt) > 2:
            value = opt[2:]
            i += 1
        else:
            i += 2 if opt in GIT_OPTS_WITH_ARG else 1
            continue
        if COMMAND_CONFIG_KEY.match(value):
            commands.append(value.split("=", 1)[1].lstrip("!"))
    return commands


def git(args, cwd):
    """Query git. Return its output when it succeeds with output, otherwise None.

    Raises ask when git is slow, missing, or the directory does not exist. Reading any of those as
    "not configured" would silently skip the mirror and remote.*.push checks.
    """
    if cwd is not None and not os.path.isdir(cwd):
        raise ask(f"cannot read git settings because the working directory does not exist: {cwd}")
    timeout = GIT_CALL_TIMEOUT
    if _deadline is not None:
        timeout = min(timeout, _deadline - time.monotonic())
        if timeout <= 0:
            raise ask("git answered too slowly, so the check was stopped")
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ask("git answered too slowly, so the check was stopped")
    except OSError:
        raise ask("cannot run git, so its settings cannot be read")
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def matches_abbrev(name, options):
    """Whether name equals one of options or is an abbreviation (prefix) of one."""
    return any(opt == name or (len(name) > 3 and opt.startswith(name)) for opt in options)


def protected_branches(remote, cwd, extra):
    names = set(ALWAYS_PROTECTED) | set(extra)
    head = git(["symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD"], cwd)
    if head and "/" in head:
        names.add(head.split("/", 1)[1])
    return names


def dst_hits_protected(dst, protected):
    """Whether dst resolves to a protected branch under git's ref rules (ref_rev_parse_rules)."""
    candidates = {dst, f"refs/{dst}", f"refs/heads/{dst}", f"refs/tags/{dst}", f"refs/remotes/{dst}"}
    return any(f"refs/heads/{p}" in candidates for p in protected)


def check_push(args, cwd, extra_protected):
    for a in args:
        if "$" in a or "`" in a:
            raise ask(f"cannot judge git push because an argument comes from a variable or command substitution: {a}")
    positionals = []
    for i, a in enumerate(args):
        if a == "--":
            positionals.extend(args[i + 1:])
            break
        if a.startswith("--"):
            name = a.split("=", 1)[0]
            if name in SAFE_LONG:
                continue
            if matches_abbrev(name, DENY_FORCE):
                raise deny(f"force push is not allowed: {a}")
            if matches_abbrev(name, DENY_BULK):
                raise deny(f"deleting remote branches and bulk pushes are not allowed: {a}")
            if matches_abbrev(name, ASK_LONG):
                raise ask("pushing tags needs confirmation")
            raise ask(f"option not known to be safe: {a}")
        elif a.startswith("-") and len(a) > 1:
            flags = a[1:]
            if "f" in flags:
                raise deny(f"force push is not allowed: {a}")
            if "d" in flags:
                raise deny(f"deleting remote branches is not allowed: {a}")
            if not set(flags) <= SAFE_SHORT:
                raise ask(f"option not known to be safe: {a}")
        else:
            positionals.append(a)

    current = git(["symbolic-ref", "--short", "HEAD"], cwd)
    if positionals:
        remote = positionals[0]
    else:
        # Pick the push remote in git's order: pushRemote -> remote.pushDefault -> branch.*.remote -> origin.
        remote = ((current and git(["config", f"branch.{current}.pushRemote"], cwd))
                  or git(["config", "remote.pushDefault"], cwd)
                  or (current and git(["config", f"branch.{current}.remote"], cwd))
                  or "origin")
    protected = protected_branches(remote, cwd, extra_protected)
    refspecs = positionals[1:]

    if git(["config", f"remote.{remote}.mirror"], cwd) == "true":
        raise deny(f"pushing to a remote with remote.{remote}.mirror enabled is not allowed")
    if git(["config", "--get-all", f"remote.{remote}.push"], cwd):
        raise ask(f"cannot tell where the push goes because remote.{remote}.push is set")
    push_default = git(["config", "push.default"], cwd)

    if not refspecs:
        if push_default == "matching":
            raise ask("cannot tell where the push goes because push.default=matching")
        if not current:
            raise ask("cannot tell the destination branch of a push from a detached HEAD")
        upstream = git(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], cwd)
        targets = {current}
        if upstream and "/" in upstream:
            targets.add(upstream.split("/", 1)[1])
        hit = targets & protected
        if hit:
            raise deny(f"pushing to the default branch ({', '.join(sorted(hit))}) is not allowed")
        return

    for spec in refspecs:
        if spec.startswith("+"):
            raise deny(f"force push (+refspec) is not allowed: {spec}")
        if spec.startswith(":"):
            raise deny(f"deleting remote branches is not allowed: {spec}")
        src, colon, dst = spec.partition(":")
        if not colon and push_default in ("upstream", "tracking"):
            full = git(["rev-parse", "--symbolic-full-name", "--verify", "--quiet", src], cwd)
            if not full or not full.startswith("refs/heads/"):
                raise ask(f"with push.default={push_default}, cannot identify the source as a local branch: {src}")
            src_branch = full[len("refs/heads/"):]
            merge = git(["config", f"branch.{src_branch}.merge"], cwd)
            if merge and dst_hits_protected(merge[len("refs/heads/"):] if merge.startswith("refs/heads/") else merge,
                                            protected):
                raise deny(f"push.default={push_default} makes {src} push to the default branch")
        dst = dst or src
        if dst in ("HEAD", "@"):
            if not current:
                raise ask("cannot tell the destination branch of a push from a detached HEAD")
            dst = current
        if not PLAIN_REF.match(dst) or "*" in spec:
            raise ask(f"cannot tell where this refspec pushes to: {spec}")
        if dst_hits_protected(dst, protected):
            raise deny(f"pushing to the default branch ({dst}) is not allowed")


def check_git(seg, cwd, extra_protected):
    """Check one git command. Raise Decision when it is dangerous; do nothing otherwise."""
    seg_cwd = cwd
    overrides_config = False
    config_seen = False
    i = 1
    while i < len(seg) and seg[i].startswith("-"):
        opt = seg[i]
        name = opt.split("=", 1)[0]
        if name in GIT_CONFIG_OPTS:
            # Allowlisted keys pass. Keys that name a command (core.pager, ...) have their value checked by the
            # engine. Other keys (core.hookspath, alias.*, ...) and --config-env, whose value comes from the
            # environment, ask.
            value = opt.split("=", 1)[1] if "=" in opt else (seg[i + 1] if i + 1 < len(seg) else "")
            if name == "--config-env" or not (SAFE_CONFIG_KEY.match(value) or COMMAND_CONFIG_KEY.match(value)):
                overrides_config = True
            config_seen = True
            i += 1 if "=" in opt else 2
            continue
        if name in GIT_REPO_OVERRIDES:
            raise ask(f"cannot judge a git command that switches repository with {name}")
        if opt == "-C" and i + 1 < len(seg):
            target = os.path.expanduser(seg[i + 1])
            if os.path.isabs(target):
                seg_cwd = os.path.normpath(target)
            elif seg_cwd is not None:
                seg_cwd = os.path.normpath(os.path.join(seg_cwd, target))
            i += 2
            continue
        if name in GIT_OPTS_WITH_ARG:
            i += 1 if "=" in opt else 2
            continue
        i += 1
    if i >= len(seg):
        return
    sub = seg[i]
    if "$" in sub or "`" in sub:
        raise ask(f"the git subcommand is built dynamically: {sub}")
    if sub == "push":
        if overrides_config or config_seen:
            raise ask("a git push with settings overridden by -c / --config-env needs confirmation")
        if seg_cwd is None:
            raise ask("cannot tell where git push goes because the working directory cannot be tracked")
        check_push(seg[i + 1:], seg_cwd, extra_protected)
        return
    rest = seg[i + 1:]
    if sub == "send-pack" or (sub == "subtree" and "push" in rest):
        raise ask(f"cannot tell where git {sub} pushes to")
    if sub == "remote" and any(t in ("add", "set-url", "rename") for t in rest):
        raise ask("adding or changing a remote affects where pushes go and needs confirmation")
    if overrides_config or (config_seen and sub not in BUILTIN_SUBCOMMANDS):
        raise ask("a git command with settings overridden by -c / --config-env needs confirmation")
    if sub == "config" and any(CONFIG_SENSITIVE_KEY.match(t) for t in rest) \
            and not any(t.startswith("--get") or t in ("-l", "--list") for t in rest):
        raise ask("changing git settings that affect where pushes go (alias / remote / push / branch / url) "
                  "needs confirmation")
    if sub in BUILTIN_SUBCOMMANDS:
        return
    if seg_cwd is None:
        raise ask(f"cannot tell whether git {sub} is an alias because the working directory cannot be tracked")
    if git(["config", "--get", f"alias.{sub}"], seg_cwd):
        raise ask(f"git aliases are not followed and need confirmation: {sub}")
