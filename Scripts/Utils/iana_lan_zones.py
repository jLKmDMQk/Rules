#!/usr/bin/env python3
"""Fetch official IANA Locally-Served DNS Zones (RFC 6303 / 7793 / 8375 / 9462 / 9665)."""

import argparse
import csv
import io
import re
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

IANA_LOCALLY_SERVED_URLS = (
    "https://www.iana.org/assignments/locally-served-dns-zones/ipv4.csv",
    "https://www.iana.org/assignments/locally-served-dns-zones/ipv6.csv",
    "https://www.iana.org/assignments/locally-served-dns-zones/transport-independent.csv",
)

RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}
VALID_ARPA_ZONE_RE = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.arpa$")


def fetch_text(url):
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=30) as response:
                return response.read().decode("utf-8")
        except HTTPError as error:
            if error.code not in RETRYABLE_HTTP_CODES or attempt == 2:
                raise
            sleep(2 ** (attempt + 1))
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
            sleep(2 ** (attempt + 1))
    raise RuntimeError(f"无法获取数据：{url}")


def collect_zones():
    zones = set()
    for url in IANA_LOCALLY_SERVED_URLS:
        text = fetch_text(url)
        for row in csv.DictReader(io.StringIO(text)):
            raw = (row.get("Zone") or "").strip().rstrip(".").lower()
            if not raw:
                continue
            if not VALID_ARPA_ZONE_RE.fullmatch(raw):
                raise ValueError(f"IANA 本地服务区域包含异常域名：{raw}（来源：{url}）")
            zones.add(raw)

    required = {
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
    missing = required - zones
    if missing:
        raise ValueError(f"IANA 本地服务区域解析不完整，缺少：{sorted(missing)}")
    if len(zones) < 95:
        raise ValueError(f"IANA 本地服务区域数量异常：{len(zones)}")

    return sorted(zones)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", help="output file path (default: stdout)")
    args = parser.parse_args()

    lines = [f"DOMAIN-SUFFIX,{zone}" for zone in collect_zones()]
    content = "\n".join(lines) + "\n"
    if args.output:
        Path(args.output).write_text(content, encoding="utf-8")
    else:
        print(content, end="")


if __name__ == "__main__":
    main()
