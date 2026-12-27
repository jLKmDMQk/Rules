"""Google service IP provider: goog.json minus cloud.json (formerly Scripts/Others/google-ip.py)."""

from __future__ import annotations

from collections.abc import Mapping
import ipaddress
from pathlib import Path
from typing import Any

from rules_builder.core.http import HttpClient
from rules_builder.core.ip import IPNetwork, collapse_networks, subtract_networks
from rules_builder.core.mihomo import MrsCompiler
from rules_builder.emitters.ip import write_standard_ip_bundle

# 按 Google 官方文档方法，从 goog.json 减去 cloud.json 可得到 Google APIs 与自有服务的 IP 段。
# 参考：https://docs.cloud.google.com/vpc/docs/configure-private-google-access
GOOG_IP_RANGES_URL = "https://www.gstatic.com/ipranges/goog.json"
CLOUD_IP_RANGES_URL = "https://www.gstatic.com/ipranges/cloud.json"

# Google 与 YouTube 自有服务的核心 ASN（不含 AS396982 Google Cloud 客户网络与 AS16591 Google Fiber）
GOOGLE_SERVICE_ASNS = (
    15169,  # GOOGLE - Google LLC
    19527,  # GOOGLE-2 - Google LLC
    36040,  # YOUTUBE - Google LLC
    43515,  # YOUTUBE - Google Ireland Limited
)


def parse_prefixes(
    data: dict[str, Any], label: str
) -> tuple[list[ipaddress.IPv4Network], list[ipaddress.IPv6Network]]:
    prefixes = data.get("prefixes")
    if not isinstance(prefixes, list) or not prefixes:
        raise ValueError(f"{label} 缺少非空 prefixes 字段")

    ipv4_networks: list[ipaddress.IPv4Network] = []
    ipv6_networks: list[ipaddress.IPv6Network] = []
    for item in prefixes:
        if not isinstance(item, dict) or not any(
            field in item for field in ("ipv4Prefix", "ipv6Prefix")
        ):
            raise ValueError(f"{label} 包含未知前缀格式：{item}")
        if "ipv4Prefix" in item:
            network = ipaddress.IPv4Network(item["ipv4Prefix"], strict=False)
            if not network.is_global:
                raise ValueError(f"{label} 包含无效的公网 IPv4 CIDR：{item['ipv4Prefix']}")
            ipv4_networks.append(network)
        if "ipv6Prefix" in item:
            network = ipaddress.IPv6Network(item["ipv6Prefix"], strict=False)
            if not network.is_global:
                raise ValueError(f"{label} 包含无效的公网 IPv6 CIDR：{item['ipv6Prefix']}")
            ipv6_networks.append(network)

    if not ipv4_networks or not ipv6_networks:
        raise ValueError(
            f"{label} 缺少完整的 IPv4/IPv6 前缀：IPv4={len(ipv4_networks)}，IPv6={len(ipv6_networks)}"
        )
    return ipv4_networks, ipv6_networks


def google_service_networks(http: HttpClient) -> list[IPNetwork]:
    goog_data = http.fetch_json(GOOG_IP_RANGES_URL)
    cloud_data = http.fetch_json(CLOUD_IP_RANGES_URL)

    goog_v4, goog_v6 = parse_prefixes(goog_data, "Google goog.json")
    cloud_v4, cloud_v6 = parse_prefixes(cloud_data, "Google cloud.json")

    service_v4 = subtract_networks(goog_v4, cloud_v4)
    service_v6 = subtract_networks(goog_v6, cloud_v6)
    if not service_v4 or not service_v6:
        raise ValueError(
            f"Google 服务 IP 差集结果为空：IPv4={len(service_v4)}，IPv6={len(service_v6)}"
        )

    # 校验差集与 cloud.json 完全不重叠
    collapsed_cloud_v4 = collapse_networks(cloud_v4)
    collapsed_cloud_v6 = collapse_networks(cloud_v6)
    if any(n.overlaps(c) for n in service_v4 for c in collapsed_cloud_v4):
        raise ValueError("Google 服务 IPv4 差集仍包含 cloud.json 重叠网段")
    if any(n.overlaps(c) for n in service_v6 for c in collapsed_cloud_v6):
        raise ValueError("Google 服务 IPv6 差集仍包含 cloud.json 重叠网段")

    print(
        f"Google 官方 IP：goog.json({len(goog_v4)} v4 / {len(goog_v6)} v6) - "
        f"cloud.json({len(cloud_v4)} v4 / {len(cloud_v6)} v6) = "
        f"{len(service_v4)} v4 / {len(service_v6)} v6",
        flush=True,
    )
    return [*service_v4, *service_v6]


def run(
    http: HttpClient,
    output_dir: Path,
    *,
    mrs_compiler: MrsCompiler | None = None,
    repo_dirs: Mapping[str, Path] | None = None,
) -> None:
    del repo_dirs
    google_ips = google_service_networks(http)
    write_standard_ip_bundle(
        output_dir,
        "google-ip",
        google_ips,
        group="google",
        asns=GOOGLE_SERVICE_ASNS,
        mrs_compiler=mrs_compiler,
    )
