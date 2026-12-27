"""Apple APNs official & courier IP provider (formerly Scripts/Others/apns-ip.py)."""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rules_builder.core.http import HttpClient
from rules_builder.core.ip import IPNetwork, collapse_networks
from rules_builder.core.mihomo import MrsCompiler
from rules_builder.emitters.ip import write_standard_ip_bundle

# Apple 官方 APNs 网络要求文档（公布 APNs 专用 IPv4/IPv6 网段）
APPLE_APNS_DOC_URL = "https://support.apple.com/en-us/102266"

# Apple 官方拥有的公网 IP 块（参考 https://support.apple.com/en-us/101555）
APPLE_IPV4_SPACE = (ipaddress.IPv4Network("17.0.0.0/8"),)
APPLE_IPV6_SPACE = (
    ipaddress.IPv6Network("2403:300::/32"),
    ipaddress.IPv6Network("2620:149::/32"),
    ipaddress.IPv6Network("2a01:b740::/32"),
)

# Apple 通用 CDN 网段（承载 App Store / 系统更新 / iCloud 等），绝不纳入 APNs 专属 IP 规则
EXCLUDED_APPLE_V4 = (ipaddress.IPv4Network("17.253.0.0/16"),)

# 全球实测在役的生产级 APNs 双栈 Courier 节点（用于动态补充 Apple 102266 文档尚未收录的新集群）
APNS_COURIER_HOSTS = (
    "us-central-courier-vs.push-apple.com.akadns.net",
    "us-ne-courier-vs.push-apple.com.akadns.net",
    "us-nw-courier-vs.push-apple.com.akadns.net",
    "us-se-courier-vs.push-apple.com.akadns.net",
    "us-sw-courier-vs.push-apple.com.akadns.net",
    "us-north-courier-vs.push-apple.com.akadns.net",
    "us-south-courier-vs.push-apple.com.akadns.net",
    "eu-central-courier-vs.push-apple.com.akadns.net",
    "eu-north-courier-vs.push-apple.com.akadns.net",
    "eu-nw-courier-vs.push-apple.com.akadns.net",
    "gb-courier-vs.push-apple.com.akadns.net",
    "apac-asia-courier-vs.push-apple.com.akadns.net",
    "apac-china-courier-vs.push-apple.com.akadns.net",
    "apac-au-courier-vs.push-apple.com.akadns.net",
    "apac-in-courier-vs.push-apple.com.akadns.net",
)


def is_valid_apns_network(network: IPNetwork) -> bool:
    if not network.is_global:
        return False
    if isinstance(network, ipaddress.IPv4Network):
        if network.prefixlen < 16:
            return False
        if not any(network.subnet_of(space) for space in APPLE_IPV4_SPACE):
            return False
        if any(network.overlaps(excl) for excl in EXCLUDED_APPLE_V4):
            return False
        return True
    if network.prefixlen < 40:
        return False
    return any(network.subnet_of(space) for space in APPLE_IPV6_SPACE)


def fetch_official_apns_cidrs(
    http: HttpClient,
) -> tuple[list[ipaddress.IPv4Network], list[ipaddress.IPv6Network]]:
    html = http.fetch_text(APPLE_APNS_DOC_URL)
    # 定位 IPv4 / IPv6 列表正文区，避免误抓正文提及的整段 17.0.0.0/8
    plain = re.sub(r"<[^>]+>", "\n", html)
    section_match = re.search(
        r"^[ \t]*IPv4[ \t]*$(.*?)^[ \t]*IPv6[ \t]*$(.*?)(?:^[ \t]*Learn more[ \t]*$|^[ \t]*Published Date\b|\Z)",
        plain,
        re.M | re.S,
    )
    if section_match is None:
        raise ValueError(f"Apple APNs 文档缺少 IPv4/IPv6 网段小节：{APPLE_APNS_DOC_URL}")

    v4_networks: list[ipaddress.IPv4Network] = []
    for raw in re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}/\d{1,2}\b", section_match.group(1)):
        net = ipaddress.IPv4Network(raw, strict=False)
        if not is_valid_apns_network(net):
            raise ValueError(f"Apple APNs 文档包含异常 IPv4 网段：{raw}")
        v4_networks.append(net)

    v6_networks: list[ipaddress.IPv6Network] = []
    for raw in re.findall(r"\b[0-9a-fA-F:]+::/\d{1,3}\b", section_match.group(2)):
        net = ipaddress.IPv6Network(raw, strict=False)
        if not is_valid_apns_network(net):
            raise ValueError(f"Apple APNs 文档包含异常 IPv6 网段：{raw}")
        v6_networks.append(net)

    if not v4_networks or not v6_networks:
        raise ValueError(
            f"Apple APNs 文档解析结果不完整：IPv4={len(v4_networks)}，IPv6={len(v6_networks)}"
        )

    v4_collapsed = collapse_networks(v4_networks)
    v6_collapsed = collapse_networks(v6_networks)
    print(f"Apple 102266 官方 APNs 网段：{len(v4_collapsed)} v4 / {len(v6_collapsed)} v6", flush=True)
    return v4_collapsed, v6_collapsed


def collect_apns_networks(
    http: HttpClient,
) -> tuple[list[ipaddress.IPv4Network], list[ipaddress.IPv6Network]]:
    official_v4, official_v6 = fetch_official_apns_cidrs(http)

    extra_v4: list[ipaddress.IPv4Network] = []
    extra_v6: list[ipaddress.IPv6Network] = []
    resolved_hosts = 0
    with ThreadPoolExecutor(max_workers=8) as executor:
        results = executor.map(
            lambda host: http.resolve_doh(host, strict_global=False), APNS_COURIER_HOSTS
        )
        for v4_addrs, v6_addrs in results:
            if v4_addrs or v6_addrs:
                resolved_hosts += 1
            for addr in v4_addrs:
                if any(addr in net for net in official_v4):
                    continue
                # 按 /28 归并集群子网（16 IP），避免轮询单 IP 导致每日无意义抖动
                cluster = ipaddress.IPv4Network(f"{addr}/28", strict=False)
                if is_valid_apns_network(cluster):
                    extra_v4.append(cluster)
            for addr in v6_addrs:
                if any(addr in net for net in official_v6):
                    continue
                # 按 /64 归并单集群 IPv6 子网，避免主机位轮询抖动且不扩大到整个 /48
                cluster = ipaddress.IPv6Network(f"{addr}/64", strict=False)
                if is_valid_apns_network(cluster):
                    extra_v6.append(cluster)

    if resolved_hosts == 0:
        raise ValueError("所有 APNs Courier 节点均未解析到有效公网 IP")

    all_v4 = collapse_networks(official_v4 + extra_v4)
    all_v6 = collapse_networks(official_v6 + extra_v6)

    # 严格校验不误含 17.0.0.0/8 或 Apple 通用 CDN 17.253.0.0/16
    for net in all_v4:
        if not is_valid_apns_network(net):
            raise ValueError(f"最终 APNs IPv4 包含异常网段：{net}")
    for net in all_v6:
        if not is_valid_apns_network(net):
            raise ValueError(f"最终 APNs IPv6 包含异常网段：{net}")

    extra_v4_collapsed = collapse_networks(extra_v4)
    extra_v6_collapsed = collapse_networks(extra_v6)
    print(
        f"全球生产 Courier 实测补充（{resolved_hosts}/{len(APNS_COURIER_HOSTS)} 节点在线）："
        f"+{len(extra_v4_collapsed)} v4 ({[str(n) for n in extra_v4_collapsed]}) / "
        f"+{len(extra_v6_collapsed)} v6 ({[str(n) for n in extra_v6_collapsed]})",
        flush=True,
    )
    return all_v4, all_v6


def run(
    http: HttpClient,
    output_dir: Path,
    *,
    mrs_compiler: MrsCompiler | None = None,
    repo_dirs: Mapping[str, Path] | None = None,
) -> None:
    del repo_dirs
    v4_nets, v6_nets = collect_apns_networks(http)
    write_standard_ip_bundle(
        output_dir,
        "apns-ip",
        [*v4_nets, *v6_nets],
        group="apns",
        mrs_compiler=mrs_compiler,
    )
