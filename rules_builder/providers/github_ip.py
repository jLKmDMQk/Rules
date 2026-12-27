"""GitHub IPv4 RouterOS address-list provider (formerly Scripts/Others/Github.py)."""

from __future__ import annotations

from collections.abc import Mapping
import ipaddress
import os
from pathlib import Path

from rules_builder.core.http import HttpClient
from rules_builder.core.mihomo import MrsCompiler
from rules_builder.emitters import write_artifact
from rules_builder.emitters.ip import render_routeros_address_list

GITHUB_META_URL = "https://api.github.com/meta"
GITHUB_META_FIELDS = ("web", "api", "git", "hooks")


def run(
    http: HttpClient,
    output_dir: Path,
    *,
    mrs_compiler: MrsCompiler | None = None,
    repo_dirs: Mapping[str, Path] | None = None,
) -> None:
    del mrs_compiler, repo_dirs
    headers = {"Accept": "application/vnd.github+json"}
    github_token = os.environ.get("GITHUB_TOKEN")
    if github_token:
        headers["Authorization"] = f"Bearer {github_token}"

    data = http.fetch_json(GITHUB_META_URL, headers=headers, use_cache=False)
    if not isinstance(data, dict):
        raise ValueError("GitHub /meta 响应不是 JSON 对象")

    ipv4_set: set[ipaddress.IPv4Network] = set()
    for field in GITHUB_META_FIELDS:
        ranges = data.get(field)
        if not isinstance(ranges, list) or not ranges:
            raise ValueError(f"GitHub /meta 字段 {field} 缺失或不是非空 IP 列表")
        for ip in ranges:
            network = ipaddress.ip_network(ip)
            if isinstance(network, ipaddress.IPv4Network):
                ipv4_set.add(network)

    if not ipv4_set:
        raise ValueError("GitHub /meta 没有返回有效的 IPv4 CIDR")

    sorted_cidrs = [str(net) for net in sorted(ipv4_set)]
    content = render_routeros_address_list(
        "github-ip-list",
        sorted_cidrs,
        include_ipv6=False,
        quote_address=True,
    )
    write_artifact(output_dir, "routeros/github-ip-list.rsc", content, group="github")
    print(f"GitHub IP：生成 {len(sorted_cidrs)} 条 IPv4 CIDR", flush=True)
