"""Microsoft 365 SharePoint IP and domain provider (formerly Scripts/Others/SharePoint.py)."""

from __future__ import annotations

from collections.abc import Mapping
import ipaddress
from pathlib import Path

from rules_builder.core.http import HttpClient
from rules_builder.core.mihomo import MrsCompiler
from rules_builder.emitters import write_artifact
from rules_builder.emitters.ip import render_routeros_address_list

WORLDWIDE_ENDPOINTS_URL = (
    "https://endpoints.office.com/endpoints/worldwide"
    "?clientrequestid=b10c5ed1-bad1-445f-b386-b919946339a7"
)
CHINA_ENDPOINTS_URL = (
    "https://endpoints.office.com/endpoints/China"
    "?clientrequestid=b10c5ed1-bad1-445f-b386-b919946339a7"
)
WORLDWIDE_IDS = frozenset({31, 32, 33, 35, 36, 37, 39})
CHINA_IDS = frozenset({4, 21})


def run(
    http: HttpClient,
    output_dir: Path,
    *,
    mrs_compiler: MrsCompiler | None = None,
    repo_dirs: Mapping[str, Path] | None = None,
) -> None:
    del mrs_compiler, repo_dirs
    worldwide = http.fetch_json(WORLDWIDE_ENDPOINTS_URL)
    china = http.fetch_json(CHINA_ENDPOINTS_URL)

    ipv4_set: set[ipaddress.IPv4Network] = set()
    domains: list[str] = []

    for items, allowed_ids in ((worldwide, WORLDWIDE_IDS), (china, CHINA_IDS)):
        for item in items:
            if item.get("id") not in allowed_ids:
                continue
            for raw_ip in item.get("ips", []):
                net = ipaddress.ip_network(raw_ip)
                if isinstance(net, ipaddress.IPv4Network):
                    ipv4_set.add(net)
            for domain in item.get("urls", []):
                domains.append(domain.replace("*.", ""))

    sorted_cidrs = [str(net) for net in sorted(ipv4_set)]
    rsc_content = render_routeros_address_list(
        "sharepoint-ip-list",
        sorted_cidrs,
        include_ipv6=False,
        quote_address=True,
    )
    write_artifact(output_dir, "routeros/sharepoint-ip-list.rsc", rsc_content, group="sharepoint")
    write_artifact(
        output_dir,
        "list/sharepoint-domain.list",
        "".join(f"{domain}\n" for domain in domains),
        group="sharepoint",
    )
    print(
        f"SharePoint：生成 {len(sorted_cidrs)} 条 IPv4 CIDR，{len(domains)} 条域名",
        flush=True,
    )
