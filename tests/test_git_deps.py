"""Offline integration tests for shallow/sparse Git dependency cloning and retries."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from rules_builder.config import RepoDependency
from rules_builder.core.git_deps import ensure_repo


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _create_local_upstream_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True)
    _git(repo_dir, "init", "-b", "main")
    _git(repo_dir, "config", "user.name", "Test")
    _git(repo_dir, "config", "user.email", "test@example.invalid")
    _git(repo_dir, "config", "uploadpack.allowFilter", "true")

    (repo_dir / "keep").mkdir()
    (repo_dir / "keep/Google FCM.list").write_text("DOMAIN,mtalk.google.com\n", encoding="utf-8")
    (repo_dir / "keep/extra.list").write_text("DOMAIN,extra.example.com\n", encoding="utf-8")
    (repo_dir / "ignored.list").write_text("DOMAIN,ignored.example.com\n", encoding="utf-8")
    _git(repo_dir, "add", ".")
    _git(repo_dir, "commit", "-m", "main commit")

    _git(repo_dir, "checkout", "-b", "release")
    (repo_dir / "cncidr.txt").write_text("IP-CIDR,1.0.1.0/24\n", encoding="utf-8")
    _git(repo_dir, "add", "cncidr.txt")
    _git(repo_dir, "commit", "-m", "release commit")
    _git(repo_dir, "checkout", "main")


class TestGitDeps(unittest.TestCase):
    def test_branch_clone_and_sparse_checkout_with_incremental_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            upstream = root / "upstream"
            _create_local_upstream_repo(upstream)
            workspace = root / "work"
            workspace.mkdir()

            # 1. Shallow clone of a non-default branch.
            release_repo = RepoDependency(
                name="release_demo",
                url=upstream.as_uri(),
                branch="release",
                path="dependence/release_demo",
            )
            cloned_release = ensure_repo(release_repo, workspace)
            self.assertEqual(
                (cloned_release / "cncidr.txt").read_text(encoding="utf-8"),
                "IP-CIDR,1.0.1.0/24\n",
            )

            # 2. Sparse blobless clone of a single file with spaces in its path.
            sparse_repo = RepoDependency(
                name="sparse_demo",
                url=upstream.as_uri(),
                branch="main",
                path="dependence/sparse_demo",
                sparse_paths=("keep/Google FCM.list",),
            )
            cloned_sparse = ensure_repo(sparse_repo, workspace)
            self.assertTrue((cloned_sparse / "keep/Google FCM.list").is_file())
            self.assertFalse((cloned_sparse / "ignored.list").exists())
            self.assertFalse((cloned_sparse / "keep/extra.list").exists())

            # 3. Reusing existing sparse clone after adding a new sparse_path materializes it.
            expanded_sparse = RepoDependency(
                name="sparse_demo",
                url=upstream.as_uri(),
                branch="main",
                path="dependence/sparse_demo",
                sparse_paths=("keep/Google FCM.list", "keep/extra.list"),
            )
            ensure_repo(expanded_sparse, workspace)
            self.assertTrue((cloned_sparse / "keep/extra.list").is_file())
            self.assertFalse((cloned_sparse / "ignored.list").exists())

    def test_clone_retries_and_cleans_partial_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = RepoDependency(
                name="flaky",
                url="https://example.invalid/flaky.git",
                branch="main",
                path="dependence/flaky",
            )
            attempts = 0

            def fake_run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess[bytes]:
                nonlocal attempts
                del check
                attempts += 1
                target = Path(cmd[-1])
                target.mkdir(parents=True, exist_ok=True)
                if attempts < 3:
                    (target / "partial.tmp").write_text("incomplete", encoding="utf-8")
                    raise subprocess.CalledProcessError(128, cmd)
                (target / "ok.list").write_text("ok\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0)

            with (
                mock.patch("rules_builder.core.git_deps.subprocess.run", side_effect=fake_run),
                mock.patch("rules_builder.core.git_deps.sleep") as mock_sleep,
            ):
                cloned = ensure_repo(repo, root, retries=3)

            self.assertEqual(attempts, 3)
            self.assertEqual(mock_sleep.call_count, 2)
            self.assertFalse((cloned / "partial.tmp").exists())
            self.assertTrue((cloned / "ok.list").is_file())


if __name__ == "__main__":
    unittest.main()
