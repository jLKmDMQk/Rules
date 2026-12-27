"""Dynamic rule and IP data providers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Protocol

from rules_builder.core.http import HttpClient
from rules_builder.core.mihomo import MrsCompiler
from rules_builder.providers import (
    ai_ip,
    apns_ip,
    cloudflare_ip,
    github_ip,
    google_ip,
    iana_lan_zones,
    lan_ip,
    meta_ip,
    sharepoint,
    telegram_ip,
)


class IpProviderFunc(Protocol):
    def __call__(
        self,
        http: HttpClient,
        output_dir: Path,
        *,
        mrs_compiler: MrsCompiler | None = None,
        repo_dirs: Mapping[str, Path] | None = None,
    ) -> None: ...


RuleSourceProviderFunc = Callable[[HttpClient], list[str]]

# Named provider jobs executed in Phase 1 (concurrently).
IP_PROVIDERS: dict[str, IpProviderFunc] = {
    "ai-ip": ai_ip.run,
    "apns-ip": apns_ip.run,
    "cloudflare-ip": cloudflare_ip.run,
    "google-ip": google_ip.run,
    "lan-ip": lan_ip.run,
    "meta-ip": meta_ip.run,
    "telegram-ip": telegram_ip.run,
    "github-ip": github_ip.run,
    "sharepoint": sharepoint.run,
}

# IP providers that compile Clash/Mihomo .mrs artifacts.
MRS_IP_PROVIDERS: frozenset[str] = frozenset(
    {"ai-ip", "apns-ip", "cloudflare-ip", "google-ip", "lan-ip", "meta-ip", "telegram-ip"}
)

# Upstream dependency repositories required by specific dynamic IP providers.
PROVIDER_REQUIRED_REPOS: dict[str, tuple[str, ...]] = {
    "ai-ip": ("botocore",),
}

# Dynamic in-memory rule-set sources referenced via `provider:<name>` in sites.toml.
RULE_SOURCE_PROVIDERS: dict[str, RuleSourceProviderFunc] = {
    "iana-lan-zones": iana_lan_zones.fetch_rules,
}
