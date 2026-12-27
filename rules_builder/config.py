"""Typed TOML configuration loader and validator for rules_builder."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

VALID_SITE_OUTPUT_KEYS = frozenset(
    {
        "surge_domain",
        "surge_ruleset",
        "list",
        "clash_domain",
        "clash_domain_mrs",
        "clash_ruleset",
    }
)
VALID_IP_LIST_FORMATS = frozenset({"plain", "surge_csv"})
VALID_IP_LIST_OUTPUT_KEYS = frozenset(
    {
        "list",
        "surge_raw",
        "smartdns",
        "clash_ipcidr",
        "clash_ipcidr_mrs",
        "clash_ruleset",
        "routeros",
    }
)
BASE_SOURCE_PREFIXES = (
    "http://",
    "https://",
    "local:",
    "generated:",
    "provider:",
)
BASE_IP_LIST_SOURCE_PREFIXES = (
    "http://",
    "https://",
    "local:",
)
VALID_DNS_SOURCE_PREFIXES = ("local:", "generated:")
VALID_ASSET_FORMATS = frozenset({"surge", "clash", "list", "routeros", "smartdns"})
VALID_GROUP_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
VALID_CCTLD_RE = re.compile(r"^[a-z]{2}$")


@dataclass(frozen=True)
class RepoDependency:
    name: str
    url: str
    path: str
    branch: str | None = None
    sparse_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class SiteConfig:
    name: str
    group: str
    depends: tuple[str, ...] = ()
    rule_sets: tuple[str, ...] = ()
    domain_lists: tuple[str, ...] = ()
    geosite: tuple[str, ...] = ()
    excluded_geosite: tuple[str, ...] = ()
    excluded_domains: tuple[str, ...] = ()
    allowed_cctlds: tuple[str, ...] = ()
    excluded_rule_types: tuple[str, ...] = ()
    outputs: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class IpListConfig:
    name: str
    group: str
    source: str
    format: str
    address_list: str
    outputs: dict[str, str] = field(default_factory=dict)

    @property
    def url(self) -> str:
        """Backward-compatible alias for `source`."""
        return self.source


@dataclass(frozen=True)
class DnsMappingSource:
    name: str
    source: str
    dns: tuple[str, ...]


@dataclass(frozen=True)
class DnsMappingConfig:
    group: str
    output: str
    header_name: str
    base_file: str
    depends: tuple[str, ...]
    sources: tuple[DnsMappingSource, ...]


@dataclass(frozen=True)
class StaticAssetFile:
    source: str
    output: str


@dataclass(frozen=True)
class StaticAssetConfig:
    name: str
    format: str
    group: str
    files: tuple[StaticAssetFile, ...]
    mirror_flat: bool = False


@dataclass(frozen=True)
class ProjectConfig:
    dependencies: dict[str, RepoDependency]
    ip_lists: dict[str, IpListConfig]
    sites: dict[str, SiteConfig]
    dns_mapping: DnsMappingConfig
    static_assets: dict[str, StaticAssetConfig] = field(default_factory=dict)


def _load_toml(path: Path) -> dict[str, Any]:
    with path.open("rb") as f:
        data = tomllib.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"配置文件顶层必须为表：{path}")
    return data


def _as_str_tuple(raw: Any, field_name: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(x, str) and x.strip() for x in raw):
        raise ValueError(f"字段 {field_name} 必须为非空字符串列表")
    return tuple(raw)


def _validate_group(raw: Any, ctx: str) -> str:
    if not isinstance(raw, str) or not VALID_GROUP_RE.fullmatch(raw):
        raise ValueError(
            f"{ctx}.group 必须为小写字母/数字/短横线组成的目录名（如 alibaba、hybrid）：{raw!r}"
        )
    return raw


def _validate_source_refs(refs: tuple[str, ...], allowed_prefixes: tuple[str, ...], ctx: str) -> None:
    for ref in refs:
        if not ref.startswith(allowed_prefixes):
            raise ValueError(
                f"{ctx} 包含无效数据源前缀 '{ref}'，允许的前缀：{', '.join(allowed_prefixes)}"
            )


def _validate_outputs(
    raw: Any,
    valid_keys: frozenset[str],
    ctx: str,
) -> dict[str, str]:
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"{ctx} 必须配置非空 outputs")
    outputs: dict[str, str] = {}
    for key, value in raw.items():
        if key not in valid_keys:
            raise ValueError(
                f"{ctx} 包含未知输出类型 '{key}'，允许的类型：{sorted(valid_keys)}"
            )
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{ctx}.outputs.{key} 必须为非空路径字符串")
        path = Path(value)
        if path.is_absolute() or ".." in path.parts or len(path.parts) < 2:
            raise ValueError(f"{ctx}.outputs.{key} 必须为包含格式目录的相对路径：{value}")
        outputs[key] = value
    return outputs


def load_config(config_dir: Path, *, known_providers: frozenset[str] = frozenset()) -> ProjectConfig:
    """Load and strictly validate all TOML configuration files under config_dir."""
    deps_data = _load_toml(config_dir / "dependencies.toml")
    repos_raw = deps_data.get("repos", {})
    if not isinstance(repos_raw, dict):
        raise ValueError("dependencies.toml 缺少 [repos] 表")

    dependencies: dict[str, RepoDependency] = {}
    for name, entry in repos_raw.items():
        if not isinstance(entry, dict):
            raise ValueError(f"repos.{name} 必须为表")
        url = entry.get("url")
        path = _validate_safe_relpath(entry.get("path"), f"repos.{name}.path")
        branch_raw = entry.get("branch")
        branch: str | None = None
        if branch_raw is not None:
            if (
                not isinstance(branch_raw, str)
                or not branch_raw.strip()
                or branch_raw.strip().startswith("-")
            ):
                raise ValueError(f"repos.{name}.branch 无效：{branch_raw!r}")
            branch = branch_raw.strip()
        sparse_raw = _as_str_tuple(entry.get("sparse_paths"), f"repos.{name}.sparse_paths")
        sparse_paths = tuple(
            _validate_safe_relpath(item, f"repos.{name}.sparse_paths[{idx}]")
            for idx, item in enumerate(sparse_raw)
        )
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise ValueError(f"repos.{name}.url 无效：{url}")
        dependencies[name] = RepoDependency(
            name=name,
            url=url,
            path=path,
            branch=branch,
            sparse_paths=sparse_paths,
        )

    allowed_ip_source_prefixes = (
        *BASE_IP_LIST_SOURCE_PREFIXES,
        *(f"{repo_name}:" for repo_name in dependencies),
    )

    ip_lists_data = _load_toml(config_dir / "ip_lists.toml")
    ip_raw = ip_lists_data.get("ip_lists", {})
    if not isinstance(ip_raw, dict):
        raise ValueError("ip_lists.toml 缺少 [ip_lists] 表")

    ip_lists: dict[str, IpListConfig] = {}
    for name, entry in ip_raw.items():
        if not isinstance(entry, dict):
            raise ValueError(f"ip_lists.{name} 必须为表")
        group = _validate_group(entry.get("group"), f"ip_lists.{name}")
        has_source = "source" in entry
        has_url = "url" in entry
        if has_source and has_url:
            raise ValueError(f"ip_lists.{name} 不能同时配置 source 与 url")
        source = entry.get("source") if has_source else entry.get("url")
        fmt = entry.get("format")
        address_list = entry.get("address_list")
        if not isinstance(source, str) or not source.strip():
            raise ValueError(f"ip_lists.{name}.source 必须为非空字符串")
        _validate_source_refs(
            (source,), allowed_ip_source_prefixes, f"ip_lists.{name}.source"
        )
        if fmt not in VALID_IP_LIST_FORMATS:
            raise ValueError(
                f"ip_lists.{name}.format 无效：'{fmt}'，允许：{sorted(VALID_IP_LIST_FORMATS)}"
            )
        if not isinstance(address_list, str) or not address_list.strip():
            raise ValueError(f"ip_lists.{name}.address_list 必须为非空字符串")
        outputs = _validate_outputs(
            entry.get("outputs"), VALID_IP_LIST_OUTPUT_KEYS, f"ip_lists.{name}"
        )
        ip_lists[name] = IpListConfig(
            name=name,
            group=group,
            source=source,
            format=fmt,
            address_list=address_list,
            outputs=outputs,
        )

    sites_data = _load_toml(config_dir / "sites.toml")
    sites_raw = sites_data.get("sites", {})
    if not isinstance(sites_raw, dict) or not sites_raw:
        raise ValueError("sites.toml 缺少非空 [sites] 表")

    allowed_source_prefixes = (
        *BASE_SOURCE_PREFIXES,
        *(f"{repo_name}:" for repo_name in dependencies),
    )

    sites: dict[str, SiteConfig] = {}
    for name, entry in sites_raw.items():
        if not isinstance(entry, dict):
            raise ValueError(f"sites.{name} 必须为表")
        group = _validate_group(entry.get("group"), f"sites.{name}")
        depends = _as_str_tuple(entry.get("depends"), f"sites.{name}.depends")
        rule_sets = _as_str_tuple(entry.get("rule_sets"), f"sites.{name}.rule_sets")
        domain_lists = _as_str_tuple(entry.get("domain_lists"), f"sites.{name}.domain_lists")
        geosite = _as_str_tuple(entry.get("geosite"), f"sites.{name}.geosite")
        excluded_geosite = _as_str_tuple(
            entry.get("excluded_geosite"), f"sites.{name}.excluded_geosite"
        )
        excluded_domains = _as_str_tuple(
            entry.get("excluded_domains"), f"sites.{name}.excluded_domains"
        )
        allowed_cctlds_raw = _as_str_tuple(
            entry.get("allowed_cctlds"), f"sites.{name}.allowed_cctlds"
        )
        allowed_cctlds = tuple(
            c.strip().lstrip(".").rstrip(".").lower() for c in allowed_cctlds_raw
        )
        for cctld in allowed_cctlds:
            if not VALID_CCTLD_RE.fullmatch(cctld):
                raise ValueError(
                    f"sites.{name}.allowed_cctlds 包含无效 2 字母 ccTLD：{cctld!r}"
                )
        excluded_rule_types = _as_str_tuple(
            entry.get("excluded_rule_types"), f"sites.{name}.excluded_rule_types"
        )
        _validate_source_refs(rule_sets, allowed_source_prefixes, f"sites.{name}.rule_sets")
        _validate_source_refs(domain_lists, allowed_source_prefixes, f"sites.{name}.domain_lists")
        outputs = _validate_outputs(
            entry.get("outputs"), VALID_SITE_OUTPUT_KEYS, f"sites.{name}"
        )
        sites[name] = SiteConfig(
            name=name,
            group=group,
            depends=depends,
            rule_sets=rule_sets,
            domain_lists=domain_lists,
            geosite=geosite,
            excluded_geosite=excluded_geosite,
            excluded_domains=excluded_domains,
            allowed_cctlds=allowed_cctlds,
            excluded_rule_types=excluded_rule_types,
            outputs=outputs,
        )

    dns_data = _load_toml(config_dir / "dns_mapping.toml")
    dns_group = _validate_group(dns_data.get("group"), "dns_mapping")
    output = dns_data.get("output")
    header_name = dns_data.get("header_name")
    base_file = dns_data.get("base_file")
    if not isinstance(output, str) or not output.strip():
        raise ValueError("dns_mapping.toml 缺少有效 output")
    if not isinstance(header_name, str) or not header_name.strip():
        raise ValueError("dns_mapping.toml 缺少有效 header_name")
    if not isinstance(base_file, str) or not base_file.strip():
        raise ValueError("dns_mapping.toml 缺少有效 base_file")
    dns_depends = _as_str_tuple(dns_data.get("depends"), "dns_mapping.depends")

    raw_sources = dns_data.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ValueError("dns_mapping.toml 缺少非空 [[sources]]")
    dns_sources: list[DnsMappingSource] = []
    for idx, src in enumerate(raw_sources):
        if not isinstance(src, dict):
            raise ValueError(f"dns_mapping.sources[{idx}] 必须为表")
        src_name = src.get("name")
        src_ref = src.get("source")
        dns_servers = _as_str_tuple(src.get("dns"), f"dns_mapping.sources[{idx}].dns")
        if not isinstance(src_name, str) or not src_name.strip():
            raise ValueError(f"dns_mapping.sources[{idx}].name 必须为非空字符串")
        if not isinstance(src_ref, str) or not src_ref.startswith(VALID_DNS_SOURCE_PREFIXES):
            raise ValueError(
                f"dns_mapping.sources[{idx}].source 无效：'{src_ref}'，"
                f"允许前缀：{VALID_DNS_SOURCE_PREFIXES}"
            )
        if not dns_servers:
            raise ValueError(f"dns_mapping.sources[{idx}].dns 不能为空")
        dns_sources.append(DnsMappingSource(name=src_name, source=src_ref, dns=dns_servers))

    dns_mapping = DnsMappingConfig(
        group=dns_group,
        output=output,
        header_name=header_name,
        base_file=base_file,
        depends=dns_depends,
        sources=tuple(dns_sources),
    )

    static_assets: dict[str, StaticAssetConfig] = {}
    static_assets_path = config_dir / "static_assets.toml"
    if static_assets_path.is_file():
        static_data = _load_toml(static_assets_path)
        assets_raw = static_data.get("assets", {})
        if not isinstance(assets_raw, dict):
            raise ValueError("static_assets.toml 缺少 [assets] 表")
        for name, entry in assets_raw.items():
            if not isinstance(entry, dict):
                raise ValueError(f"assets.{name} 必须为表")
            fmt = entry.get("format")
            if fmt not in VALID_ASSET_FORMATS:
                raise ValueError(
                    f"assets.{name}.format 无效：'{fmt}'，允许：{sorted(VALID_ASSET_FORMATS)}"
                )
            group = _validate_group(entry.get("group"), f"assets.{name}")
            mirror_flat = entry.get("mirror_flat", False)
            if not isinstance(mirror_flat, bool):
                raise ValueError(f"assets.{name}.mirror_flat 必须为布尔值")
            files_raw = entry.get("files")
            if not isinstance(files_raw, list) or not files_raw:
                raise ValueError(f"assets.{name}.files 必须为非空文件列表")
            parsed_files: list[StaticAssetFile] = []
            for idx, item in enumerate(files_raw):
                if not isinstance(item, dict):
                    raise ValueError(f"assets.{name}.files[{idx}] 必须为表")
                src = _validate_safe_relpath(item.get("source"), f"assets.{name}.files[{idx}].source")
                out_name = _validate_safe_relpath(
                    item.get("output"), f"assets.{name}.files[{idx}].output"
                )
                parsed_files.append(StaticAssetFile(source=src, output=out_name))
            static_assets[name] = StaticAssetConfig(
                name=name,
                format=fmt,
                group=group,
                files=tuple(parsed_files),
                mirror_flat=mirror_flat,
            )

    config = ProjectConfig(
        dependencies=dependencies,
        ip_lists=ip_lists,
        sites=sites,
        dns_mapping=dns_mapping,
        static_assets=static_assets,
    )
    validate_cross_references(config, known_providers=known_providers)
    return config


def _validate_safe_relpath(raw: Any, ctx: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{ctx} 必须为非空相对路径字符串")
    path = Path(raw)
    if path.is_absolute() or ".." in path.parts or not path.parts or path.parts == (".",):
        raise ValueError(f"{ctx} 必须为安全的相对路径：{raw}")
    return raw


def validate_cross_references(
    config: ProjectConfig,
    *,
    known_providers: frozenset[str] = frozenset(),
) -> None:
    """Validate dependency references and ensure output paths never collide."""
    seen_outputs: dict[str, str] = {}

    def register_exact_output(candidate: str, owner: str) -> None:
        if candidate in seen_outputs:
            raise ValueError(
                f"输出路径冲突：'{candidate}' 同时被 {seen_outputs[candidate]} 与 {owner} 写入"
            )
        seen_outputs[candidate] = owner

    def register_output(path: str, group: str, owner: str) -> None:
        parts = Path(path).parts
        release_path = str(Path("releases", parts[0], group, *parts[1:]))
        for candidate in (path, release_path):
            register_exact_output(candidate, owner)

    for ip_list in config.ip_lists.values():
        for path in ip_list.outputs.values():
            register_output(path, ip_list.group, f"ip_list:{ip_list.name}")

    for site in config.sites.values():
        for path in site.outputs.values():
            register_output(path, site.group, f"site:{site.name}")

    register_output(config.dns_mapping.output, config.dns_mapping.group, "dns_mapping")

    reserved_targets = set(config.sites) | set(config.ip_lists) | set(known_providers) | {"local-dns-mapping"}
    for asset in config.static_assets.values():
        if asset.name in reserved_targets:
            raise ValueError(f"静态产物目标名冲突：'{asset.name}' 已被其他构建目标占用")
        owner = f"static:{asset.name}"
        for entry in asset.files:
            register_exact_output(
                str(Path("releases", asset.format, asset.group, entry.output)),
                owner,
            )
            if asset.mirror_flat:
                register_exact_output(str(Path(asset.format, entry.output)), owner)

    valid_targets = set(config.sites) | set(config.ip_lists) | set(known_providers)
    if known_providers:
        for site in config.sites.values():
            for dep in site.depends:
                if dep not in valid_targets:
                    raise ValueError(f"sites.{site.name} 依赖未知目标：'{dep}'")
        for dep in config.dns_mapping.depends:
            if dep not in valid_targets:
                raise ValueError(f"dns_mapping 依赖未知目标：'{dep}'")

    # Detect cyclic dependencies between sites
    visiting: set[str] = set()
    visited: set[str] = set()

    def check_cycle(name: str) -> None:
        if name in visited:
            return
        if name in visiting:
            raise ValueError(f"检测到站点循环依赖：{name}")
        visiting.add(name)
        for dep in config.sites[name].depends:
            if dep in config.sites:
                check_cycle(dep)
        visiting.remove(name)
        visited.add(name)

    for site_name in config.sites:
        check_cycle(site_name)

    def check_sparse_coverage(ref: str, ctx: str) -> None:
        if ref.startswith(("http://", "https://", "local:", "generated:", "provider:")):
            return
        if ":" not in ref:
            return
        repo_name, rel_path = ref.split(":", 1)
        dep = config.dependencies.get(repo_name)
        if dep is None or not dep.sparse_paths:
            return
        normalized = rel_path.lstrip("/")
        if not any(
            normalized == sp.rstrip("/") or normalized.startswith(f"{sp.rstrip('/')}/")
            for sp in dep.sparse_paths
        ):
            raise ValueError(
                f"{ctx} 引用的文件 '{rel_path}' 未包含在 repos.{repo_name}.sparse_paths 中"
            )

    for ip_list in config.ip_lists.values():
        check_sparse_coverage(ip_list.source, f"ip_lists.{ip_list.name}.source")

    for site in config.sites.values():
        for ref in site.rule_sets:
            check_sparse_coverage(ref, f"sites.{site.name}.rule_sets")
        for ref in site.domain_lists:
            check_sparse_coverage(ref, f"sites.{site.name}.domain_lists")
