"""Official IANA Locally-Served DNS Zones provider (formerly Scripts/Utils/iana_lan_zones.py)."""

from __future__ import annotations

import csv
import io
import re

from rules_builder.core.http import HttpClient

IANA_LOCALLY_SERVED_URLS = (
    "https://www.iana.org/assignments/locally-served-dns-zones/ipv4.csv",
    "https://www.iana.org/assignments/locally-served-dns-zones/ipv6.csv",
    "https://www.iana.org/assignments/locally-served-dns-zones/transport-independent.csv",
)

VALID_ARPA_ZONE_RE = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.arpa$")

REQUIRED_ZONES = frozenset(
    {
        "0.in-addr.arpa",
        "10.in-addr.arpa",
        "127.in-addr.arpa",
        "168.192.in-addr.arpa",
        "64.100.in-addr.arpa",
        "0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.ip6.arpa",
        "1.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.ip6.arpa",
        "d.f.ip6.arpa",
        "home.arpa",
        "resolver.arpa",
        "service.arpa",
    }
)


def collect_zones(http: HttpClient) -> list[str]:
    zones: set[str] = set()
    for url in IANA_LOCALLY_SERVED_URLS:
        text = http.fetch_text(url)
        for row in csv.DictReader(io.StringIO(text)):
            raw = (row.get("Zone") or "").strip().rstrip(".").lower()
            if not raw:
                continue
            if not VALID_ARPA_ZONE_RE.fullmatch(raw):
                raise ValueError(f"IANA 本地服务区域包含异常域名：{raw}（来源：{url}）")
            zones.add(raw)

    missing = REQUIRED_ZONES - zones
    if missing:
        raise ValueError(f"IANA 本地服务区域解析不完整，缺少：{sorted(missing)}")
    if len(zones) < 95:
        raise ValueError(f"IANA 本地服务区域数量异常：{len(zones)}")

    return sorted(zones)


def fetch_rules(http: HttpClient) -> list[str]:
    """Return Surge DOMAIN-SUFFIX rules for all official IANA locally-served DNS zones."""
    return [f"DOMAIN-SUFFIX,{zone}" for zone in collect_zones(http)]
