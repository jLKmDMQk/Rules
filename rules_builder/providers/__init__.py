"""Dynamic rule and IP data providers."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from rules_builder.core.http import HttpClient
from rules_builder.providers import (
    ai_ip,
    apns_ip,
    cloudflare_ip,
    github_ip,
    google_ip,
    iana_lan_zones,
    lan_ip,
    sharepoint,
    telegram_ip,
)

IpProviderFunc = Callable[[HttpClient, Path], None]
RuleSourceProviderFunc = Callable[[HttpClient], list[str]]

# Named provider jobs executed in Phase 1 (concurrently).
IP_PROVIDERS: dict[str, IpProviderFunc] = {
    "ai-ip": ai_ip.run,
    "apns-ip": apns_ip.run,
    "cloudflare-ip": cloudflare_ip.run,
    "google-ip": google_ip.run,
    "lan-ip": lan_ip.run,
    "telegram-ip": telegram_ip.run,
    "github-ip": github_ip.run,
    "sharepoint": sharepoint.run,
}

# Dynamic in-memory rule-set sources referenced via `provider:<name>` in sites.toml.
RULE_SOURCE_PROVIDERS: dict[str, RuleSourceProviderFunc] = {
    "iana-lan-zones": iana_lan_zones.fetch_rules,
}
