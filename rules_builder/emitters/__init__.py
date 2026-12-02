"""Format emitters for all target clients (Surge, Clash, sing-box, RouterOS, SmartDNS, list)."""

from __future__ import annotations

from pathlib import Path


def write_text_file(path: Path, content: str) -> None:
    """Ensure parent directories exist and write UTF-8 text."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def release_rel_path(rel_path: str, group: str) -> Path:
    """Map `<format>/<filename>` to `releases/<format>/<group>/<filename>`."""
    parts = Path(rel_path).parts
    if len(parts) < 2:
        raise ValueError(f"产物相对路径必须包含格式目录前缀：{rel_path}")
    branch, *rest = parts
    return Path("releases", branch, group, *rest)


def write_artifact(
    output_dir: Path,
    rel_path: str,
    content: str,
    *,
    group: str,
) -> None:
    """Write an artifact to both its legacy flat branch and releases/<format>/<group>/."""
    write_text_file(output_dir / rel_path, content)
    write_text_file(output_dir / release_rel_path(rel_path, group), content)
