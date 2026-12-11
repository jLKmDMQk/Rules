"""Command-line interface for rules_builder."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from rules_builder.pipeline import (
    DNS_MAPPING_TARGET,
    BuildPipeline,
    validate_project,
)
from rules_builder.providers import IP_PROVIDERS


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rules_builder",
        description="Pure-Python declarative ruleset builder",
    )
    parser.add_argument(
        "--root-dir",
        type=Path,
        default=Path.cwd(),
        help="Repository root directory (default: current working directory)",
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=None,
        help="Configuration directory (default: <root-dir>/configs)",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    p_build = subparsers.add_parser("build", help="Build all or selected targets")
    p_build.add_argument(
        "targets",
        nargs="*",
        help="Optional target names to build (default: all targets)",
    )
    p_build.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory (default: <root-dir>/result)",
    )
    p_build.add_argument(
        "--workers",
        type=int,
        default=8,
        help="Max concurrent worker threads (default: 8)",
    )
    p_build.add_argument(
        "--refresh-deps",
        action="store_true",
        help="Re-clone upstream dependency repositories even if already present",
    )
    p_build.add_argument(
        "--skip-deps",
        action="store_true",
        help="Skip cloning upstream dependency repositories (use existing local copies)",
    )
    p_build.add_argument(
        "--mihomo-bin",
        type=Path,
        default=None,
        help="Optional path to mihomo binary for compiling .mrs rulesets (auto-downloaded if absent)",
    )

    subparsers.add_parser("list", help="List all available build targets")
    subparsers.add_parser("validate", help="Validate TOML configs and local file references")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    root_dir: Path = args.root_dir.resolve()
    config_dir: Path = (
        args.config_dir.resolve() if args.config_dir is not None else root_dir / "configs"
    )

    config = validate_project(root_dir, config_dir)

    if args.command == "validate":
        print(
            f"配置校验通过：{len(config.dependencies)} 个依赖仓库，"
            f"{len(IP_PROVIDERS)} 个动态 Provider，"
            f"{len(config.ip_lists)} 个声明式 IP 列表，"
            f"{len(config.sites)} 个站点规则集，1 个 DNS 映射模块，"
            f"{len(config.static_assets)} 个静态产物组。"
        )
        return 0

    if args.command == "list":
        print("IP Providers:")
        for name in IP_PROVIDERS:
            print(f"  - {name}")
        print("Declarative IP Lists:")
        for name in config.ip_lists:
            print(f"  - {name}")
        print("Sites:")
        for name in config.sites:
            print(f"  - {name}")
        print("Derived Modules:")
        print(f"  - {DNS_MAPPING_TARGET}")
        if config.static_assets:
            print("Static Assets:")
            for name in config.static_assets:
                print(f"  - {name}")
        return 0

    if args.command == "build":
        output_dir: Path = (
            args.output_dir.resolve() if args.output_dir is not None else root_dir / "result"
        )
        pipeline = BuildPipeline(
            config,
            root_dir=root_dir,
            output_dir=output_dir,
            max_workers=args.workers,
            mihomo_bin=args.mihomo_bin,
        )
        pipeline.run(
            args.targets or None,
            refresh_deps=args.refresh_deps,
            skip_deps=args.skip_deps,
        )
        return 0

    return 1
