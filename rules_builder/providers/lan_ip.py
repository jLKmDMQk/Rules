"""IANA Special-Purpose LAN IP provider (formerly Scripts/Others/lan-ip.py)."""

from __future__ import annotations

import csv
import io
import ipaddress
import re
from collections.abc import Mapping
from pathlib import Path
from typing import TypeVar

from rules_builder.core.http import HttpClient
from rules_builder.core.ip import collapse_networks
from rules_builder.core.mihomo import MrsCompiler
from rules_builder.emitters.ip import write_standard_ip_bundle

# IANA 官方 Special-Purpose Address Registries（权威数据源）
IANA_IPV4_SPECIAL_URL = (
    "https://www.iana.org/assignments/iana-ipv4-special-registry/"
    "iana-ipv4-special-registry-1.csv"
)
IANA_IPV6_SPECIAL_URL = (
    "https://www.iana.org/assignments/iana-ipv6-special-registry/"
    "iana-ipv6-special-registry-1.csv"
)

# IANA Multicast 位于独立注册表，且部分已弃用/站点本地网段不再列于 Special-Purpose CSV
SUPPLEMENTAL_IPV4 = (
    ipaddress.IPv4Network("192.88.99.0/24"),  # RFC 7526 Deprecated 6to4 Relay Anycast
    ipaddress.IPv4Network("224.0.0.0/4"),  # RFC 5771 IPv4 Multicast (mDNS/SSDP/IGMP)
)
SUPPLEMENTAL_IPV6 = (
    ipaddress.IPv6Network("fec0::/10"),  # RFC 3879 Deprecated Site-Local Unicast
    ipaddress.IPv6Network("ff00::/8"),  # RFC 4291 IPv6 Multicast (mDNS/NDP/DHCPv6)
)

# 显式排除网段：Fake-IP 地址池 (198.18.0.0/15)、IPv4-mapped (::ffff:0:0/96)、Well-Known NAT64 (64:ff9b::/96)
EXCLUDED_IPV4 = (ipaddress.IPv4Network("198.18.0.0/15"),)
EXCLUDED_IPV6 = (
    ipaddress.IPv6Network("::ffff:0:0/96"),
    ipaddress.IPv6Network("64:ff9b::/96"),
)

# 校验用的必含核心私有/保留地址与禁含公网/Fake-IP 地址
REQUIRED_IPV4_SAMPLES = (
    "0.0.0.1",
    "10.0.0.1",
    "100.64.0.1",
    "127.0.0.1",
    "169.254.169.254",
    "172.16.0.1",
    "192.0.0.1",
    "192.0.2.1",
    "192.168.1.1",
    "198.51.100.1",
    "203.0.113.1",
    "224.0.0.251",
    "255.255.255.255",
)
FORBIDDEN_IPV4_SAMPLES = (
    "1.1.1.1",
    "8.8.8.8",
    "192.31.196.1",
    "192.52.193.1",
    "192.175.48.1",
    "198.18.0.1",
    "198.19.255.254",
)
REQUIRED_IPV6_SAMPLES = (
    "::",
    "::1",
    "64:ff9b:1::1",
    "100::1",
    "2001:db8::1",
    "3fff::1",
    "fc00::1",
    "fd00::1",
    "fe80::1",
    "fec0::1",
    "ff02::fb",
)
FORBIDDEN_IPV6_SAMPLES = (
    "2606:4700:4700::1111",
    "::ffff:8.8.8.8",
    "64:ff9b::8.8.8.8",
    "2001::1",
    "2001:3::1",
    "2001:4:112::1",
    "2001:20::1",
    "2620:4f:8000::1",
)

FOOTNOTE_RE = re.compile(r"\s*\[\d+\]")
NetT = TypeVar("NetT", ipaddress.IPv4Network, ipaddress.IPv6Network)


def parse_iana_special_registry(
    csv_text: str,
    net_cls: type[NetT],
    *,
    skip_parents_with_global_children: bool,
) -> list[NetT]:
    false_nets: list[NetT] = []
    non_false_nets: list[NetT] = []

    for row in csv.DictReader(io.StringIO(csv_text)):
        raw_block = FOOTNOTE_RE.sub("", row.get("Address Block", "")).strip()
        if not raw_block:
            continue
        glob = FOOTNOTE_RE.sub("", row.get("Globally Reachable", "")).strip().lower()
        for token in raw_block.split(","):
            cidr = token.strip()
            if not cidr:
                continue
            net = net_cls(cidr, strict=False)
            if glob == "false":
                false_nets.append(net)
            elif glob in ("true", "n/a"):
                non_false_nets.append(net)

    selected: list[NetT] = []
    for net in false_nets:
        if skip_parents_with_global_children and any(
            child.subnet_of(net) and child != net for child in non_false_nets
        ):
            # 跳过内含公网可达子网的父分配块（例如 IPv6 的 2001::/23 内含 Teredo/AMT/ORCHIDv2）
            continue
        selected.append(net)
    return selected


def collect_lan_networks(
    http: HttpClient,
) -> tuple[list[ipaddress.IPv4Network], list[ipaddress.IPv6Network]]:
    v4_csv = http.fetch_text(IANA_IPV4_SPECIAL_URL)
    v6_csv = http.fetch_text(IANA_IPV6_SPECIAL_URL)

    # IPv4 保留 192.0.0.0/24 整体（与 Surge 内置 LAN 一致）
    raw_v4 = parse_iana_special_registry(
        v4_csv, ipaddress.IPv4Network, skip_parents_with_global_children=False
    )
    raw_v6 = parse_iana_special_registry(
        v6_csv, ipaddress.IPv6Network, skip_parents_with_global_children=True
    )

    v4_filtered = [
        net
        for net in (raw_v4 + list(SUPPLEMENTAL_IPV4))
        if not any(net.overlaps(excl) for excl in EXCLUDED_IPV4)
    ]
    v6_filtered = [
        net
        for net in (raw_v6 + list(SUPPLEMENTAL_IPV6))
        if not any(net.overlaps(excl) for excl in EXCLUDED_IPV6)
    ]

    v4_collapsed = collapse_networks(v4_filtered)
    v6_collapsed = collapse_networks(v6_filtered)

    for sample in REQUIRED_IPV4_SAMPLES:
        addr = ipaddress.IPv4Address(sample)
        if not any(addr in net for net in v4_collapsed):
            raise ValueError(f"LAN IPv4 缺少必须覆盖的私有/保留地址：{sample}")
    for sample in FORBIDDEN_IPV4_SAMPLES:
        addr = ipaddress.IPv4Address(sample)
        if any(addr in net for net in v4_collapsed):
            raise ValueError(f"LAN IPv4 误包含公网或 Fake-IP 地址：{sample}")

    for sample in REQUIRED_IPV6_SAMPLES:
        addr = ipaddress.IPv6Address(sample)
        if not any(addr in net for net in v6_collapsed):
            raise ValueError(f"LAN IPv6 缺少必须覆盖的私有/保留地址：{sample}")
    for sample in FORBIDDEN_IPV6_SAMPLES:
        addr = ipaddress.IPv6Address(sample)
        if any(addr in net for net in v6_collapsed):
            raise ValueError(f"LAN IPv6 误包含公网或映射地址：{sample}")

    print(f"IANA LAN 网段：{len(v4_collapsed)} v4 / {len(v6_collapsed)} v6", flush=True)
    return v4_collapsed, v6_collapsed


def run(
    http: HttpClient,
    output_dir: Path,
    *,
    mrs_compiler: MrsCompiler | None = None,
    repo_dirs: Mapping[str, Path] | None = None,
) -> None:
    del repo_dirs
    v4_nets, v6_nets = collect_lan_networks(http)
    write_standard_ip_bundle(
        output_dir,
        "lan-ip",
        [*v4_nets, *v6_nets],
        group="lan",
        mrs_compiler=mrs_compiler,
    )
