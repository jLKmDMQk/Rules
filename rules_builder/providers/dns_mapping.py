"""Surge Local DNS Mapping sgmodule builder (formerly Scripts/Others/local-dns-mapping.py)."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rules_builder.config import DnsMappingConfig
from rules_builder.emitters import write_artifact


def _current_utc8_time() -> str:
    now_utc8 = datetime.now(timezone.utc) + timedelta(hours=8)
    return now_utc8.strftime("%Y-%m-%d %H:%M:%S")


def build_dns_mapping(
    config: DnsMappingConfig,
    *,
    root_dir: Path,
    output_dir: Path,
    rng: random.Random | None = None,
    timestamp: str | None = None,
) -> None:
    """Render and write local-dns-mapping.sgmodule from configured domain lists."""
    chooser = rng if rng is not None else random
    updated_at = timestamp if timestamp is not None else _current_utc8_time()

    chunks: list[str] = [
        f"#!name={config.header_name}\n",
        f"#!desc=Last Updated: {updated_at}\n",
        "\n[Host]\n",
        (root_dir / config.base_file).read_text(encoding="utf-8"),
        "\n\n",
    ]

    for source in config.sources:
        if source.source.startswith("generated:"):
            src_path = output_dir / source.source.removeprefix("generated:")
        elif source.source.startswith("local:"):
            src_path = root_dir / source.source.removeprefix("local:")
        else:
            raise ValueError(f"不支持的 DNS 映射来源前缀：{source.source}")

        lines = src_path.read_text(encoding="utf-8").splitlines()
        chunks.append(f"# > {source.name}\n")
        for line in lines:
            domain = line.strip()
            if not domain:
                continue
            chunks.append(f"{domain} = server:{chooser.choice(source.dns)}\n")
            chunks.append(f"*.{domain} = server:{chooser.choice(source.dns)}\n")
        chunks.append("\n")

    write_artifact(output_dir, config.output, "".join(chunks), group=config.group)
    print(f"local-dns-mapping：生成 {config.output}", flush=True)
