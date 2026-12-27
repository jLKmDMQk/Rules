"""Manage shallow and sparse Git clones of upstream rule repositories."""

from __future__ import annotations

import random
import shutil
import subprocess
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import sleep

from rules_builder.config import RepoDependency

DEFAULT_CLONE_RETRIES = 4
DEFAULT_CLONE_WORKERS = 6


def _sparse_patterns(sparse_paths: tuple[str, ...]) -> list[str]:
    return [f"/{path.lstrip('/')}" for path in sparse_paths]


def _apply_sparse_checkout(target: Path, sparse_paths: tuple[str, ...]) -> None:
    patterns = _sparse_patterns(sparse_paths)
    subprocess.run(
        ["git", "-C", str(target), "sparse-checkout", "set", "--no-cone", "--", *patterns],
        check=True,
    )
    subprocess.run(["git", "-C", str(target), "checkout"], check=True)


def _retry_delay(attempt: int) -> float:
    return float(2 ** (attempt + 1)) + random.uniform(0.0, 1.0)


def ensure_repo(
    repo: RepoDependency,
    root_dir: Path,
    *,
    refresh: bool = False,
    retries: int = DEFAULT_CLONE_RETRIES,
) -> Path:
    """Ensure a shallow (or sparse) clone of the repository exists at root_dir / repo.path."""
    target = root_dir / repo.path
    if target.exists() and refresh:
        shutil.rmtree(target)

    attempts = max(1, retries)
    if target.exists() and any(target.iterdir()):
        if repo.sparse_paths and any(not (target / rel).exists() for rel in repo.sparse_paths):
            if (target / ".git").exists():
                print(f"补齐稀疏检出路径：{repo.name} -> {target}", flush=True)
                for attempt in range(attempts):
                    try:
                        _apply_sparse_checkout(target, repo.sparse_paths)
                        return target
                    except subprocess.CalledProcessError as error:
                        if attempt == attempts - 1:
                            raise
                        delay = _retry_delay(attempt)
                        print(
                            f"稀疏检出失败：{repo.name}，{error}，{delay:.1f} 秒后重试"
                            f"（{attempt + 2}/{attempts}）",
                            flush=True,
                        )
                        sleep(delay)
        print(f"复用已有依赖仓库：{repo.name} -> {target}", flush=True)
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    clone_cmd = ["git", "clone", "--depth=1", "--single-branch"]
    if repo.branch:
        clone_cmd.extend(["--branch", repo.branch])
    if repo.sparse_paths:
        clone_cmd.extend(["--filter=blob:none", "--no-checkout"])
    clone_cmd.extend([repo.url, str(target)])

    branch_note = f" @ {repo.branch}" if repo.branch else ""
    sparse_note = f"（稀疏检出 {len(repo.sparse_paths)} 项）" if repo.sparse_paths else ""
    print(f"正在拉取依赖仓库：{repo.name} ({repo.url}{branch_note}){sparse_note}", flush=True)

    for attempt in range(attempts):
        try:
            subprocess.run(clone_cmd, check=True)
            if repo.sparse_paths:
                _apply_sparse_checkout(target, repo.sparse_paths)
            return target
        except subprocess.CalledProcessError as error:
            if target.exists():
                shutil.rmtree(target)
            if attempt == attempts - 1:
                raise
            delay = _retry_delay(attempt)
            print(
                f"拉取依赖仓库失败：{repo.name}，{error}，{delay:.1f} 秒后重试"
                f"（{attempt + 2}/{attempts}）",
                flush=True,
            )
            sleep(delay)

    raise RuntimeError(f"无法拉取依赖仓库：{repo.name}")


def ensure_repos(
    repos: Iterable[RepoDependency],
    root_dir: Path,
    *,
    refresh: bool = False,
    retries: int = DEFAULT_CLONE_RETRIES,
) -> dict[str, Path]:
    """Ensure all upstream dependency repositories are available concurrently."""
    repo_list = list(repos)
    if not repo_list:
        return {}

    results: dict[str, Path] = {}
    with ThreadPoolExecutor(max_workers=min(DEFAULT_CLONE_WORKERS, len(repo_list))) as executor:
        futures = {
            executor.submit(
                ensure_repo,
                repo,
                root_dir,
                refresh=refresh,
                retries=retries,
            ): repo.name
            for repo in repo_list
        }
        for future, name in futures.items():
            results[name] = future.result()
    return results
