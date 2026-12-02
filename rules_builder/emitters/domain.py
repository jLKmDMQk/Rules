"""Domain and Surge ruleset format emitters."""

from __future__ import annotations

import json
from collections.abc import Sequence

from rules_builder.core.surge_ruleset import SurgeRule


def render_surge_domain_set(
    domains: Sequence[str], suffixes: Sequence[str]
) -> str:
    """Render Surge DOMAIN-SET (exact domains, then '.suffix' entries)."""
    lines = [f"{d}\n" for d in domains]
    lines.extend(f".{s}\n" for s in suffixes)
    return "".join(lines)


def render_common_domain_list(
    domains: Sequence[str], suffixes: Sequence[str]
) -> str:
    """Render plain domain list preserving exact-then-suffix ordering."""
    lines = [f"{d}\n" for d in domains]
    lines.extend(f"{s}\n" for s in suffixes)
    return "".join(lines)


def render_surge_ruleset(rules: Sequence[SurgeRule]) -> str:
    """Render Surge RULE-SET file."""
    return "".join(f"{rule.format()}\n" for rule in rules)


def render_sing_box_domain(
    domains: Sequence[str], suffixes: Sequence[str]
) -> str:
    """Render sing-box v1 JSON rule-set with domain and domain_suffix entries."""
    payload = {
        "version": 1,
        "rules": [
            {"domain": list(domains)},
            {"domain_suffix": list(suffixes)},
        ],
    }
    return json.dumps(payload, indent=2) + "\n"


def render_clash_domain(
    domains: Sequence[str], suffixes: Sequence[str]
) -> str:
    """Render Clash domain rule-provider YAML."""
    lines = ["payload:\n"]
    lines.extend(f'  - "{d}"\n' for d in domains)
    lines.extend(f'  - "+.{s}"\n' for s in suffixes)
    return "".join(lines)
