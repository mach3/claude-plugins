"""Load userConfig (CLAUDE_PLUGIN_OPTION_*)."""
import json
import os
import re

from .catalog import RULES
from .rules import Rule

PREFIX = "CLAUDE_PLUGIN_OPTION_"


class ConfigError(Exception):
    pass


class Config:
    def __init__(self, protected=(), disabled=(), rules=None):
        self.protected = set(protected)
        self.disabled = set(disabled)
        self.rules = [r for r in (RULES if rules is None else rules) if r.category not in self.disabled]


def _items(value):
    return [s for s in re.split(r"[,\s]+", value or "") if s]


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
    return Config(
        protected=_items(env.get(PREFIX + "PROTECTED_BRANCHES")),
        disabled=_items(env.get(PREFIX + "DISABLED_CATEGORIES")),
        rules=rules,
    )
