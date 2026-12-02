"""IP/CIDR format emitters shared across all IP providers and declarative IP lists."""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from pathlib import Path

from rules_builder.core.ip import IPNetwork, sort_networks
from rules_builder.core.mihomo import MrsCompiler
from rules_builder.emitters import write_artifact, write_binary_artifact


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


def render_smartdns_whitelist(cidrs: Sequence[str]) -> str:
    """Render SmartDNS whitelist-ip.conf."""
    return "".join(f"whitelist-ip {cidr}\n" for cidr in cidrs)


def render_clash_ipcidr(cidrs: Sequence[str]) -> str:
    """Render Clash/Mihomo ipcidr rule-provider YAML (`behavior: ipcidr`)."""
    return (
        "# rule-provider 使用 behavior: ipcidr\n"
        "payload:\n"
        + "".join(f'  - "{cidr}"\n' for cidr in cidrs)
    )


def render_clash_classical(rules: Sequence[str]) -> str:
    """Render Clash/Mihomo classical rule-provider YAML (`behavior: classical`)."""
    return (
        "# rule-provider 使用 behavior: classical\n"
        "payload:\n"
        + "".join(f"  - {json.dumps(rule, ensure_ascii=False)}\n" for rule in rules)
    )


def write_standard_ip_bundle(
    output_dir: Path,
    name: str,
    networks: Iterable[IPNetwork],
    *,
    group: str,
    asns: Sequence[int] = (),
    extra_outputs: dict[str, str] | None = None,
    mrs_compiler: MrsCompiler | None = None,
) -> int:
    """Write the standard IP bundle (list, surge, clash ipcidr/mrs/ruleset, routeros).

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

    clash_ipcidr_yaml = render_clash_ipcidr(cidrs)
    address_list = f"{name}-list"
    outputs: dict[str, str] = {
        f"list/{name}.list": "\n".join(cidrs) + "\n",
        f"surge/{name}-ruleset.list": "\n".join(rules) + "\n",
        f"clash/{name}.yaml": clash_ipcidr_yaml,
        f"clash/{name}-ruleset.yaml": render_clash_classical(rules),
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

    total_files = len(outputs)
    if mrs_compiler is not None:
        mrs_bytes = mrs_compiler("ipcidr", clash_ipcidr_yaml)
        write_binary_artifact(output_dir, f"clash/{name}.mrs", mrs_bytes, group=group)
        total_files += 1

    asn_note = f"，{len(set(asns))} 条 ASN" if asns else ""
    print(f"{name}：生成 {len(cidrs)} 条 CIDR{asn_note}，{total_files} 个文件", flush=True)
    return len(cidrs)
