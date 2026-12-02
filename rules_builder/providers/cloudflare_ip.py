"""Cloudflare official IP provider (formerly Scripts/Others/cloudflare-ip.py)."""

from __future__ import annotations

import ipaddress
from pathlib import Path

from rules_builder.core.http import HttpClient
from rules_builder.core.ip import collapse_networks
from rules_builder.core.mihomo import MrsCompiler
from rules_builder.emitters.ip import write_standard_ip_bundle

# Cloudflare 官方 IP 列表 API（与 https://www.cloudflare.com/ips-v4/ 和 /ips-v6/ 一致）
CLOUDFLARE_IPS_URL = "https://api.cloudflare.com/client/v4/ips"

# Cloudflare 核心 ASN（主网络 + Spectrum/Magic Transit）
CLOUDFLARE_ASNS = (
    13335,  # CLOUDFLARENET - Cloudflare, Inc.
    209242,  # CLOUDFLARESPECTRUM - Cloudflare London, LLC
)


def cloudflare_networks(
    http: HttpClient,
) -> tuple[list[ipaddress.IPv4Network], list[ipaddress.IPv6Network]]:
    data = http.fetch_json(CLOUDFLARE_IPS_URL)
    if not isinstance(data, dict) or not data.get("success"):
        raise ValueError(f"Cloudflare API 返回异常：{data}")
    result = data.get("result")
    if not isinstance(result, dict):
        raise ValueError(f"Cloudflare API 缺少 result 字段：{data}")

    ipv4_raw = result.get("ipv4_cidrs")
    ipv6_raw = result.get("ipv6_cidrs")
    if not isinstance(ipv4_raw, list) or not ipv4_raw:
        raise ValueError("Cloudflare API 缺少非空 ipv4_cidrs")
    if not isinstance(ipv6_raw, list) or not ipv6_raw:
        raise ValueError("Cloudflare API 缺少非空 ipv6_cidrs")

    ipv4_networks: list[ipaddress.IPv4Network] = []
    for cidr in ipv4_raw:
        net = ipaddress.IPv4Network(cidr, strict=False)
        if not net.is_global:
            raise ValueError(f"Cloudflare 包含无效公网 IPv4 CIDR：{cidr}")
        ipv4_networks.append(net)

    ipv6_networks: list[ipaddress.IPv6Network] = []
    for cidr in ipv6_raw:
        net = ipaddress.IPv6Network(cidr, strict=False)
        if not net.is_global:
            raise ValueError(f"Cloudflare 包含无效公网 IPv6 CIDR：{cidr}")
        ipv6_networks.append(net)

    ipv4_collapsed = collapse_networks(ipv4_networks)
    ipv6_collapsed = collapse_networks(ipv6_networks)
    print(f"Cloudflare 官方 IP：{len(ipv4_collapsed)} v4 / {len(ipv6_collapsed)} v6", flush=True)
    return ipv4_collapsed, ipv6_collapsed


def run(
    http: HttpClient,
    output_dir: Path,
    *,
    mrs_compiler: MrsCompiler | None = None,
) -> None:
    v4_nets, v6_nets = cloudflare_networks(http)
    ipv4_cidrs = [str(net) for net in sorted(v4_nets)]
    write_standard_ip_bundle(
        output_dir,
        "cloudflare-ip",
        [*v4_nets, *v6_nets],
        group="cloudflare",
        asns=CLOUDFLARE_ASNS,
        # 保留原有 cf-ipv4.list 产物以兼容已有引用
        extra_outputs={"list/cf-ipv4.list": "\n".join(ipv4_cidrs) + "\n"},
        mrs_compiler=mrs_compiler,
    )
