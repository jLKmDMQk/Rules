"""Manage shallow Git clones of upstream rule repositories."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rules_builder.config import RepoDependency


def ensure_repo(repo: RepoDependency, root_dir: Path, *, refresh: bool = False) -> Path:
    """Ensure a shallow clone of the repository exists at root_dir / repo.path."""
    target = root_dir / repo.path
    if target.exists() and refresh:
        shutil.rmtree(target)

    if target.exists() and any(target.iterdir()):
        print(f"复用已有依赖仓库：{repo.name} -> {target}", flush=True)
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    print(f"正在拉取依赖仓库：{repo.name} ({repo.url})", flush=True)
    subprocess.run(
        ["git", "clone", "--depth=1", repo.url, str(target)],
        check=True,
    )
    return target


def ensure_repos(
    repos: Iterable[RepoDependency],
    root_dir: Path,
    *,
    refresh: bool = False,
) -> dict[str, Path]:
    """Ensure all upstream dependency repositories are available concurrently."""
    repo_list = list(repos)
    if not repo_list:
        return {}

    results: dict[str, Path] = {}
    with ThreadPoolExecutor(max_workers=min(4, len(repo_list))) as executor:
        futures = {
            executor.submit(ensure_repo, repo, root_dir, refresh=refresh): repo.name
            for repo in repo_list
        }
        for future, name in futures.items():
            results[name] = future.result()
    return results
