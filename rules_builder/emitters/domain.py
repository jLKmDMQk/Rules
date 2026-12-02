"""Domain and ruleset format emitters (Surge, Clash/Mihomo, plain list)."""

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


def render_clash_domain(
    domains: Sequence[str], suffixes: Sequence[str]
) -> str:
    """Render Clash/Mihomo domain rule-provider YAML (`behavior: domain`)."""
    lines = [
        "# rule-provider 使用 behavior: domain\n",
        "payload:\n",
    ]
    lines.extend(f'  - "{d}"\n' for d in domains)
    lines.extend(f'  - "+.{s}"\n' for s in suffixes)
    return "".join(lines)


def render_clash_ruleset(rules: Sequence[SurgeRule]) -> str:
    """Render Clash/Mihomo classical rule-provider YAML (`behavior: classical`)."""
    lines = [
        "# rule-provider 使用 behavior: classical\n",
        "payload:\n",
    ]
    lines.extend(
        f"  - {json.dumps(rule.format(), ensure_ascii=False)}\n" for rule in rules
    )
    return "".join(lines)
