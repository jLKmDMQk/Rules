"""Telegram global and per-DC regional IP provider (formerly Scripts/Others/telegram-ip.py)."""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TypeVar

from rules_builder.core.http import HttpClient
from rules_builder.core.ip import IPNetwork, collapse_networks, subtract_networks
from rules_builder.core.mihomo import MrsCompiler
from rules_builder.emitters.ip import write_standard_ip_bundle

# Telegram 官方公布的 CIDR 列表
TELEGRAM_CIDR_URL = "https://core.telegram.org/resources/cidr.txt"

# RIPEstat BGP 实时宣告前缀接口，用于按官方 ASN 精确区分各 DC 所在区域
RIPESTAT_ANNOUNCED_PREFIXES_URL = (
    "https://stat.ripe.net/data/announced-prefixes/data.json"
    "?resource=AS{asn}&sourceapp=jLKmDMQk-Rules"
)

# Telegram 5 个官方 ASN 与实际物理区域/DC 映射（经 PeeringDB、BGP 路由与实测节点验证）：
# 当不同 ASN 宣告相同前缀长度时，按下方顺序优先归属更细分的区域 ASN（最后回退至欧洲主网 AS62041）。
TELEGRAM_REGIONS: tuple[tuple[str, int, str], ...] = (
    ("sg", 62014, "SG / Singapore (DC5, APAC)"),
    ("us", 59930, "US / Miami (DC1 & DC3, NA)"),
    ("in", 44907, "IN / Mumbai (India CDN)"),
    ("fi", 211157, "FI / Helsinki (Finland / EU Edge)"),
    ("nl", 62041, "NL / Amsterdam (DC2 & DC4, EUR)"),
)

NetT = TypeVar("NetT", ipaddress.IPv4Network, ipaddress.IPv6Network)


def parse_network(cidr: str, label: str) -> IPNetwork:
    network = ipaddress.ip_network(cidr.strip(), strict=False)
    if not network.is_global:
        raise ValueError(f"{label} 包含无效公网 CIDR：{cidr}")
    if network.version == 4 and network.prefixlen < 16:
        raise ValueError(f"{label} 包含异常宽泛的 IPv4 CIDR：{cidr}")
    if network.version == 6 and network.prefixlen < 29:
        raise ValueError(f"{label} 包含异常宽泛的 IPv6 CIDR：{cidr}")
    return network


def fetch_official_cidrs(
    http: HttpClient,
) -> tuple[list[ipaddress.IPv4Network], list[ipaddress.IPv6Network]]:
    text = http.fetch_text(TELEGRAM_CIDR_URL)
    v4_networks: list[ipaddress.IPv4Network] = []
    v6_networks: list[ipaddress.IPv6Network] = []
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        network = parse_network(line, "Telegram 官方 cidr.txt")
        if isinstance(network, ipaddress.IPv4Network):
            v4_networks.append(network)
        else:
            v6_networks.append(network)

    if not v4_networks or not v6_networks:
        raise ValueError(
            f"Telegram 官方 cidr.txt 缺少完整的 IPv4/IPv6 前缀："
            f"IPv4={len(v4_networks)}，IPv6={len(v6_networks)}"
        )
    print(f"Telegram 官方 cidr.txt：{len(v4_networks)} v4 / {len(v6_networks)} v6", flush=True)
    return v4_networks, v6_networks


def fetch_asn_prefixes(
    http: HttpClient, asn: int, region_label: str
) -> tuple[list[ipaddress.IPv4Network], list[ipaddress.IPv6Network]]:
    data = http.fetch_json(RIPESTAT_ANNOUNCED_PREFIXES_URL.format(asn=asn))
    if not isinstance(data, dict) or data.get("status") != "ok":
        raise ValueError(f"RIPEstat 查询 AS{asn} 返回异常：{data}")
    raw_prefixes = data.get("data", {}).get("prefixes")
    if not isinstance(raw_prefixes, list) or not raw_prefixes:
        raise ValueError(f"RIPEstat 查询 AS{asn} 未返回宣告前缀")

    v4_networks: list[ipaddress.IPv4Network] = []
    v6_networks: list[ipaddress.IPv6Network] = []
    for item in raw_prefixes:
        prefix = item.get("prefix") if isinstance(item, dict) else None
        if not prefix:
            continue
        network = parse_network(prefix, f"AS{asn} ({region_label})")
        if isinstance(network, ipaddress.IPv4Network):
            v4_networks.append(network)
        else:
            v6_networks.append(network)

    if not v4_networks or not v6_networks:
        raise ValueError(
            f"AS{asn} ({region_label}) 缺少完整的 IPv4/IPv6 宣告："
            f"IPv4={len(v4_networks)}，IPv6={len(v6_networks)}"
        )
    return v4_networks, v6_networks


def partition_by_lpm(
    raw_by_region: dict[str, list[NetT]],
    official_networks: list[NetT],
    version: int,
) -> dict[str, list[NetT]]:
    """按 BGP 最长前缀匹配（LPM）将 5 个官方 ASN 的网段无重叠划分到各区域，并对齐官方 cidr.txt。"""
    region_order = [region for region, _, _ in TELEGRAM_REGIONS]
    region_rank = {region: idx for idx, region in enumerate(region_order)}

    announcements: list[tuple[NetT, str]] = []
    for region in region_order:
        for net in set(raw_by_region[region]):
            announcements.append((net, region))

    announcements.sort(
        key=lambda item: (-item[0].prefixlen, region_rank[item[1]], int(item[0].network_address))
    )

    claimed: list[NetT] = []
    assigned: dict[str, list[NetT]] = {region: [] for region in region_order}
    for net, region in announcements:
        remainder = subtract_networks([net], claimed)
        if not remainder:
            continue
        assigned[region].extend(remainder)
        claimed.extend(remainder)

    for region in region_order:
        assigned[region] = collapse_networks(assigned[region])

    # 对齐官方 cidr.txt：若某个官方父网段仅包含单一区域 ASN 的已宣告子前缀，
    # 则将其未宣告余量一并归入该区域，确保区域集合并集完整覆盖官方 cidr.txt。
    all_claimed: list[NetT] = [net for nets in assigned.values() for net in nets]
    for official_net in collapse_networks(official_networks):
        uncovered = subtract_networks([official_net], all_claimed)
        if not uncovered:
            continue
        overlapping_regions = [
            region
            for region in region_order
            if any(net.overlaps(official_net) for net in assigned[region])
        ]
        if len(overlapping_regions) == 1:
            owner = overlapping_regions[0]
            assigned[owner] = collapse_networks(assigned[owner] + uncovered)
            all_claimed.extend(uncovered)
        else:
            print(
                f"警告：IPv{version} 官方网段 {official_net} 存在未唯一归属余量 "
                f"{[str(n) for n in uncovered]}（重叠区域：{overlapping_regions}），仅保留在全量 telegram-ip 中",
                flush=True,
            )

    # 严格校验：任意两个区域之间不得存在任何 IP 重叠
    for i, r1 in enumerate(region_order):
        for r2 in region_order[i + 1 :]:
            for n1 in assigned[r1]:
                for n2 in assigned[r2]:
                    if n1.overlaps(n2):
                        raise ValueError(
                            f"区域 IPv{version} 划分存在重叠：{r1}({n1}) 与 {r2}({n2})"
                        )

    return assigned


def collect_telegram_networks(
    http: HttpClient,
) -> tuple[
    tuple[list[ipaddress.IPv4Network], list[ipaddress.IPv6Network]],
    dict[str, list[ipaddress.IPv4Network]],
    dict[str, list[ipaddress.IPv6Network]],
]:
    official_v4, official_v6 = fetch_official_cidrs(http)

    raw_v4: dict[str, list[ipaddress.IPv4Network]] = {}
    raw_v6: dict[str, list[ipaddress.IPv6Network]] = {}
    with ThreadPoolExecutor(max_workers=len(TELEGRAM_REGIONS)) as executor:
        futures = {
            region: executor.submit(fetch_asn_prefixes, http, asn, desc)
            for region, asn, desc in TELEGRAM_REGIONS
        }
        for region, future in futures.items():
            v4_nets, v6_nets = future.result()
            raw_v4[region] = v4_nets
            raw_v6[region] = v6_nets

    regional_v4 = partition_by_lpm(raw_v4, official_v4, version=4)
    regional_v6 = partition_by_lpm(raw_v6, official_v6, version=6)

    for region, asn, _ in TELEGRAM_REGIONS:
        if not regional_v4[region] or not regional_v6[region]:
            raise ValueError(
                f"区域 {region} (AS{asn}) 划分后缺少完整 IPv4/IPv6："
                f"v4={len(regional_v4[region])}，v6={len(regional_v6[region])}"
            )

    all_v4 = collapse_networks(
        official_v4 + [n for nets in regional_v4.values() for n in nets]
    )
    all_v6 = collapse_networks(
        official_v6 + [n for nets in regional_v6.values() for n in nets]
    )

    if subtract_networks(official_v4, all_v4):
        raise ValueError("全量 telegram-ip 未完整覆盖官方 IPv4 CIDR")
    if subtract_networks(official_v6, all_v6):
        raise ValueError("全量 telegram-ip 未完整覆盖官方 IPv6 CIDR")

    return (all_v4, all_v6), regional_v4, regional_v6


def run(
    http: HttpClient,
    output_dir: Path,
    *,
    mrs_compiler: MrsCompiler | None = None,
    repo_dirs: Mapping[str, Path] | None = None,
) -> None:
    del repo_dirs
    (all_v4, all_v6), regional_v4, regional_v6 = collect_telegram_networks(http)
    all_asns = tuple(asn for _, asn, _ in TELEGRAM_REGIONS)

    write_standard_ip_bundle(
        output_dir,
        "telegram-ip",
        [*all_v4, *all_v6],
        group="telegram",
        asns=all_asns,
        mrs_compiler=mrs_compiler,
    )
    for region, asn, _ in sorted(TELEGRAM_REGIONS, key=lambda item: item[0]):
        write_standard_ip_bundle(
            output_dir,
            f"telegram-{region}-ip",
            [*regional_v4[region], *regional_v6[region]],
            group="telegram",
            asns=(asn,),
            mrs_compiler=mrs_compiler,
        )
