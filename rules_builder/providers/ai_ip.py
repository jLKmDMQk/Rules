"""Anthropic & OpenAI official IP provider (formerly Scripts/Others/ai-ip.py)."""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rules_builder.core.http import HttpClient
from rules_builder.core.ip import IPNetwork
from rules_builder.core.mihomo import MrsCompiler
from rules_builder.emitters.ip import write_standard_ip_bundle

ANTHROPIC_DOCS_URL = "https://platform.claude.com/docs/en/api/ip-addresses.md"
AWS_IP_RANGES_URL = "https://ip-ranges.amazonaws.com/ip-ranges.json"
BOTOCORE_PARTITIONS_RELPATH = "botocore/data/partitions.json"
BOTOCORE_PARTITIONS_URL = (
    "https://raw.githubusercontent.com/boto/botocore/develop/botocore/data/partitions.json"
)
OPENAI_DOCS_URL = "https://developers.openai.com/api/docs/guides/ip-addresses.md"
ANTHROPIC_ASN = 399358


def _resolve_aws_endpoint(http: HttpClient, hostname: str) -> set[IPNetwork]:
    v4_addrs, v6_addrs = http.resolve_doh(hostname, strict_global=True)
    networks: set[IPNetwork] = set()
    for addr in v4_addrs:
        networks.add(ipaddress.ip_network(str(addr)))
    for addr in v6_addrs:
        networks.add(ipaddress.ip_network(str(addr)))
    return networks


def anthropic_networks(
    http: HttpClient,
    *,
    partitions_path: Path | None = None,
) -> set[IPNetwork]:
    page = http.fetch_text(ANTHROPIC_DOCS_URL)
    networks: set[IPNetwork] = set()

    # 只读取入站、出站下的 IPv4/IPv6 小节，不纳入已停用地址。
    for heading in ("Inbound IP addresses", "Outbound IP addresses"):
        section = re.search(
            rf"^## {re.escape(heading)}\s*\n(.*?)(?=^## |\Z)", page, re.M | re.S
        )
        if section is None:
            raise ValueError(f"Anthropic 文档缺少 {heading} 小节")
        section_networks: set[IPNetwork] = set()
        for version, content in re.findall(
            r"^### IPv([46])\s*\n(.*?)(?=^#{1,3} |\Z)",
            section.group(1),
            re.M | re.S,
        ):
            for cidr in re.findall(r"[0-9a-fA-F:.]+/\d+", content):
                network = ipaddress.ip_network(cidr)
                if network.version != int(version) or not network.is_global:
                    raise ValueError(f"Anthropic 文档包含无效的公网 CIDR：{cidr}")
                section_networks.add(network)
        if not section_networks:
            raise ValueError(f"Anthropic 文档的 {heading} 小节没有有效 CIDR")
        networks.update(section_networks)

    # AWS 发布的 IP 数据提供当前区域，SDK 分区元数据界定商用区域。
    aws_ranges = http.fetch_json(AWS_IP_RANGES_URL)
    if partitions_path is not None:
        partitions = json.loads(partitions_path.read_text(encoding="utf-8"))
    else:
        partitions = http.fetch_json(BOTOCORE_PARTITIONS_URL)
    partition = next(item for item in partitions["partitions"] if item["id"] == "aws")
    regions = sorted(
        {
            item["region"]
            for field in ("prefixes", "ipv6_prefixes")
            for item in aws_ranges[field]
            if re.fullmatch(partition["regionRegex"], item["region"])
        }
    )
    hostname = re.search(r"`([^`\s]*\{region\}[^`\s]*)`", page)
    if not regions or hostname is None:
        raise ValueError("未找到 Anthropic AWS 区域或端点模板")
    endpoints = [hostname.group(1).replace("{region}", region) for region in regions]
    with ThreadPoolExecutor(max_workers=8) as executor:
        endpoint_networks = list(
            executor.map(lambda ep: _resolve_aws_endpoint(http, ep), endpoints)
        )
    resolved_count = sum(bool(items) for items in endpoint_networks)
    if not resolved_count:
        raise ValueError("所有 Anthropic AWS 端点均未解析到公网 IP")
    for items in endpoint_networks:
        networks.update(items)
    print(f"Anthropic AWS：{resolved_count}/{len(endpoints)} 个区域端点解析到公网 IP", flush=True)
    return networks


def openai_networks(http: HttpClient) -> set[IPNetwork]:
    page = http.fetch_text(OPENAI_DOCS_URL)
    urls = sorted(set(re.findall(r"https://openai\.com/[^\s)]+\.json", page)))
    if not urls:
        raise ValueError("OpenAI 文档没有提供 IP JSON 来源")
    networks: set[IPNetwork] = set()
    for url in urls:
        data = http.fetch_json(url)
        if not data["prefixes"]:
            raise ValueError(f"OpenAI IP 来源为空：{url}")
        for prefix in data["prefixes"]:
            if not any(field in prefix for field in ("ipv4Prefix", "ipv6Prefix")):
                raise ValueError(f"OpenAI IP 来源包含未知前缀：{url}，{prefix}")
            for field, version in (("ipv4Prefix", 4), ("ipv6Prefix", 6)):
                if field in prefix:
                    network = ipaddress.ip_network(prefix[field])
                    if network.version != version or not network.is_global:
                        raise ValueError(
                            f"OpenAI IP 来源包含无效的公网 CIDR：{url}，{prefix[field]}"
                        )
                    networks.add(network)
        print(f"OpenAI IP 来源：{url}，{len(data['prefixes'])} 条前缀", flush=True)
    return networks


def run(
    http: HttpClient,
    output_dir: Path,
    *,
    mrs_compiler: MrsCompiler | None = None,
    repo_dirs: Mapping[str, Path] | None = None,
) -> None:
    partitions_path: Path | None = None
    if repo_dirs is not None and "botocore" in repo_dirs:
        partitions_path = repo_dirs["botocore"] / BOTOCORE_PARTITIONS_RELPATH
    # 两个来源均抓取、校验成功后再写入，失败时保留已有输出。
    anthropic_ips = anthropic_networks(http, partitions_path=partitions_path)
    openai_ips = openai_networks(http)
    write_standard_ip_bundle(
        output_dir,
        "anthropic-ip",
        anthropic_ips,
        group="anthropic",
        asns=(ANTHROPIC_ASN,),
        mrs_compiler=mrs_compiler,
    )
    write_standard_ip_bundle(
        output_dir,
        "openai-ip",
        openai_ips,
        group="openai",
        mrs_compiler=mrs_compiler,
    )
