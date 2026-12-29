"""Offline unit tests for provider logic and end-to-end BuildPipeline."""

from __future__ import annotations

import ipaddress
import random
import tempfile
import unittest
from pathlib import Path

from rules_builder.config import (
    DnsMappingConfig,
    DnsMappingSource,
    ProjectConfig,
    RepoDependency,
    SiteConfig,
)
from rules_builder.pipeline import BuildPipeline
from rules_builder.providers.apns_ip import is_valid_apns_network
from rules_builder.providers.dns_mapping import build_dns_mapping
from rules_builder.providers.lan_ip import parse_iana_special_registry
from rules_builder.providers.operator_ip import parse_cidrs
from rules_builder.providers.telegram_ip import partition_by_lpm


class TestProviders(unittest.TestCase):
    def test_telegram_lpm_partition_non_overlapping(self) -> None:
        raw_v4 = {
            "sg": [ipaddress.IPv4Network("91.108.56.0/23")],
            "us": [ipaddress.IPv4Network("149.154.172.0/22")],
            "in": [ipaddress.IPv4Network("91.105.192.0/23")],
            "fi": [ipaddress.IPv4Network("185.76.151.0/24")],
            "nl": [ipaddress.IPv4Network("91.108.56.0/22")],
        }
        official_v4 = [
            ipaddress.IPv4Network("91.108.56.0/22"),
            ipaddress.IPv4Network("149.154.172.0/22"),
            ipaddress.IPv4Network("91.105.192.0/23"),
            ipaddress.IPv4Network("185.76.151.0/24"),
        ]
        assigned = partition_by_lpm(raw_v4, official_v4, version=4)
        self.assertEqual(assigned["sg"], [ipaddress.IPv4Network("91.108.56.0/23")])
        self.assertEqual(assigned["nl"], [ipaddress.IPv4Network("91.108.58.0/23")])

    def test_apns_network_validation(self) -> None:
        self.assertTrue(is_valid_apns_network(ipaddress.IPv4Network("17.188.128.0/18")))
        self.assertFalse(is_valid_apns_network(ipaddress.IPv4Network("17.0.0.0/8")))
        self.assertFalse(is_valid_apns_network(ipaddress.IPv4Network("17.253.1.0/24")))
        self.assertFalse(is_valid_apns_network(ipaddress.IPv4Network("8.8.8.0/24")))
        self.assertTrue(is_valid_apns_network(ipaddress.IPv6Network("2620:149:a44::/48")))
        self.assertFalse(is_valid_apns_network(ipaddress.IPv6Network("2620:149::/32")))

    def test_iana_special_registry_parent_skip(self) -> None:
        csv_text = (
            "Address Block,Name,Globally Reachable\n"
            "2001::/23,IETF Protocol Assignments,False\n"
            "2001:3::/32,AMT,True\n"
            "fc00::/7,Unique-Local,False\n"
        )
        nets = parse_iana_special_registry(
            csv_text, ipaddress.IPv6Network, skip_parents_with_global_children=True
        )
        self.assertEqual(nets, [ipaddress.IPv6Network("fc00::/7")])

    def test_operator_parse_cidrs(self) -> None:
        self.assertEqual(
            parse_cidrs("IP-CIDR,1.0.1.0/24,no-resolve\nIP-CIDR,1.0.2.0/23\n", "surge_csv"),
            ["1.0.1.0/24", "1.0.2.0/23"],
        )
        self.assertEqual(parse_cidrs("1.1.0.0/16\n\n2.2.0.0/16\n", "plain"), ["1.1.0.0/16", "2.2.0.0/16"])

    def test_dns_mapping_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "result"
            (root / "Rules").mkdir()
            (out / "list").mkdir(parents=True)
            (root / "Rules/base.list").write_text("dns.alidns.com = 223.5.5.5", encoding="utf-8")
            (out / "list/demo.list").write_text("example.com\n", encoding="utf-8")

            cfg = DnsMappingConfig(
                group="hybrid",
                output="surge/local-dns-mapping.sgmodule",
                header_name="Local DNS Mapping",
                base_file="Rules/base.list",
                depends=(),
                sources=(
                    DnsMappingSource(
                        name="demo",
                        source="generated:list/demo.list",
                        dns=("1.1.1.1", "8.8.8.8"),
                    ),
                ),
            )
            build_dns_mapping(
                cfg,
                root_dir=root,
                output_dir=out,
                rng=random.Random(0),
                timestamp="2026-01-01 00:00:00",
            )
            rendered = (out / "surge/local-dns-mapping.sgmodule").read_text(encoding="utf-8")
            self.assertIn("#!name=Local DNS Mapping\n", rendered)
            self.assertIn("#!desc=Last Updated: 2026-01-01 00:00:00\n", rendered)
            self.assertIn("dns.alidns.com = 223.5.5.5\n\n# > demo\n", rendered)
            self.assertIn("example.com = server:", rendered)
            self.assertIn("*.example.com = server:", rendered)
            self.assertEqual(
                (out / "releases/surge/hybrid/local-dns-mapping.sgmodule").read_text(
                    encoding="utf-8"
                ),
                rendered,
            )

    def test_pipeline_offline_site_build(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Rules").mkdir()
            (root / "Rules/demo.list").write_text(
                "DOMAIN-SUFFIX,demo.com\nDOMAIN,api.demo.com\nPROCESS-NAME,Demo,include-children\nUSER-AGENT,DemoUA*\n",
                encoding="utf-8",
            )
            (root / "Rules/base.list").write_text("a = 1.1.1.1", encoding="utf-8")
            (root / "dependence/domain-list-community/data").mkdir(parents=True)
            (root / "dependence/domain-list-community/data/demo").write_text(
                "demo-extra.com\nblocked.com\n", encoding="utf-8"
            )
            (root / "dependence/domain-list-community/data/blocked").write_text(
                "blocked.com\n", encoding="utf-8"
            )
            (root / "dependence/ios_rule_script").mkdir(parents=True)

            cfg = ProjectConfig(
                dependencies={
                    "domain-list-community": RepoDependency(
                        name="domain-list-community",
                        url="https://example.invalid/dlc.git",
                        path="dependence/domain-list-community",
                    ),
                    "ios_rule_script": RepoDependency(
                        name="ios_rule_script",
                        url="https://example.invalid/irs.git",
                        path="dependence/ios_rule_script",
                    ),
                },
                ip_lists={},
                sites={
                    "demo": SiteConfig(
                        name="demo",
                        group="demo",
                        rule_sets=("local:Rules/demo.list",),
                        geosite=("demo@all",),
                        excluded_geosite=("blocked@all",),
                        outputs={
                            "surge_domain": "surge/demo-domain.list",
                            "surge_ruleset": "surge/demo-ruleset.list",
                            "list": "list/demo-site.list",
                            "clash_domain": "clash/demo-domain.yaml",
                            "clash_domain_mrs": "clash/demo-domain.mrs",
                            "clash_ruleset": "clash/demo-ruleset.yaml",
                        },
                    )
                },
                dns_mapping=DnsMappingConfig(
                    group="hybrid",
                    output="surge/local-dns-mapping.sgmodule",
                    header_name="Test",
                    base_file="Rules/base.list",
                    depends=(),
                    sources=(),
                ),
            )

            out = root / "result"
            pipeline = BuildPipeline(
                cfg,
                root_dir=root,
                output_dir=out,
                max_workers=2,
                mrs_compiler=lambda behavior, yml: f"MRS:{behavior}:{len(yml)}".encode(),
            )
            pipeline.run(targets=["demo"], skip_deps=True)

            self.assertEqual(
                (out / "surge/demo-domain.list").read_text(encoding="utf-8"),
                ".demo-extra.com\n.demo.com\n",
            )
            self.assertEqual(
                (out / "releases/surge/demo/demo-domain.list").read_text(encoding="utf-8"),
                ".demo-extra.com\n.demo.com\n",
            )
            self.assertEqual(
                (out / "surge/demo-ruleset.list").read_text(encoding="utf-8"),
                "DOMAIN-SUFFIX,demo-extra.com\nDOMAIN-SUFFIX,demo.com\nUSER-AGENT,DemoUA*\nPROCESS-NAME,Demo,include-children\n",
            )
            self.assertEqual(
                (out / "clash/demo-ruleset.yaml").read_text(encoding="utf-8"),
                '# rule-provider 使用 behavior: classical\n'
                'payload:\n'
                '  - "DOMAIN-SUFFIX,demo-extra.com"\n'
                '  - "DOMAIN-SUFFIX,demo.com"\n'
                '  - "PROCESS-NAME,Demo"\n',
            )
            self.assertEqual(
                (out / "releases/clash/demo/demo-ruleset.yaml").read_text(encoding="utf-8"),
                (out / "clash/demo-ruleset.yaml").read_text(encoding="utf-8"),
            )
            self.assertTrue((out / "clash/demo-domain.mrs").read_bytes().startswith(b"MRS:domain:"))
            self.assertEqual(
                (out / "releases/clash/demo/demo-domain.mrs").read_bytes(),
                (out / "clash/demo-domain.mrs").read_bytes(),
            )

    def test_github_sharepoint_and_operator_release_mirror(self) -> None:
        from rules_builder.config import IpListConfig
        from rules_builder.providers import github_ip, operator_ip, sharepoint

        class FakeHttp:
            def fetch_json(self, url: str, **_kwargs: object) -> object:
                if "api.github.com/meta" in url:
                    return {
                        "web": ["192.30.252.0/22", "2606:50c0:8000::/48"],
                        "api": ["140.82.112.0/20"],
                        "git": ["140.82.112.0/20"],
                        "hooks": ["192.30.252.0/22"],
                    }
                if "endpoints/worldwide" in url:
                    return [{"id": 31, "ips": ["13.107.136.0/22", "2620:1ec:8f8::/46"], "urls": ["*.sharepoint.com"]}]
                if "endpoints/China" in url:
                    return [{"id": 4, "ips": ["40.73.0.0/16"], "urls": ["*.sharepoint.cn"]}]
                raise AssertionError(f"Unexpected JSON URL: {url}")

            def fetch_text(self, url: str, **_kwargs: object) -> str:
                if "cncidr" in url:
                    return "IP-CIDR,1.0.1.0/24\nIP-CIDR,1.0.2.0/23\n"
                raise AssertionError(f"Unexpected text URL: {url}")

        fake = FakeHttp()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            github_ip.run(fake, out)  # type: ignore[arg-type]
            self.assertEqual(
                (out / "routeros/github-ip-list.rsc").read_text(encoding="utf-8"),
                (out / "releases/routeros/github/github-ip-list.rsc").read_text(encoding="utf-8"),
            )

            sharepoint.run(fake, out)  # type: ignore[arg-type]
            self.assertEqual(
                (out / "routeros/sharepoint-ip-list.rsc").read_text(encoding="utf-8"),
                (out / "releases/routeros/sharepoint/sharepoint-ip-list.rsc").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                (out / "list/sharepoint-domain.list").read_text(encoding="utf-8"),
                (out / "releases/list/sharepoint/sharepoint-domain.list").read_text(encoding="utf-8"),
            )

            cfg = IpListConfig(
                name="china-ip",
                group="hybrid",
                source="https://example.invalid/cncidr.txt",
                format="surge_csv",
                address_list="china-ip-list",
                outputs={
                    "list": "list/china-ip.list",
                    "smartdns": "smartdns/whitelist-ip.conf",
                    "clash_ipcidr": "clash/china-ip.yaml",
                    "clash_ipcidr_mrs": "clash/china-ip.mrs",
                    "clash_ruleset": "clash/china-ip-ruleset.yaml",
                    "routeros": "routeros/china-ip-list.rsc",
                },
            )
            operator_ip.build_ip_list(
                cfg,
                fake,  # type: ignore[arg-type]
                out,
                mrs_compiler=lambda behavior, yml: f"MRS:{behavior}:{len(yml)}".encode(),
            )
            self.assertEqual(
                (out / "smartdns/whitelist-ip.conf").read_text(encoding="utf-8"),
                (out / "releases/smartdns/hybrid/whitelist-ip.conf").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                (out / "clash/china-ip.yaml").read_text(encoding="utf-8"),
                (out / "releases/clash/hybrid/china-ip.yaml").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                (out / "clash/china-ip-ruleset.yaml").read_text(encoding="utf-8"),
                (out / "releases/clash/hybrid/china-ip-ruleset.yaml").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                (out / "clash/china-ip.mrs").read_bytes(),
                (out / "releases/clash/hybrid/china-ip.mrs").read_bytes(),
            )
            self.assertEqual(
                (out / "routeros/china-ip-list.rsc").read_text(encoding="utf-8"),
                (out / "releases/routeros/hybrid/china-ip-list.rsc").read_text(encoding="utf-8"),
            )

            # Repo-backed IP list source must read locally without HTTP calls.
            repo_dir = out / "repo_china_op"
            repo_dir.mkdir()
            (repo_dir / "unicom.txt").write_text("1.1.8.0/24\n", encoding="utf-8")
            repo_cfg = IpListConfig(
                name="unicom_cnc-ip",
                group="unicom",
                source="china_operator_ip:unicom.txt",
                format="plain",
                address_list="unicom_cnc-ip-list",
                outputs={"routeros": "routeros/unicom_cnc-ip-list.rsc"},
            )
            operator_ip.build_ip_list(
                repo_cfg,
                fake,  # type: ignore[arg-type]
                out,
                repo_dirs={"china_operator_ip": repo_dir},
            )
            self.assertIn(
                "add address=1.1.8.0/24 disabled=no list=unicom_cnc-ip-list",
                (out / "routeros/unicom_cnc-ip-list.rsc").read_text(encoding="utf-8"),
            )

    def test_ai_ip_reads_local_botocore_partitions(self) -> None:
        from rules_builder.providers import ai_ip

        class FakeAiHttp:
            def fetch_text(self, url: str, **_kwargs: object) -> str:
                assert url == ai_ip.ANTHROPIC_DOCS_URL
                return (
                    "## Inbound IP addresses\n"
                    "### IPv4\n"
                    "- `160.79.104.0/23`\n"
                    "### IPv6\n"
                    "- `2607:6bc0::/48`\n"
                    "## Outbound IP addresses\n"
                    "### IPv4\n"
                    "- `160.79.104.0/23`\n"
                    "### IPv6\n"
                    "- `2607:6bc0::/48`\n"
                    "Endpoint: `aws-{region}.anthropic.com`\n"
                )

            def fetch_json(self, url: str, **_kwargs: object) -> object:
                if url == ai_ip.AWS_IP_RANGES_URL:
                    return {
                        "prefixes": [{"region": "us-east-1"}, {"region": "cn-north-1"}],
                        "ipv6_prefixes": [],
                    }
                raise AssertionError(f"Should not fetch remote partitions.json: {url}")

            def resolve_doh(self, hostname: str, **_kwargs: object) -> tuple[set[ipaddress.IPv4Address], set[ipaddress.IPv6Address]]:
                self.assert_host = hostname
                return {ipaddress.IPv4Address("52.1.2.3")}, set()

        with tempfile.TemporaryDirectory() as tmp:
            partitions_file = Path(tmp) / "botocore/data/partitions.json"
            partitions_file.parent.mkdir(parents=True)
            partitions_file.write_text(
                '{"partitions": [{"id": "aws", "regionRegex": "^(us|eu|ap)-[a-z]+-[0-9]+$"}]}',
                encoding="utf-8",
            )
            nets = ai_ip.anthropic_networks(
                FakeAiHttp(),  # type: ignore[arg-type]
                partitions_path=partitions_file,
            )
            self.assertIn(ipaddress.IPv4Network("52.1.2.3/32"), nets)
            self.assertIn(ipaddress.IPv4Network("160.79.104.0/23"), nets)

    def test_pipeline_site_to_site_dag_ordering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Rules").mkdir()
            (root / "Rules/base.list").write_text("a = 1.1.1.1", encoding="utf-8")
            (root / "Rules/parent.list").write_text("DOMAIN-SUFFIX,parent.cn\n", encoding="utf-8")
            (root / "dependence/domain-list-community/data").mkdir(parents=True)
            (root / "dependence/ios_rule_script").mkdir(parents=True)

            cfg = ProjectConfig(
                dependencies={
                    "domain-list-community": RepoDependency(
                        name="domain-list-community",
                        url="https://example.invalid/dlc.git",
                        path="dependence/domain-list-community",
                    ),
                    "ios_rule_script": RepoDependency(
                        name="ios_rule_script",
                        url="https://example.invalid/irs.git",
                        path="dependence/ios_rule_script",
                    ),
                },
                ip_lists={},
                sites={
                    "child": SiteConfig(
                        name="child",
                        group="hybrid",
                        depends=("parent",),
                        domain_lists=("generated:surge/parent-domain.list",),
                        outputs={"surge_domain": "surge/child-domain.list"},
                    ),
                    "parent": SiteConfig(
                        name="parent",
                        group="hybrid",
                        rule_sets=("local:Rules/parent.list",),
                        outputs={"surge_domain": "surge/parent-domain.list"},
                    ),
                },
                dns_mapping=DnsMappingConfig(
                    group="hybrid",
                    output="surge/local-dns-mapping.sgmodule",
                    header_name="Test",
                    base_file="Rules/base.list",
                    depends=(),
                    sources=(),
                ),
            )
            out = root / "result"
            pipeline = BuildPipeline(cfg, root_dir=root, output_dir=out, max_workers=2)
            # Requesting only 'child' must automatically build 'parent' in wave 1 first.
            pipeline.run(targets=["child"], skip_deps=True)
            self.assertEqual(
                (out / "surge/child-domain.list").read_text(encoding="utf-8"),
                ".parent.cn\n",
            )
            self.assertEqual(
                (out / "releases/surge/hybrid/child-domain.list").read_text(encoding="utf-8"),
                ".parent.cn\n",
            )

    def test_cloudflare_excludes_jdcloud_cn_cidrs(self) -> None:
        from rules_builder.providers import cloudflare_ip

        class FakeCloudflareHttp:
            def fetch_json(self, url: str, **_kwargs: object) -> object:
                assert "networks=jdcloud" in url
                return {
                    "success": True,
                    "result": {
                        "ipv4_cidrs": ["198.41.128.0/17", "104.16.0.0/13"],
                        "ipv6_cidrs": ["2400:cb00::/32", "2606:4700::/32"],
                        "jdcloud_cidrs": [
                            "198.41.130.16/28",
                            "14.204.96.224/27",
                            "2400:cb00:164:0:1000::/68",
                            "240e:940:e009:14e:1000::/68",
                        ],
                    },
                }

        v4, v6 = cloudflare_ip.cloudflare_networks(FakeCloudflareHttp())  # type: ignore[arg-type]
        cn_v4 = ipaddress.IPv4Network("198.41.130.16/28")
        cn_v6 = ipaddress.IPv6Network("2400:cb00:164:0:1000::/68")
        self.assertFalse(any(net.overlaps(cn_v4) for net in v4))
        self.assertFalse(any(net.overlaps(cn_v6) for net in v6))
        self.assertIn(ipaddress.IPv4Network("104.16.0.0/13"), v4)
        self.assertIn(ipaddress.IPv6Network("2606:4700::/32"), v6)

    def test_meta_ip_collapses_and_validates_bgp_prefixes(self) -> None:
        from rules_builder.providers import meta_ip

        class FakeMetaHttp:
            def fetch_json(self, url: str, **_kwargs: object) -> object:
                if "ris-prefixes" in url and "resource=AS32934" in url:
                    return {
                        "status": "ok",
                        "data": {
                            "prefixes": {
                                "v4": {"originating": ["57.144.0.0/14", "157.240.0.0/17"]},
                                "v6": {"originating": ["2a03:2880::/32"]},
                            }
                        },
                    }
                if "ris-prefixes" in url and "resource=AS63293" in url:
                    return {
                        "status": "ok",
                        "data": {
                            "prefixes": {
                                "v4": {"originating": ["157.240.1.0/24", "129.134.130.0/24"]},
                                "v6": {"originating": ["2a03:2887:ff00::/48"]},
                            }
                        },
                    }
                raise AssertionError(f"unexpected url: {url}")

        v4, v6 = meta_ip.meta_networks(FakeMetaHttp())  # type: ignore[arg-type]
        self.assertEqual(
            v4,
            [
                ipaddress.IPv4Network("57.144.0.0/14"),
                ipaddress.IPv4Network("129.134.130.0/24"),
                ipaddress.IPv4Network("157.240.0.0/17"),
            ],
        )
        self.assertEqual(
            v6,
            [
                ipaddress.IPv6Network("2a03:2880::/32"),
                ipaddress.IPv6Network("2a03:2887:ff00::/48"),
            ],
        )
        with self.assertRaises(ValueError):
            meta_ip.parse_meta_network("10.0.0.0/8", 32934)
        with self.assertRaises(ValueError):
            meta_ip.parse_meta_network("57.0.0.0/8", 32934)

    def test_telegram_ip_falls_back_when_ripestat_unavailable(self) -> None:
        from rules_builder.providers import telegram_ip

        ip_guide_payloads = {
            62014: (["91.108.56.0/23"], ["2001:b28:f23f::/48"]),
            59930: (["149.154.172.0/22"], ["2001:b28:f23d::/48"]),
            44907: (["91.108.20.0/22"], ["2001:b28:f23c::/48"]),
            211157: (["91.105.192.0/23"], ["2a0a:f280::/32"]),
            62041: (["91.108.56.0/22"], ["2001:67c:4e8::/48"]),
        }

        class FakeTelegramHttp:
            def fetch_text(self, url: str, **_kwargs: object) -> str:
                assert url == telegram_ip.TELEGRAM_CIDR_URL
                return (
                    "91.108.56.0/22\n"
                    "149.154.172.0/22\n"
                    "91.108.20.0/22\n"
                    "91.105.192.0/23\n"
                    "2001:b28:f23f::/48\n"
                    "2001:b28:f23d::/48\n"
                    "2001:b28:f23c::/48\n"
                    "2a0a:f280::/32\n"
                    "2001:67c:4e8::/48\n"
                )

            def fetch_json(self, url: str, **_kwargs: object) -> object:
                if "stat.ripe.net" in url:
                    raise TimeoutError("RIPEstat outage")
                for asn, (v4, v6) in ip_guide_payloads.items():
                    if url == f"https://ip.guide/AS{asn}":
                        return {"asn": asn, "routes": {"v4": v4, "v6": v6}}
                raise AssertionError(f"unexpected url: {url}")

        (all_v4, all_v6), regional_v4, regional_v6 = telegram_ip.collect_telegram_networks(
            FakeTelegramHttp()  # type: ignore[arg-type]
        )
        self.assertEqual(regional_v4["sg"], [ipaddress.IPv4Network("91.108.56.0/23")])
        self.assertEqual(regional_v4["nl"], [ipaddress.IPv4Network("91.108.58.0/23")])
        self.assertEqual(regional_v6["fi"], [ipaddress.IPv6Network("2a0a:f280::/32")])
        self.assertIn(ipaddress.IPv4Network("91.108.56.0/22"), all_v4)
        self.assertIn(ipaddress.IPv6Network("2a0a:f280::/32"), all_v6)

    def test_pipeline_static_assets_build(self) -> None:
        from rules_builder.config import StaticAssetConfig, StaticAssetFile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Assets/surge/jd_price").mkdir(parents=True)
            (root / "Assets/surge/jd_price/jd_price.js").write_text("// js\n", encoding="utf-8")
            (root / "Assets/surge/jd_price/jd_price.sgmodule").write_text(
                "#!name=Test\n", encoding="utf-8"
            )
            (root / "Rules").mkdir()
            (root / "Rules/base.list").write_text("a = 1.1.1.1", encoding="utf-8")

            cfg = ProjectConfig(
                dependencies={},
                ip_lists={},
                sites={},
                dns_mapping=DnsMappingConfig(
                    group="hybrid",
                    output="surge/local-dns-mapping.sgmodule",
                    header_name="Test",
                    base_file="Rules/base.list",
                    depends=(),
                    sources=(),
                ),
                static_assets={
                    "jd_price": StaticAssetConfig(
                        name="jd_price",
                        format="surge",
                        group="jd_price",
                        mirror_flat=False,
                        files=(
                            StaticAssetFile(
                                source="Assets/surge/jd_price/jd_price.js",
                                output="jd_price.js",
                            ),
                            StaticAssetFile(
                                source="Assets/surge/jd_price/jd_price.sgmodule",
                                output="jd_price.sgmodule",
                            ),
                        ),
                    ),
                    "mirrored": StaticAssetConfig(
                        name="mirrored",
                        format="surge",
                        group="demo",
                        mirror_flat=True,
                        files=(
                            StaticAssetFile(
                                source="Assets/surge/jd_price/jd_price.sgmodule",
                                output="demo.sgmodule",
                            ),
                        ),
                    ),
                },
            )

            out = root / "result"
            pipeline = BuildPipeline(cfg, root_dir=root, output_dir=out)
            pipeline.run(targets=["jd_price", "mirrored"], skip_deps=True)

            self.assertEqual(
                (out / "releases/surge/jd_price/jd_price.js").read_text(encoding="utf-8"),
                "// js\n",
            )
            self.assertEqual(
                (out / "releases/surge/jd_price/jd_price.sgmodule").read_text(encoding="utf-8"),
                "#!name=Test\n",
            )
            self.assertFalse((out / "surge/jd_price.js").exists())
            self.assertEqual(
                (out / "releases/surge/demo/demo.sgmodule").read_text(encoding="utf-8"),
                "#!name=Test\n",
            )
            self.assertEqual(
                (out / "surge/demo.sgmodule").read_text(encoding="utf-8"),
                "#!name=Test\n",
            )


if __name__ == "__main__":
    unittest.main()
