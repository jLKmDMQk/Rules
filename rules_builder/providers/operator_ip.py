"""Generic declarative IP list handler driven by configs/ip_lists.toml."""

from __future__ import annotations

from pathlib import Path

from rules_builder.config import IpListConfig
from rules_builder.core.http import HttpClient
from rules_builder.emitters import write_artifact
from rules_builder.emitters.ip import (
    render_routeros_address_list,
    render_sing_box_ip,
    render_smartdns_whitelist,
)


def parse_cidrs(raw_text: str, fmt: str) -> list[str]:
    """Extract CIDR lines from either Surge CSV ('IP-CIDR,x.x.x.x/n') or plain text."""
    cidrs: list[str] = []
    if fmt == "surge_csv":
        for line in raw_text.splitlines():
            parts = line.split(",")
            if len(parts) >= 2:
                cidrs.append(parts[1].strip())
    elif fmt == "plain":
        for line in raw_text.splitlines():
            stripped = line.strip()
            if stripped:
                cidrs.append(stripped)
    else:
        raise ValueError(f"未知 IP 列表格式：{fmt}")
    return cidrs


def build_ip_list(config: IpListConfig, http: HttpClient, output_dir: Path) -> None:
    """Fetch a remote IP list and write all configured output formats."""
    raw_text = http.fetch_text(config.url)
    cidrs = parse_cidrs(raw_text, config.format)
    if not cidrs:
        raise ValueError(f"IP 列表 {config.name} 解析结果为空：{config.url}")

    for fmt_key, rel_path in config.outputs.items():
        if fmt_key == "list":
            content = "\n".join(cidrs) + "\n"
        elif fmt_key == "surge_raw":
            content = raw_text
        elif fmt_key == "smartdns":
            content = render_smartdns_whitelist(cidrs)
        elif fmt_key == "sing_box":
            content = render_sing_box_ip(cidrs)
        elif fmt_key == "routeros":
            content = render_routeros_address_list(
                config.address_list,
                cidrs,
                include_ipv6=False,
                quote_address=False,
            )
        else:
            raise ValueError(f"未知 IP 列表输出类型：{fmt_key}")
        write_artifact(output_dir, rel_path, content, group=config.group)

    print(
        f"{config.name}：生成 {len(cidrs)} 条 CIDR，{len(config.outputs)} 个文件",
        flush=True,
    )
