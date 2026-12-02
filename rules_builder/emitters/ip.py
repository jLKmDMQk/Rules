"""IP/CIDR format emitters shared across all IP providers and declarative IP lists."""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from pathlib import Path

from rules_builder.core.ip import IPNetwork, sort_networks
from rules_builder.emitters import write_artifact


def render_routeros_address_list(
    address_list: str,
    ipv4_cidrs: Sequence[str],
    ipv6_cidrs: Sequence[str] = (),
    *,
    include_ipv6: bool = True,
    quote_address: bool = True,
) -> str:
    """Render RouterOS firewall address-list script (.rsc)."""
    lines: list[str] = []
    sections: list[tuple[str, Sequence[str]]] = [("/ip", ipv4_cidrs)]
    if include_ipv6:
        sections.append(("/ipv6", ipv6_cidrs))

    for menu, cidrs in sections:
        lines.append(
            f"{menu} firewall address-list remove "
            f"[{menu} firewall address-list find list={address_list}]"
        )
        lines.append(f"{menu} firewall address-list")
        for cidr in cidrs:
            addr_expr = f'"{cidr}"' if quote_address else cidr
            lines.append(f"add address={addr_expr} disabled=no list={address_list}")

    return "\n".join(lines) + "\n"


def render_sing_box_ip(cidrs: Sequence[str]) -> str:
    """Render sing-box v1 JSON rule-set for ip_cidr."""
    return json.dumps({"version": 1, "rules": [{"ip_cidr": list(cidrs)}]}, indent=2) + "\n"


def render_smartdns_whitelist(cidrs: Sequence[str]) -> str:
    """Render SmartDNS whitelist-ip.conf."""
    return "".join(f"whitelist-ip {cidr}\n" for cidr in cidrs)


def render_clash_classical(rules: Sequence[str]) -> str:
    """Render Clash classical rule-provider YAML."""
    return (
        "# rule-provider 使用 behavior: classical\n"
        "payload:\n"
        + "".join(f'  - "{rule}"\n' for rule in rules)
    )


def write_standard_ip_bundle(
    output_dir: Path,
    name: str,
    networks: Iterable[IPNetwork],
    *,
    group: str,
    asns: Sequence[int] = (),
    extra_outputs: dict[str, str] | None = None,
) -> int:
    """Write the standard 5-format IP bundle (list, surge, clash, sing-box, routeros).

    Each output is mirrored to `releases/<format>/<group>/<filename>`.
    Returns the number of CIDR entries written.
    """
    sorted_nets = sort_networks(networks)
    cidrs = [str(net) for net in sorted_nets]
    v4_cidrs = [str(net) for net in sorted_nets if net.version == 4]
    v6_cidrs = [str(net) for net in sorted_nets if net.version == 6]

    rules = [
        f"{'IP-CIDR' if net.version == 4 else 'IP-CIDR6'},{net}"
        for net in sorted_nets
    ]
    for asn in sorted(set(asns)):
        rules.append(f"IP-ASN,{asn}")

    address_list = f"{name}-list"
    outputs: dict[str, str] = {
        f"list/{name}.list": "\n".join(cidrs) + "\n",
        f"surge/{name}-ruleset.list": "\n".join(rules) + "\n",
        f"clash/{name}.yaml": render_clash_classical(rules),
        f"sing-box/{name}.json": render_sing_box_ip(cidrs),
        f"routeros/{address_list}.rsc": render_routeros_address_list(
            address_list,
            v4_cidrs,
            v6_cidrs,
            include_ipv6=True,
            quote_address=True,
        ),
    }
    if extra_outputs:
        outputs.update(extra_outputs)

    for rel_path, content in outputs.items():
        write_artifact(output_dir, rel_path, content, group=group)

    asn_note = f"，{len(set(asns))} 条 ASN" if asns else ""
    print(f"{name}：生成 {len(cidrs)} 条 CIDR{asn_note}，{len(outputs)} 个文件", flush=True)
    return len(cidrs)
