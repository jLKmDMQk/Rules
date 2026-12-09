"""Tests for TOML configuration loading and validation."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from rules_builder.config import load_config
from rules_builder.pipeline import validate_project
from rules_builder.providers import IP_PROVIDERS

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestConfig(unittest.TestCase):
    def test_real_project_configs_valid(self) -> None:
        config = validate_project(REPO_ROOT, REPO_ROOT / "configs")
        self.assertIn("domain-list-community", config.dependencies)
        self.assertIn("ios_rule_script", config.dependencies)
        self.assertEqual(len(config.ip_lists), 4)
        self.assertEqual(len(config.sites), 25)
        self.assertEqual(config.dns_mapping.output, "surge/local-dns-mapping.sgmodule")
        self.assertEqual(config.dns_mapping.group, "hybrid")
        self.assertEqual(config.sites["china"].group, "hybrid")
        self.assertEqual(config.sites["overseas"].group, "hybrid")
        self.assertEqual(config.sites["alibaba"].group, "alibaba")
        self.assertEqual(config.sites["tencent"].group, "tencent")
        self.assertEqual(config.sites["360"].group, "qihoo")
        self.assertEqual(config.sites["meta"].group, "meta")
        self.assertEqual(config.sites["muse"].group, "muse")

    def test_duplicate_output_path_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "dependencies.toml").write_text("[repos]\n", encoding="utf-8")
            (cfg / "ip_lists.toml").write_text("[ip_lists]\n", encoding="utf-8")
            (cfg / "sites.toml").write_text(
                """
[sites.a]
group = "a"
geosite = ["apple"]
[sites.a.outputs]
list = "list/dup.list"

[sites.b]
group = "b"
geosite = ["google"]
[sites.b.outputs]
list = "list/dup.list"
""",
                encoding="utf-8",
            )
            (cfg / "dns_mapping.toml").write_text(
                """
group = "hybrid"
output = "surge/dns.sgmodule"
header_name = "Test"
base_file = "Rules/local-dns-mapping.list"
depends = []
[[sources]]
name = "x"
source = "local:Rules/lan.list"
dns = ["system"]
""",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "输出路径冲突"):
                load_config(cfg, known_providers=frozenset(IP_PROVIDERS))

    def test_invalid_source_prefix_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "dependencies.toml").write_text("[repos]\n", encoding="utf-8")
            (cfg / "ip_lists.toml").write_text("[ip_lists]\n", encoding="utf-8")
            (cfg / "sites.toml").write_text(
                """
[sites.a]
group = "a"
rule_sets = ["unknown:foo.list"]
[sites.a.outputs]
list = "list/a.list"
""",
                encoding="utf-8",
            )
            (cfg / "dns_mapping.toml").write_text(
                """
group = "hybrid"
output = "surge/dns.sgmodule"
header_name = "Test"
base_file = "Rules/local-dns-mapping.list"
depends = []
[[sources]]
name = "x"
source = "local:Rules/lan.list"
dns = ["system"]
""",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "无效数据源前缀"):
                load_config(cfg, known_providers=frozenset(IP_PROVIDERS))

    def test_unknown_dependency_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "dependencies.toml").write_text("[repos]\n", encoding="utf-8")
            (cfg / "ip_lists.toml").write_text("[ip_lists]\n", encoding="utf-8")
            (cfg / "sites.toml").write_text(
                """
[sites.a]
group = "a"
depends = ["nonexistent-provider"]
geosite = ["apple"]
[sites.a.outputs]
list = "list/a.list"
""",
                encoding="utf-8",
            )
            (cfg / "dns_mapping.toml").write_text(
                """
group = "hybrid"
output = "surge/dns.sgmodule"
header_name = "Test"
base_file = "Rules/local-dns-mapping.list"
depends = []
[[sources]]
name = "x"
source = "local:Rules/lan.list"
dns = ["system"]
""",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "依赖未知目标"):
                load_config(cfg, known_providers=frozenset(IP_PROVIDERS))

    def test_invalid_group_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "dependencies.toml").write_text("[repos]\n", encoding="utf-8")
            (cfg / "ip_lists.toml").write_text("[ip_lists]\n", encoding="utf-8")
            (cfg / "sites.toml").write_text(
                """
[sites.a]
group = "../escape"
geosite = ["apple"]
[sites.a.outputs]
list = "list/a.list"
""",
                encoding="utf-8",
            )
            (cfg / "dns_mapping.toml").write_text(
                """
group = "hybrid"
output = "surge/dns.sgmodule"
header_name = "Test"
base_file = "Rules/local-dns-mapping.list"
depends = []
[[sources]]
name = "x"
source = "local:Rules/lan.list"
dns = ["system"]
""",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "group 必须为"):
                load_config(cfg, known_providers=frozenset(IP_PROVIDERS))

    def test_cyclic_site_dependency_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "dependencies.toml").write_text("[repos]\n", encoding="utf-8")
            (cfg / "ip_lists.toml").write_text("[ip_lists]\n", encoding="utf-8")
            (cfg / "sites.toml").write_text(
                """
[sites.a]
group = "a"
depends = ["b"]
geosite = ["apple"]
[sites.a.outputs]
list = "list/a.list"

[sites.b]
group = "b"
depends = ["a"]
geosite = ["google"]
[sites.b.outputs]
list = "list/b.list"
""",
                encoding="utf-8",
            )
            (cfg / "dns_mapping.toml").write_text(
                """
group = "hybrid"
output = "surge/dns.sgmodule"
header_name = "Test"
base_file = "Rules/local-dns-mapping.list"
depends = []
[[sources]]
name = "x"
source = "local:Rules/lan.list"
dns = ["system"]
""",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "循环依赖"):
                load_config(cfg, known_providers=frozenset(IP_PROVIDERS))

    def test_invalid_allowed_cctld_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "dependencies.toml").write_text("[repos]\n", encoding="utf-8")
            (cfg / "ip_lists.toml").write_text("[ip_lists]\n", encoding="utf-8")
            (cfg / "sites.toml").write_text(
                """
[sites.a]
group = "a"
geosite = ["apple"]
allowed_cctlds = ["china"]
[sites.a.outputs]
list = "list/a.list"
""",
                encoding="utf-8",
            )
            (cfg / "dns_mapping.toml").write_text(
                """
group = "hybrid"
output = "surge/dns.sgmodule"
header_name = "Test"
base_file = "Rules/local-dns-mapping.list"
depends = []
[[sources]]
name = "x"
source = "local:Rules/lan.list"
dns = ["system"]
""",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "allowed_cctlds"):
                load_config(cfg, known_providers=frozenset(IP_PROVIDERS))


if __name__ == "__main__":
    unittest.main()
