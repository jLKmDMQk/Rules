"""Generic declarative IP list handler driven by configs/ip_lists.toml."""

from __future__ import annotations

from collections.abc import Mapping
import ipaddress
from pathlib import Path

from rules_builder.config import IpListConfig
from rules_builder.core.http import HttpClient
from rules_builder.core.mihomo import MrsCompiler
from rules_builder.emitters import write_artifact, write_binary_artifact
from rules_builder.emitters.ip import (
    render_clash_classical,
    render_clash_ipcidr,
    render_routeros_address_list,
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


def _cidrs_to_classical_rules(cidrs: list[str]) -> list[str]:
    rules: list[str] = []
    for cidr in cidrs:
        net = ipaddress.ip_network(cidr, strict=False)
        rule_type = "IP-CIDR" if net.version == 4 else "IP-CIDR6"
        rules.append(f"{rule_type},{net}")
    return rules


def _load_ip_list_text(
    source: str,
    http: HttpClient,
    *,
    root_dir: Path | None = None,
    repo_dirs: Mapping[str, Path] | None = None,
) -> str:
    if source.startswith(("http://", "https://")):
        return http.fetch_text(source)
    if source.startswith("local:"):
        if root_dir is None:
            raise ValueError(f"读取本地 IP 列表需要提供 root_dir：{source}")
        path = root_dir / source.removeprefix("local:")
        return path.read_text(encoding="utf-8", errors="replace")
    if ":" in source:
        repo_name, rel_path = source.split(":", 1)
        if repo_dirs is not None and repo_name in repo_dirs:
            path = repo_dirs[repo_name] / rel_path
            return path.read_text(encoding="utf-8", errors="replace")
    raise ValueError(f"不支持的 IP 列表数据源引用：{source}")


def build_ip_list(
    config: IpListConfig,
    http: HttpClient,
    output_dir: Path,
    *,
    root_dir: Path | None = None,
    repo_dirs: Mapping[str, Path] | None = None,
    mrs_compiler: MrsCompiler | None = None,
) -> None:
    """Fetch or read an IP list source and write all configured output formats."""
    raw_text = _load_ip_list_text(
        config.source,
        http,
        root_dir=root_dir,
        repo_dirs=repo_dirs,
    )
    cidrs = parse_cidrs(raw_text, config.format)
    if not cidrs:
        raise ValueError(f"IP 列表 {config.name} 解析结果为空：{config.source}")

    clash_ipcidr_yaml: str | None = None
    for fmt_key, rel_path in config.outputs.items():
        if fmt_key == "list":
            content = "\n".join(cidrs) + "\n"
            write_artifact(output_dir, rel_path, content, group=config.group)
        elif fmt_key == "surge_raw":
            write_artifact(output_dir, rel_path, raw_text, group=config.group)
        elif fmt_key == "smartdns":
            content = render_smartdns_whitelist(cidrs)
            write_artifact(output_dir, rel_path, content, group=config.group)
        elif fmt_key == "clash_ipcidr":
            if clash_ipcidr_yaml is None:
                clash_ipcidr_yaml = render_clash_ipcidr(cidrs)
            write_artifact(output_dir, rel_path, clash_ipcidr_yaml, group=config.group)
        elif fmt_key == "clash_ipcidr_mrs":
            if mrs_compiler is None:
                raise RuntimeError(f"IP 列表 {config.name} 需要编译 .mrs 但未提供 mrs_compiler")
            if clash_ipcidr_yaml is None:
                clash_ipcidr_yaml = render_clash_ipcidr(cidrs)
            mrs_bytes = mrs_compiler("ipcidr", clash_ipcidr_yaml)
            write_binary_artifact(output_dir, rel_path, mrs_bytes, group=config.group)
        elif fmt_key == "clash_ruleset":
            content = render_clash_classical(_cidrs_to_classical_rules(cidrs))
            write_artifact(output_dir, rel_path, content, group=config.group)
        elif fmt_key == "routeros":
            content = render_routeros_address_list(
                config.address_list,
                cidrs,
                include_ipv6=False,
                quote_address=False,
            )
            write_artifact(output_dir, rel_path, content, group=config.group)
        else:
            raise ValueError(f"未知 IP 列表输出类型：{fmt_key}")

    print(
        f"{config.name}：生成 {len(cidrs)} 条 CIDR，{len(config.outputs)} 个文件",
        flush=True,
    )
