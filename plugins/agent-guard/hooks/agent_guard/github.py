"""The trust_own_issues_and_prs exemption: let a plain gh pr / gh issue write through without asking when it
creates an issue or PR in the current repository, edits one the authenticated user authored on github.com, or
comments on one the authenticated user authored in the current repository.

Policy: exempt only what can be established; anything else stays ask, with the reason saying why.

- Only a single plain invocation (`gh pr|issue <subcommand> ...`): no other commands, prefix assignments,
  wrappers, path to gh, global flags, `$` or backtick.
- The flags each subcommand accepts come from gh 2.106.1's --help (SUBCOMMANDS). An unknown flag asks.
- Creation: without -R / --repo, or with a --repo that `gh repo view` resolves to the same github.com repository as the
  one it picks without an argument. Never while GH_REPO is set, which makes gh create where the remotes do not say.
  gh pr create also needs HEAD to equal its upstream (already pushed), because gh pr create may push the branch
  itself, which would bypass the protected-branch check in git_push.py.
- Edits and comments: the target is looked up with `gh <kind> view` and its author compared with `gh api user`.
  Lookups go to github.com only: a URL selector or --repo naming another host is never queried. A comment (gh <kind>
  comment, or close / reopen with --comment) also needs the target to be in the repository `gh repo view` picks,
  so that comments are posted only in the current repository (their text may still mention people elsewhere).
"""
import json
import os
import re
import signal
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from . import git_push
from .catalog import RULES
from .decision import Decision
from .shell import preprocess, split_segments

# The built-in rules whose ask the exemption may remove, by kind. Compared by identity, not by id, so an extra
# rule that reuses the id never counts.
RULE_KINDS = {
    "pr": next(r for r in RULES if r.id == "gh.pr-write"),
    "issue": next(r for r in RULES if r.id == "gh.issue-write"),
}
# Time allowed for gh lookups in one check, in seconds. Separate from git_push's budget. gh pr create --repo runs its
# git checks (two calls of at most 3 seconds) before its gh lookups (at most 4 seconds plus 1 to clean up), so the
# two run in series and stay below the hook timeout (15 seconds).
GH_BUDGET = 6.0
GH_CALL_TIMEOUT = 4.0
# gh run by the hook must never wait for input or decorate its output.
GH_ENV = {
    "GH_PROMPT_DISABLED": "1", "GH_PAGER": "cat", "PAGER": "cat", "NO_COLOR": "1", "CLICOLOR": "0",
    "GH_NO_UPDATE_NOTIFIER": "1", "GH_NO_EXTENSION_UPDATE_NOTIFIER": "1", "GH_SPINNER_DISABLED": "1",
    "CLICOLOR_FORCE": "0",
}
# Removed from gh's environment: it would make gh behave as if it ran in a terminal
GH_ENV_REMOVED = {"GH_FORCE_TTY"}
GITHUB_URL = {
    "pr": re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[0-9]+$"),
    "issue": re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/issues/[0-9]+$"),
}
URL_SCHEME = re.compile(r"^https?:", re.IGNORECASE)
GITHUB_REPO = re.compile(r"^(github\.com/)?[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
# The --repo values on creation that are looked up, matched against the whole value. Any other form asks without a
# lookup, so that no other host is ever queried.
_PART = r"[A-Za-z0-9_.][A-Za-z0-9_.-]*"  # never starts with -, so gh cannot read it as a flag
_NAME = rf"{_PART}/{_PART}"
_HOST = r"(?i:github\.com)"
CREATE_REPO = re.compile(
    rf"{_NAME}|{_HOST}/{_NAME}|https://{_HOST}/{_NAME}(\.git)?/?|git@{_HOST}:{_NAME}(\.git)?")
GITHUB_REPO_URL = re.compile(rf"https://github\.com/{_NAME}")
# The repository gh picks without an argument: creation and comments are held to it
CURRENT_REPO_VIEW = ["repo", "view", "--json", "url"]
NOUN = {"pr": "PR", "issue": "issue"}
A_NOUN = {"pr": "a PR", "issue": "an issue"}
TOO_SLOW = "gh answered too slowly, so the lookup was stopped"


class NotExempt(Exception):
    """The command keeps its ask. The message says why."""


class Spec:
    """What one `gh <kind> <subcommand>` accepts.

    values / booleans map every spelling of a flag ("-t", "--title") to its long name.
    refused holds long names that are never exempted. A refused boolean written --name=false is not refused.
    selectors is the (minimum, maximum) number of positional arguments.
    """

    def __init__(self, values, booleans, selectors, refused=()):
        self.values = _spellings(values + REPO)
        self.booleans = _spellings(booleans + HELP)
        self.selectors = selectors
        self.refused = set(refused)


def _spellings(flags):
    names = {}
    for flag in flags:
        *short, long = flag.split()
        for name in short + [long]:
            names[name] = long
    return names


REPO = ["-R --repo"]
HELP = ["--help"]
# gh pr comment and gh issue comment take the same flags. --delete-last cannot be undone, and --editor / --web
# write the text where the agent cannot show it first. --yes only acts with --delete-last.
COMMENT_VALUES = ["--attach", "-b --body", "-F --body-file"]
COMMENT_BOOLEANS = ["--create-if-none", "--delete-last", "-e --editor", "--edit-last", "-w --web", "--yes"]
COMMENT_REFUSED = ["--delete-last", "--editor", "--web"]
SUBCOMMANDS = {
    ("pr", "create"): Spec(
        values=["-a --assignee", "--attach", "-B --base", "-b --body", "-F --body-file", "-H --head",
                "-l --label", "-m --milestone", "-p --project", "--recover", "-r --reviewer", "-T --template",
                "-t --title"],
        booleans=["-d --draft", "--dry-run", "-e --editor", "-f --fill", "--fill-first", "--fill-verbose",
                  "--no-maintainer-edit", "-w --web"],
        selectors=(0, 0), refused=["--head"]),
    ("pr", "edit"): Spec(
        values=["--add-assignee", "--add-label", "--add-project", "--add-reviewer", "--attach", "-B --base",
                "-b --body", "-F --body-file", "-m --milestone", "--remove-assignee", "--remove-label",
                "--remove-project", "--remove-reviewer", "-t --title"],
        booleans=["--remove-milestone"],
        selectors=(0, 1)),
    ("pr", "ready"): Spec(values=[], booleans=["--undo"], selectors=(0, 1)),
    ("pr", "close"): Spec(values=["-c --comment"], booleans=["-d --delete-branch"], selectors=(1, 1),
                          refused=["--delete-branch"]),
    ("pr", "reopen"): Spec(values=["-c --comment"], booleans=[], selectors=(1, 1)),
    ("pr", "comment"): Spec(values=COMMENT_VALUES, booleans=COMMENT_BOOLEANS, selectors=(0, 1),
                            refused=COMMENT_REFUSED),
    ("issue", "create"): Spec(
        values=["-a --assignee", "--attach", "--blocked-by", "--blocking", "-b --body", "-F --body-file",
                "-l --label", "-m --milestone", "--parent", "-p --project", "--recover", "-T --template",
                "-t --title", "--type"],
        booleans=["-e --editor", "-w --web"],
        selectors=(0, 0)),
    # gh issue edit accepts several issues, but more than one asks so that only one item is looked up
    ("issue", "edit"): Spec(
        values=["--add-assignee", "--add-blocked-by", "--add-blocking", "--add-label", "--add-project",
                "--add-sub-issue", "--attach", "-b --body", "-F --body-file", "-m --milestone", "--parent",
                "--remove-assignee", "--remove-blocked-by", "--remove-blocking", "--remove-label",
                "--remove-project", "--remove-sub-issue", "-t --title", "--type"],
        booleans=["--remove-milestone", "--remove-parent", "--remove-type"],
        selectors=(1, 1)),
    ("issue", "close"): Spec(values=["-c --comment", "--duplicate-of", "-r --reason"], booleans=[],
                             selectors=(1, 1)),
    ("issue", "reopen"): Spec(values=["-c --comment"], booleans=[], selectors=(1, 1)),
    ("issue", "comment"): Spec(values=COMMENT_VALUES, booleans=COMMENT_BOOLEANS, selectors=(1, 1),
                               refused=COMMENT_REFUSED),
}


class Invocation:
    """A parsed plain `gh <kind> <subcommand>`: its target selector and --repo, each None when not given, and
    whether it posts a comment (gh <kind> comment, or close / reopen with --comment)."""

    def __init__(self, kind, subcommand, selector, repo, comments):
        self.kind = kind
        self.subcommand = subcommand
        self.selector = selector
        self.repo = repo
        self.comments = comments


def kind_of(decisions):
    """The kind ("pr" / "issue") whose built-in write rule produced every decision, or None."""
    if not decisions:
        return None
    for kind, rule in RULE_KINDS.items():
        if all(d.rule is rule for d in decisions):
            return kind
    return None


def check(command, cwd, kind):
    """Decide whether the ask on a `gh <kind> ...` command can be removed. Returns (exempt, why)."""
    try:
        invocation = parse(command, kind)
        if invocation.subcommand == "create":
            return True, _check_create(invocation, cwd)
        return True, _check_author(invocation, cwd)
    except NotExempt as e:
        return False, str(e)


def parse(command, kind):
    """Parse command as a single plain `gh <kind> <subcommand> ...`. Raises NotExempt otherwise."""
    # Without the heredoc operators, so that `--body-file - <<'EOF'` leaves no stray token. Redirection targets
    # and unquoted heredoc bodies are removed from the line but still expanded by the shell, so they are
    # collected in expanded and checked for $ and backticks too.
    expanded = []
    command, shell_bodies = preprocess(command, keep_heredoc_operators=False, expanded=expanded)
    if shell_bodies:
        raise NotExempt("a heredoc is passed to a shell")
    if any("$" in text or "`" in text for text in [command, *expanded]):
        raise NotExempt("the command contains $ or a backtick")
    # Brace expansion and globs can turn one word into several arguments, which the parser would not see
    if _has_unquoted(command, "{*?["):
        raise NotExempt("the command contains an unquoted {, *, ? or [")
    try:
        segments = list(split_segments(command))
    except ValueError:
        raise NotExempt("the command could not be parsed")
    if len(segments) != 1:
        raise NotExempt("only a single gh command is exempted")
    seg = segments[0]
    if len(seg) < 3 or seg[0] != "gh" or seg[1] != kind:
        raise NotExempt(f"only a plain `gh {kind} <subcommand>` is exempted")
    spec = SUBCOMMANDS.get((kind, seg[2]))
    if spec is None:
        raise NotExempt(f"gh {kind} {seg[2]} is never exempted")

    selectors = []
    repo = None
    comments = seg[2] == "comment"
    rest = seg[3:]
    i = 0
    while i < len(rest):
        tok = rest[i]
        i += 1
        if not tok.startswith("-"):
            selectors.append(tok)
            continue
        name, eq, value = tok.partition("=")
        if tok == "--" or tok == "-" or (not tok.startswith("--") and (len(tok) != 2 or eq)):
            raise NotExempt(f"cannot read the argument {tok} (short flags must stand alone)")
        if name in spec.values:
            long = spec.values[name]
            if not eq:
                if i >= len(rest):
                    raise NotExempt(f"{name} has no value")
                value = rest[i]
                i += 1
        elif name in spec.booleans:
            long = spec.booleans[name]
            if eq and value not in ("true", "false"):
                raise NotExempt(f"cannot read the value of {tok}")
            value = value if eq else "true"
        else:
            raise NotExempt(f"flag not known for gh {kind} {seg[2]}: {name}")
        if long in spec.refused and not (long in spec.booleans.values() and value == "false"):
            raise NotExempt(f"gh {kind} {seg[2]} with {name} is never exempted")
        if long == "--repo":
            if repo is not None:
                raise NotExempt("--repo is given more than once")
            repo = value
        elif long == "--comment":
            comments = True
    low, high = spec.selectors
    if not low <= len(selectors) <= high:
        raise NotExempt(f"gh {kind} {seg[2]} needs {_count(low, high)} {NOUN[kind]} to be exempted")
    return Invocation(kind, seg[2], selectors[0] if selectors else None, repo, comments)


def _has_unquoted(command, chars):
    """Whether any of chars appears in command outside quotes and not escaped with a backslash."""
    quote = None
    i = 0
    while i < len(command):
        c = command[i]
        if c == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            if c == quote:
                quote = None
        elif c in "'\"":
            quote = c
        elif c in chars:
            return True
        i += 1
    return False


def _count(low, high):
    if low == high:
        return "no" if high == 0 else "exactly one"
    return f"at most {high}"


def _check_create(invocation, cwd):
    if os.environ.get("GH_REPO"):
        raise NotExempt("GH_REPO is set, so gh may create it in another repository")
    if invocation.kind == "pr":
        try:
            revisions = git_push.git(["rev-parse", "HEAD", "@{upstream}",
                                      "--symbolic-full-name", "HEAD", "@{upstream}"], cwd)
        except Decision as d:
            raise NotExempt(d.reason)
        lines = revisions.split() if revisions else []
        if len(lines) != 4:
            raise NotExempt("the current branch has no upstream, so gh pr create may push it")
        head, upstream, head_ref, upstream_ref = lines
        # The upstream must be the same branch on a remote; a local upstream or another branch proves no push.
        # branch.<name>.merge names the remote branch exactly, which the tracking ref's path alone does not
        # (refs/remotes/origin/other/feat could be origin's other/feat or a remote named origin/other).
        merge = None
        if head_ref.startswith("refs/heads/") and upstream_ref.startswith("refs/remotes/"):
            try:
                merge = git_push.git(["config", f"branch.{head_ref[len('refs/heads/'):]}.merge"], cwd)
            except Decision as d:
                raise NotExempt(d.reason)
        if merge != head_ref:
            raise NotExempt(f"the upstream {upstream_ref} is not the current branch on a remote, "
                            "so gh pr create may push it")
        if head != upstream:
            raise NotExempt("the current branch differs from its upstream, so gh pr create may push it")
    if invocation.repo is not None:
        _check_repo(invocation.repo, cwd)
    return f"creating {A_NOUN[invocation.kind]} in the current repository"


def _check_repo(repo, cwd):
    """Raise NotExempt unless --repo names the repository gh uses without it."""
    if not CREATE_REPO.fullmatch(repo):
        raise NotExempt("--repo must name a github.com repository as OWNER/REPO, github.com/OWNER/REPO, "
                        f"an https://github.com/ URL or git@github.com:OWNER/REPO: {repo!r}")
    deadline = time.monotonic() + GH_BUDGET
    # gh resolves both: without an argument it picks the default repository, and with one it reads the value
    with ThreadPoolExecutor(max_workers=2) as pool:
        current = pool.submit(_gh, "gh repo view", CURRENT_REPO_VIEW, cwd, deadline)
        target = pool.submit(_gh, "gh repo view", ["repo", "view", repo, "--json", "url"], cwd, deadline)
    current_url = _current_repo_url(current.result())
    target_url = _repo_url(target.result())
    if not GITHUB_REPO_URL.fullmatch(target_url):
        raise NotExempt(f"--repo names {target_url}, which is not on github.com")
    if target_url.lower() != current_url.lower():
        raise NotExempt(f"--repo names {target_url}, not the current repository {current_url}")


def _current_repo_url(output):
    """The github.com URL in the output of CURRENT_REPO_VIEW. Raises NotExempt otherwise."""
    url = _repo_url(output)
    if not GITHUB_REPO_URL.fullmatch(url):
        raise NotExempt("the current repository is not on github.com")
    return url


def _repo_url(output):
    try:
        url = json.loads(output)["url"]
    except (ValueError, KeyError, TypeError):
        url = None
    if not isinstance(url, str):
        raise NotExempt("cannot read the repository from gh repo view")
    return url


def _check_author(invocation, cwd):
    kind, selector, repo = invocation.kind, invocation.selector, invocation.repo
    # gh reads a selector as a URL when its scheme is http or https; anything else is a number or branch
    if selector and ("://" in selector or URL_SCHEME.match(selector)) and not GITHUB_URL[kind].match(selector):
        raise NotExempt(f"only github.com {NOUN[kind]} URLs are looked up: {selector}")
    if repo is not None and not GITHUB_REPO.match(repo):
        raise NotExempt(f"only github.com repositories are looked up: {repo}")
    deadline = time.monotonic() + GH_BUDGET
    view = [kind, "view", *([selector] if selector else []), *(["--repo", repo] if repo else []),
            "--json", "author,url"]
    # The lookups do not depend on each other, so they run at the same time. A comment also needs the current
    # repository, because comments are exempted there only.
    with ThreadPoolExecutor(max_workers=3) as pool:
        viewed = pool.submit(_gh, f"gh {kind} view", view, cwd, deadline)
        signed_in = pool.submit(_gh, "gh api user", ["api", "--hostname", "github.com", "user", "--jq", ".login"],
                                cwd, deadline)
        current = (pool.submit(_gh, "gh repo view", CURRENT_REPO_VIEW, cwd, deadline)
                   if invocation.comments else None)
    try:
        data = json.loads(viewed.result())
        author = data["author"]["login"]
        url = data["url"]
    except (ValueError, KeyError, TypeError):
        raise NotExempt(f"cannot read the author from gh {kind} view")
    if not isinstance(author, str) or not isinstance(url, str) or not url.startswith("https://github.com/"):
        raise NotExempt(f"the {NOUN[kind]} is not on github.com")
    login = signed_in.result().strip()
    if not login:
        raise NotExempt("cannot read the signed-in github.com user")
    if author.lower() != login.lower():
        raise NotExempt(f"the {NOUN[kind]} was opened by {author}, not by {login}")
    if not invocation.comments:
        return f"editing your own {NOUN[kind]}"
    current_url = _current_repo_url(current.result())
    item_repo = url.rsplit("/", 2)[0]
    if item_repo.lower() != current_url.lower():
        raise NotExempt(f"the {NOUN[kind]} is in {item_repo}, not the current repository {current_url}")
    return f"commenting on your own {NOUN[kind]} in the current repository"


def _gh(label, args, cwd, deadline):
    """Run gh within the lookup budget and return its output. Raises NotExempt, naming label, when it fails."""
    timeout = min(GH_CALL_TIMEOUT, deadline - time.monotonic())
    if timeout <= 0:
        raise NotExempt(TOO_SLOW)
    if cwd is not None and not os.path.isdir(cwd):
        raise NotExempt(f"the working directory does not exist: {cwd}")
    try:
        returncode, out, err = run_gh(args, cwd, timeout)
    except subprocess.TimeoutExpired:
        raise NotExempt(TOO_SLOW)
    except OSError:
        raise NotExempt("cannot run gh")
    if returncode != 0:
        detail = (err or "").strip().splitlines()
        raise NotExempt(f"{label} failed" + (f": {detail[0]}" if detail else ""))
    return out


def run_gh(args, cwd, timeout):
    """Run gh non-interactively and return (returncode, stdout, stderr). Tests replace this function.

    stdin is closed, and on timeout gh is killed together with its children before TimeoutExpired is raised.
    """
    env = {k: v for k, v in os.environ.items() if k not in GH_ENV_REMOVED}
    env.update(GH_ENV)
    proc = subprocess.Popen(["gh", *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        # A descendant that left the process group may still hold the pipes; never wait for it past the hook timeout
        try:
            proc.communicate(timeout=1)
        except subprocess.TimeoutExpired:
            proc.stdout.close()
            proc.stderr.close()
        raise
    return proc.returncode, out, err
