"""DAG-aware concurrent build pipeline with staging and atomic publishing."""

from __future__ import annotations

import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from rules_builder.config import ProjectConfig, SiteConfig, StaticAssetConfig, load_config
from rules_builder.core.geosite import GeositeLoader
from rules_builder.core.git_deps import ensure_repos
from rules_builder.core.http import HttpClient
from rules_builder.core.mihomo import (
    MihomoConverter,
    MrsCompiler,
    build_mihomo_ruleset,
    ensure_mihomo,
)
from rules_builder.core.surge_ruleset import (
    DEFAULT_EXCLUDED_RULE_TYPES,
    SurgeRule,
    build_ruleset,
    dedupe_domains,
    extract_from_lines,
    filter_excluded_domains,
    normalize_domain,
    parse_domain_list_lines,
)
from rules_builder.emitters import write_artifact, write_binary_artifact, write_bytes_file
from rules_builder.emitters.domain import (
    render_clash_domain,
    render_clash_ruleset,
    render_common_domain_list,
    render_surge_domain_set,
    render_surge_ruleset,
)
from rules_builder.providers import (
    IP_PROVIDERS,
    MRS_IP_PROVIDERS,
    PROVIDER_REQUIRED_REPOS,
    RULE_SOURCE_PROVIDERS,
)
from rules_builder.providers.ai_ip import BOTOCORE_PARTITIONS_RELPATH
from rules_builder.providers.dns_mapping import build_dns_mapping
from rules_builder.providers.operator_ip import build_ip_list

DNS_MAPPING_TARGET = "local-dns-mapping"
ASSET_BRANCH_DIRS = (
    "list",
    "smartdns",
    "surge",
    "routeros",
    "clash",
    "releases",
)


class BuildPipeline:
    """Executes the multi-stage ruleset build with caching and concurrency."""

    def __init__(
        self,
        config: ProjectConfig,
        *,
        root_dir: Path,
        output_dir: Path,
        http: HttpClient | None = None,
        max_workers: int = 8,
        mrs_compiler: MrsCompiler | None = None,
        mihomo_bin: str | Path | None = None,
    ) -> None:
        self.config = config
        self.root_dir = root_dir
        self.output_dir = output_dir
        self.http = http if http is not None else HttpClient()
        self.max_workers = max(1, max_workers)
        self.mrs_compiler = mrs_compiler
        self.mihomo_bin = mihomo_bin
        self._rule_provider_cache: dict[str, tuple[str, ...]] = {}
        self._rule_provider_lock = threading.Lock()

    def all_targets(self) -> list[str]:
        return [
            *IP_PROVIDERS.keys(),
            *self.config.ip_lists.keys(),
            *self.config.sites.keys(),
            DNS_MAPPING_TARGET,
            *self.config.static_assets.keys(),
        ]

    def resolve_targets(self, requested: Sequence[str] | None) -> set[str]:
        """Resolve requested targets plus all transitive dependencies."""
        known = set(self.all_targets())
        if not requested:
            return known

        selected: set[str] = set()
        stack = list(requested)
        while stack:
            target = stack.pop()
            if target not in known:
                raise ValueError(
                    f"未知构建目标：'{target}'。可执行 `python3 -m rules_builder list` 查看所有目标。"
                )
            if target in selected:
                continue
            selected.add(target)

            if target in self.config.sites:
                stack.extend(self.config.sites[target].depends)
            elif target == DNS_MAPPING_TARGET:
                stack.extend(self.config.dns_mapping.depends)

        return selected

    def _required_repo_names(self, selected: set[str]) -> set[str]:
        needed: set[str] = set()
        repo_names = tuple(self.config.dependencies)
        for name in selected:
            for req_repo in PROVIDER_REQUIRED_REPOS.get(name, ()):
                if req_repo in self.config.dependencies:
                    needed.add(req_repo)
            ip_cfg = self.config.ip_lists.get(name)
            if ip_cfg is not None:
                for repo_name in repo_names:
                    if ip_cfg.source.startswith(f"{repo_name}:"):
                        needed.add(repo_name)
                        break
            site = self.config.sites.get(name)
            if site is None:
                continue
            if site.geosite or site.excluded_geosite:
                needed.add("domain-list-community")
            for ref in (*site.rule_sets, *site.domain_lists):
                for repo_name in repo_names:
                    if ref.startswith(f"{repo_name}:"):
                        needed.add(repo_name)
                        break
        return needed

    def _get_rule_provider_lines(self, provider_name: str) -> tuple[str, ...]:
        with self._rule_provider_lock:
            cached = self._rule_provider_cache.get(provider_name)
            if cached is not None:
                return cached

        func = RULE_SOURCE_PROVIDERS.get(provider_name)
        if func is None:
            raise ValueError(f"未知动态规则源 provider：{provider_name}")
        lines = tuple(func(self.http))
        with self._rule_provider_lock:
            self._rule_provider_cache[provider_name] = lines
        return lines

    def _load_source_lines(
        self,
        ref: str,
        *,
        work_output_dir: Path,
        repo_dirs: dict[str, Path],
    ) -> list[str]:
        if ref.startswith(("http://", "https://")):
            return self.http.fetch_text(ref).splitlines()
        if ref.startswith("local:"):
            path = self.root_dir / ref.removeprefix("local:")
            return path.read_text(encoding="utf-8", errors="replace").splitlines()
        if ref.startswith("generated:"):
            path = work_output_dir / ref.removeprefix("generated:")
            return path.read_text(encoding="utf-8", errors="replace").splitlines()
        if ref.startswith("provider:"):
            provider_name = ref.removeprefix("provider:")
            return list(self._get_rule_provider_lines(provider_name))
        if ":" in ref:
            repo_name, rel_path = ref.split(":", 1)
            repo_dir = repo_dirs.get(repo_name)
            if repo_dir is not None:
                path = repo_dir / rel_path
                return path.read_text(encoding="utf-8", errors="replace").splitlines()
        raise ValueError(f"不支持的数据源引用：{ref}")

    def _needs_mrs(self, selected: set[str]) -> bool:
        if any(name in MRS_IP_PROVIDERS for name in selected):
            return True
        for name in selected:
            ip_cfg = self.config.ip_lists.get(name)
            if ip_cfg is not None and "clash_ipcidr_mrs" in ip_cfg.outputs:
                return True
            site = self.config.sites.get(name)
            if site is not None and "clash_domain_mrs" in site.outputs:
                return True
        return False

    def _build_site(
        self,
        site: SiteConfig,
        *,
        work_output_dir: Path,
        geosite_loader: GeositeLoader,
        repo_dirs: dict[str, Path],
        mrs_compiler: MrsCompiler | None = None,
    ) -> None:
        raw_domains: list[str] = []
        raw_suffixes: list[str] = []
        raw_rules: list[SurgeRule] = []
        need_ruleset = "surge_ruleset" in site.outputs or "clash_ruleset" in site.outputs

        for ref in site.rule_sets:
            lines = self._load_source_lines(
                ref,
                work_output_dir=work_output_dir,
                repo_dirs=repo_dirs,
            )
            domains, suffixes, rules = extract_from_lines(lines)
            raw_domains.extend(domains)
            raw_suffixes.extend(suffixes)
            if need_ruleset:
                raw_rules.extend(rules)

        for ref in site.domain_lists:
            lines = self._load_source_lines(
                ref,
                work_output_dir=work_output_dir,
                repo_dirs=repo_dirs,
            )
            domains, suffixes = parse_domain_list_lines(lines)
            raw_domains.extend(domains)
            raw_suffixes.extend(suffixes)

        for spec in site.geosite:
            lines = geosite_loader.load(spec)
            domains, suffixes, rules = extract_from_lines(lines)
            raw_domains.extend(domains)
            raw_suffixes.extend(suffixes)
            if need_ruleset:
                raw_rules.extend(rules)

        excluded_domains: set[str] = {
            clean
            for d in site.excluded_domains
            if (clean := normalize_domain(d, is_suffix=True)) is not None
        }
        excluded_suffixes: set[str] = set()
        for spec in site.excluded_geosite:
            lines = geosite_loader.load(spec)
            excl_d, excl_s, _ = extract_from_lines(lines)
            excluded_domains.update(d.lower() for d in excl_d)
            excluded_suffixes.update(s.lower() for s in excl_s)

        if excluded_domains or excluded_suffixes:
            raw_domains, raw_suffixes = filter_excluded_domains(
                raw_domains, raw_suffixes, excluded_domains, excluded_suffixes
            )

        minimal_domains, minimal_suffixes = dedupe_domains(
            raw_domains, raw_suffixes, allowed_cctlds=site.allowed_cctlds
        )
        effective_excluded_types = (
            *DEFAULT_EXCLUDED_RULE_TYPES,
            *site.excluded_rule_types,
        )
        clash_domain_yaml: str | None = None

        for fmt_key, rel_path in site.outputs.items():
            if fmt_key == "surge_domain":
                content = render_surge_domain_set(minimal_domains, minimal_suffixes)
                write_artifact(work_output_dir, rel_path, content, group=site.group)
            elif fmt_key == "surge_ruleset":
                built_rules = build_ruleset(
                    domains=minimal_domains,
                    suffixes=minimal_suffixes,
                    rules=raw_rules,
                    excluded_domains=excluded_domains,
                    excluded_suffixes=excluded_suffixes,
                    excluded_types=effective_excluded_types,
                    allowed_cctlds=site.allowed_cctlds,
                )
                content = render_surge_ruleset(built_rules)
                write_artifact(work_output_dir, rel_path, content, group=site.group)
            elif fmt_key == "list":
                content = render_common_domain_list(minimal_domains, minimal_suffixes)
                write_artifact(work_output_dir, rel_path, content, group=site.group)
            elif fmt_key == "clash_domain":
                if clash_domain_yaml is None:
                    clash_domain_yaml = render_clash_domain(minimal_domains, minimal_suffixes)
                write_artifact(work_output_dir, rel_path, clash_domain_yaml, group=site.group)
            elif fmt_key == "clash_domain_mrs":
                if mrs_compiler is None:
                    raise RuntimeError(f"site:{site.name} 需要编译 .mrs 但未提供 mrs_compiler")
                if clash_domain_yaml is None:
                    clash_domain_yaml = render_clash_domain(minimal_domains, minimal_suffixes)
                mrs_bytes = mrs_compiler("domain", clash_domain_yaml)
                write_binary_artifact(work_output_dir, rel_path, mrs_bytes, group=site.group)
            elif fmt_key == "clash_ruleset":
                mihomo_rules = build_mihomo_ruleset(
                    domains=minimal_domains,
                    suffixes=minimal_suffixes,
                    rules=raw_rules,
                    excluded_domains=excluded_domains,
                    excluded_suffixes=excluded_suffixes,
                    excluded_types=effective_excluded_types,
                    allowed_cctlds=site.allowed_cctlds,
                )
                content = render_clash_ruleset(mihomo_rules)
                write_artifact(work_output_dir, rel_path, content, group=site.group)
            else:
                raise ValueError(f"未知站点输出类型：{fmt_key}")

        print(
            f"site:{site.name}：生成 {len(minimal_domains)} 条精确域名，"
            f"{len(minimal_suffixes)} 条后缀，{len(site.outputs)} 个文件",
            flush=True,
        )

    def _run_concurrent(
        self, tasks: Iterable[tuple[str, Callable[[], None]]]
    ) -> None:
        task_list = list(tasks)
        if not task_list:
            return
        workers = min(self.max_workers, len(task_list))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            future_map = {executor.submit(fn): name for name, fn in task_list}
            errors: list[tuple[str, BaseException]] = []
            for future in as_completed(future_map):
                name = future_map[future]
                try:
                    future.result()
                except BaseException as exc:
                    errors.append((name, exc))
            if errors:
                summary = "; ".join(f"{name}: {exc}" for name, exc in errors)
                raise RuntimeError(f"构建失败（{len(errors)} 项出错）：{summary}") from errors[0][1]

    def _publish_staging(self, staging_dir: Path) -> None:
        """Atomically replace output_dir contents from a verified staging directory."""
        for branch in ASSET_BRANCH_DIRS:
            (staging_dir / branch).mkdir(parents=True, exist_ok=True)

        self.output_dir.parent.mkdir(parents=True, exist_ok=True)
        backup_dir: Path | None = None
        if self.output_dir.exists():
            backup_dir = self.output_dir.with_name(f".{self.output_dir.name}.bak-{time.time_ns()}")
            self.output_dir.rename(backup_dir)
        try:
            staging_dir.rename(self.output_dir)
        except BaseException:
            if backup_dir is not None and backup_dir.exists() and not self.output_dir.exists():
                backup_dir.rename(self.output_dir)
            raise
        else:
            if backup_dir is not None and backup_dir.exists():
                shutil.rmtree(backup_dir)

    def run(
        self,
        targets: Sequence[str] | None = None,
        *,
        refresh_deps: bool = False,
        skip_deps: bool = False,
    ) -> int:
        """Run the build pipeline and return the number of output files produced."""
        started = time.monotonic()
        is_full_build = not targets
        selected = self.resolve_targets(targets)

        # Phase 0: Upstream git repositories & Mihomo binary (only what selected targets need)
        needed_repos = self._required_repo_names(selected)
        if not skip_deps and needed_repos:
            ensure_repos(
                (self.config.dependencies[name] for name in sorted(needed_repos)),
                self.root_dir,
                refresh=refresh_deps,
            )

        mrs_compiler = self.mrs_compiler
        if mrs_compiler is None and self._needs_mrs(selected):
            mihomo_path = ensure_mihomo(
                self.root_dir,
                mihomo_bin=self.mihomo_bin,
                refresh=refresh_deps and not skip_deps,
            )
            mrs_compiler = MihomoConverter(mihomo_path)

        repo_dirs = {
            name: self.root_dir / dep.path
            for name, dep in self.config.dependencies.items()
        }
        dlc_dir = repo_dirs.get("domain-list-community")
        geosite_loader = GeositeLoader(dlc_dir / "data") if dlc_dir is not None else None

        staging_dir: Path | None = None
        if is_full_build:
            self.output_dir.parent.mkdir(parents=True, exist_ok=True)
            staging_dir = Path(
                tempfile.mkdtemp(
                    prefix=f".{self.output_dir.name}.staging-",
                    dir=self.output_dir.parent,
                )
            )
            work_output_dir = staging_dir
        else:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            work_output_dir = self.output_dir

        try:
            # Phase 1: Dynamic IP providers + declarative IP lists (concurrent)
            phase1_tasks = []
            for name, fn in IP_PROVIDERS.items():
                if name in selected:
                    phase1_tasks.append(
                        (
                            name,
                            lambda f=fn, d=work_output_dir, mc=mrs_compiler, rd=repo_dirs: f(
                                self.http, d, mrs_compiler=mc, repo_dirs=rd
                            ),
                        )
                    )
            for name, cfg in self.config.ip_lists.items():
                if name in selected:
                    phase1_tasks.append(
                        (
                            name,
                            lambda c=cfg, d=work_output_dir, mc=mrs_compiler, rd=repo_dirs: build_ip_list(
                                c,
                                self.http,
                                d,
                                root_dir=self.root_dir,
                                repo_dirs=rd,
                                mrs_compiler=mc,
                            ),
                        )
                    )
            self._run_concurrent(phase1_tasks)

            # Phase 2: Prefetch unique remote site URLs concurrently, then build sites in DAG waves
            selected_sites = {
                name: site for name, site in self.config.sites.items() if name in selected
            }
            if selected_sites and geosite_loader is None:
                raise RuntimeError("站点构建需要配置 domain-list-community 依赖仓库")

            remote_urls = sorted(
                {
                    ref
                    for site in selected_sites.values()
                    for ref in (*site.rule_sets, *site.domain_lists)
                    if ref.startswith(("http://", "https://"))
                }
            )
            self._run_concurrent(
                (url, lambda u=url: self.http.fetch_text(u)) for url in remote_urls
            )

            remaining_sites = dict(selected_sites)
            completed_sites: set[str] = set()
            while remaining_sites:
                ready = [
                    site
                    for site in remaining_sites.values()
                    if all(
                        dep not in selected_sites or dep in completed_sites
                        for dep in site.depends
                    )
                ]
                if not ready:
                    cycle = ", ".join(sorted(remaining_sites))
                    raise RuntimeError(f"站点依赖存在环，无法调度：{cycle}")

                assert geosite_loader is not None
                self._run_concurrent(
                    (
                        f"site:{site.name}",
                        lambda s=site, d=work_output_dir, mc=mrs_compiler, gl=geosite_loader: self._build_site(
                            s,
                            work_output_dir=d,
                            geosite_loader=gl,
                            repo_dirs=repo_dirs,
                            mrs_compiler=mc,
                        ),
                    )
                    for site in ready
                )
                for site in ready:
                    completed_sites.add(site.name)
                    del remaining_sites[site.name]

            # Phase 3: Derived local-dns-mapping module (depends on Phase 2 lists)
            if DNS_MAPPING_TARGET in selected:
                build_dns_mapping(
                    self.config.dns_mapping,
                    root_dir=self.root_dir,
                    output_dir=work_output_dir,
                )

            # Phase 4: Static assets (copied verbatim to releases/<format>/<group>/)
            for name, asset in self.config.static_assets.items():
                if name in selected:
                    self._build_static_asset(asset, work_output_dir=work_output_dir)

            produced = sum(1 for p in work_output_dir.rglob("*") if p.is_file())
            if produced == 0:
                raise RuntimeError("构建未产生任何输出文件")

            if staging_dir is not None:
                self._publish_staging(staging_dir)
                staging_dir = None

            elapsed = time.monotonic() - started
            print(f"构建完成：共 {produced} 个文件，耗时 {elapsed:.2f}s", flush=True)
            return produced
        finally:
            if staging_dir is not None and staging_dir.exists():
                shutil.rmtree(staging_dir)

    def _build_static_asset(
        self,
        asset: StaticAssetConfig,
        *,
        work_output_dir: Path,
    ) -> None:
        for entry in asset.files:
            src_path = self.root_dir / entry.source
            data = src_path.read_bytes()
            write_bytes_file(
                work_output_dir / "releases" / asset.format / asset.group / entry.output,
                data,
            )
            if asset.mirror_flat:
                write_bytes_file(
                    work_output_dir / asset.format / entry.output,
                    data,
                )
        print(
            f"static:{asset.name}：复制 {len(asset.files)} 个文件至 "
            f"releases/{asset.format}/{asset.group}/",
            flush=True,
        )


def validate_project(root_dir: Path, config_dir: Path) -> ProjectConfig:
    """Load and validate all TOML configs and verify local file references exist."""
    known_providers = frozenset(IP_PROVIDERS)
    config = load_config(config_dir, known_providers=known_providers)

    for ip_list in config.ip_lists.values():
        if ip_list.source.startswith("local:"):
            path = root_dir / ip_list.source.removeprefix("local:")
            if not path.is_file():
                raise FileNotFoundError(
                    f"ip_lists.{ip_list.name} 引用的本地文件不存在：{path}"
                )

    botocore_dep = config.dependencies.get("botocore")
    if botocore_dep is not None and botocore_dep.sparse_paths:
        if not any(
            BOTOCORE_PARTITIONS_RELPATH == sp.rstrip("/")
            or BOTOCORE_PARTITIONS_RELPATH.startswith(f"{sp.rstrip('/')}/")
            for sp in botocore_dep.sparse_paths
        ):
            raise ValueError(
                f"ai-ip 所需的 '{BOTOCORE_PARTITIONS_RELPATH}' 未包含在 repos.botocore.sparse_paths 中"
            )

    for site in config.sites.values():
        for ref in (*site.rule_sets, *site.domain_lists):
            if ref.startswith("local:"):
                path = root_dir / ref.removeprefix("local:")
                if not path.is_file():
                    raise FileNotFoundError(
                        f"sites.{site.name} 引用的本地文件不存在：{path}"
                    )
            elif ref.startswith("provider:"):
                provider_name = ref.removeprefix("provider:")
                if provider_name not in RULE_SOURCE_PROVIDERS:
                    raise ValueError(
                        f"sites.{site.name} 引用未知动态规则源：provider:{provider_name}"
                    )

    base_file = root_dir / config.dns_mapping.base_file
    if not base_file.is_file():
        raise FileNotFoundError(f"dns_mapping.base_file 不存在：{base_file}")
    for src in config.dns_mapping.sources:
        if src.source.startswith("local:"):
            path = root_dir / src.source.removeprefix("local:")
            if not path.is_file():
                raise FileNotFoundError(f"dns_mapping 引用的本地文件不存在：{path}")

    for asset in config.static_assets.values():
        for entry in asset.files:
            path = root_dir / entry.source
            if not path.is_file():
                raise FileNotFoundError(
                    f"assets.{asset.name} 引用的本地文件不存在：{path}"
                )

    return config
