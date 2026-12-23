"""Load userConfig (CLAUDE_PLUGIN_OPTION_*)."""
import json
import os
import re

from .catalog import RULES
from .rules import Rule

PREFIX = "CLAUDE_PLUGIN_OPTION_"
TRUE_VALUES = {"true", "1", "yes", "on"}
FALSE_VALUES = {"", "false", "0", "no", "off"}


class ConfigError(Exception):
    pass


class Config:
    """trust_own_issues_and_prs: whether the option is on.
    trust_own_issues_and_prs_unrecognized: the raw value when it was neither on nor off (the option is then off).
    """

    def __init__(self, protected=(), disabled=(), rules=None, trust_own_issues_and_prs=False,
                 trust_own_issues_and_prs_unrecognized=None, sandbox_commands=()):
        self.protected = set(protected)
        self.disabled = set(disabled)
        self.rules = [r for r in (RULES if rules is None else rules) if r.category not in self.disabled]
        self.trust_own_issues_and_prs = trust_own_issues_and_prs
        self.trust_own_issues_and_prs_unrecognized = trust_own_issues_and_prs_unrecognized
        self.sandbox_commands = set(sandbox_commands)


def _items(value):
    return [s for s in re.split(r"[,\s]+", value or "") if s]


def _boolean(raw):
    """Read a boolean option. Returns (on, the raw value when it is not recognized)."""
    value = (raw or "").strip().lower()
    if value in TRUE_VALUES:
        return True, None
    if value in FALSE_VALUES:
        return False, None
    return False, raw


def load_rules_file(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise ConfigError(f"cannot read the extra rules file: {path}: {e}")
    if not isinstance(data, list):
        raise ConfigError(f"the extra rules file must be an array of rules: {path}")
    rules = []
    for i, item in enumerate(data):
        try:
            rules.append(Rule.from_dict(item))
        except ValueError as e:
            raise ConfigError(f"rule {i + 1} in the extra rules file is invalid: {e}")
    return rules


def load_config(env=None):
    env = os.environ if env is None else env
    rules = list(RULES)
    extra = (env.get(PREFIX + "EXTRA_RULES") or "").strip()
    if extra:
        rules += load_rules_file(os.path.expanduser(extra))
    trust_own, unrecognized = _boolean(env.get(PREFIX + "TRUST_OWN_ISSUES_AND_PRS"))
    return Config(
        protected=_items(env.get(PREFIX + "PROTECTED_BRANCHES")),
        disabled=_items(env.get(PREFIX + "DISABLED_CATEGORIES")),
        rules=rules,
        trust_own_issues_and_prs=trust_own,
        trust_own_issues_and_prs_unrecognized=unrecognized,
        sandbox_commands=_items(env.get(PREFIX + "SANDBOX_EXCLUDED_COMMANDS")),
    )
