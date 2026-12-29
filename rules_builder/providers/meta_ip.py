"""Meta (Facebook) official BGP IP provider via RIPEstat with multi-source fallback."""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rules_builder.core.bgp import fetch_asn_prefixes as fetch_bgp_asn_prefixes
from rules_builder.core.http import HttpClient
from rules_builder.core.ip import IPNetwork, collapse_networks
from rules_builder.core.mihomo import MrsCompiler
from rules_builder.emitters.ip import write_standard_ip_bundle

# Meta (Facebook) 官方生产网络与全球边缘 CDN (FNA) ASN
META_ASNS: tuple[int, ...] = (
    32934,  # FACEBOOK - Facebook, Inc. (主生产网络)
    63293,  # FACEBOOK-OFFNET - Facebook, Inc. (全球边缘 CDN / FNA)
)


def parse_meta_network(cidr: str, asn: int) -> IPNetwork:
    network = ipaddress.ip_network(cidr.strip(), strict=False)
    if not network.is_global:
        raise ValueError(f"Meta AS{asn} 包含无效公网 CIDR：{cidr}")
    if network.version == 4 and network.prefixlen < 12:
        raise ValueError(f"Meta AS{asn} 包含异常宽泛的 IPv4 CIDR：{cidr}")
    if network.version == 6 and network.prefixlen < 29:
        raise ValueError(f"Meta AS{asn} 包含异常宽泛的 IPv6 CIDR：{cidr}")
    return network


def fetch_asn_prefixes(
    http: HttpClient, asn: int
) -> tuple[list[ipaddress.IPv4Network], list[ipaddress.IPv6Network]]:
    return fetch_bgp_asn_prefixes(
        http,
        asn,
        label=f"Meta AS{asn}",
        parse_prefix=lambda cidr: parse_meta_network(cidr, asn),
    )


def meta_networks(
    http: HttpClient,
) -> tuple[list[ipaddress.IPv4Network], list[ipaddress.IPv6Network]]:
    v4_raw: list[ipaddress.IPv4Network] = []
    v6_raw: list[ipaddress.IPv6Network] = []
    with ThreadPoolExecutor(max_workers=len(META_ASNS)) as executor:
        futures = {asn: executor.submit(fetch_asn_prefixes, http, asn) for asn in META_ASNS}
        for asn in META_ASNS:
            asn_v4, asn_v6 = futures[asn].result()
            v4_raw.extend(asn_v4)
            v6_raw.extend(asn_v6)

    v4_nets = collapse_networks(v4_raw)
    v6_nets = collapse_networks(v6_raw)
    print(
        f"Meta 官方 IP（AS32934 / AS63293）：{len(v4_nets)} v4 / {len(v6_nets)} v6",
        flush=True,
    )
    return v4_nets, v6_nets


def run(
    http: HttpClient,
    output_dir: Path,
    *,
    mrs_compiler: MrsCompiler | None = None,
    repo_dirs: Mapping[str, Path] | None = None,
) -> None:
    del repo_dirs
    v4_nets, v6_nets = meta_networks(http)
    write_standard_ip_bundle(
        output_dir,
        "meta-ip",
        [*v4_nets, *v6_nets],
        group="meta",
        asns=META_ASNS,
        mrs_compiler=mrs_compiler,
    )
