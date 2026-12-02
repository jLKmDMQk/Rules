"""Tests for domain and IP format emitters."""

from __future__ import annotations

import ipaddress
import tempfile
import unittest
from pathlib import Path

from rules_builder.core.surge_ruleset import SurgeRule
from rules_builder.emitters.domain import (
    render_clash_domain,
    render_clash_ruleset,
    render_common_domain_list,
    render_surge_domain_set,
    render_surge_ruleset,
)
from rules_builder.emitters.ip import (
    render_clash_ipcidr,
    render_routeros_address_list,
    render_smartdns_whitelist,
    write_standard_ip_bundle,
)


class TestEmitters(unittest.TestCase):
    def test_domain_emitters(self) -> None:
        domains = ["exact.example.com"]
        suffixes = ["example.org"]

        self.assertEqual(
            render_surge_domain_set(domains, suffixes),
            "exact.example.com\n.example.org\n",
        )
        self.assertEqual(
            render_common_domain_list(domains, suffixes),
            "exact.example.com\nexample.org\n",
        )
        self.assertEqual(
            render_clash_domain(domains, suffixes),
            '# rule-provider 使用 behavior: domain\n'
            'payload:\n'
            '  - "exact.example.com"\n'
            '  - "+.example.org"\n',
        )
        self.assertEqual(
            render_clash_ruleset([SurgeRule("DOMAIN", "a.com"), SurgeRule("IP-ASN", "13335")]),
            '# rule-provider 使用 behavior: classical\n'
            'payload:\n'
            '  - "DOMAIN,a.com"\n'
            '  - "IP-ASN,13335"\n',
        )
        self.assertEqual(
            render_surge_ruleset([SurgeRule("DOMAIN", "a.com"), SurgeRule("IP-ASN", "13335")]),
            "DOMAIN,a.com\nIP-ASN,13335\n",
        )
        self.assertEqual(
            render_clash_ipcidr(["1.1.1.0/24", "2606:4700::/32"]),
            '# rule-provider 使用 behavior: ipcidr\n'
            'payload:\n'
            '  - "1.1.1.0/24"\n'
            '  - "2606:4700::/32"\n',
        )

    def test_ip_bundle_and_routeros_variants(self) -> None:
        def fake_mrs(behavior: str, yaml_text: str) -> bytes:
            return f"MRS:{behavior}:{len(yaml_text)}".encode()

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            nets = [
                ipaddress.IPv6Network("2606:4700::/32"),
                ipaddress.IPv4Network("1.1.1.0/24"),
            ]
            count = write_standard_ip_bundle(
                out,
                "demo-ip",
                nets,
                group="demo",
                asns=(13335,),
                mrs_compiler=fake_mrs,
            )
            self.assertEqual(count, 2)
            self.assertEqual(
                (out / "list/demo-ip.list").read_text(encoding="utf-8"),
                "1.1.1.0/24\n2606:4700::/32\n",
            )
            self.assertEqual(
                (out / "releases/list/demo/demo-ip.list").read_text(encoding="utf-8"),
                (out / "list/demo-ip.list").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                (out / "surge/demo-ip-ruleset.list").read_text(encoding="utf-8"),
                "IP-CIDR,1.1.1.0/24\nIP-CIDR6,2606:4700::/32\nIP-ASN,13335\n",
            )
            self.assertEqual(
                (out / "releases/surge/demo/demo-ip-ruleset.list").read_text(encoding="utf-8"),
                (out / "surge/demo-ip-ruleset.list").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                (out / "clash/demo-ip.yaml").read_text(encoding="utf-8"),
                '# rule-provider 使用 behavior: ipcidr\n'
                'payload:\n'
                '  - "1.1.1.0/24"\n'
                '  - "2606:4700::/32"\n',
            )
            self.assertEqual(
                (out / "releases/clash/demo/demo-ip.yaml").read_text(encoding="utf-8"),
                (out / "clash/demo-ip.yaml").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                (out / "clash/demo-ip-ruleset.yaml").read_text(encoding="utf-8"),
                '# rule-provider 使用 behavior: classical\n'
                'payload:\n'
                '  - "IP-CIDR,1.1.1.0/24"\n'
                '  - "IP-CIDR6,2606:4700::/32"\n'
                '  - "IP-ASN,13335"\n',
            )
            self.assertEqual(
                (out / "releases/clash/demo/demo-ip-ruleset.yaml").read_text(encoding="utf-8"),
                (out / "clash/demo-ip-ruleset.yaml").read_text(encoding="utf-8"),
            )
            self.assertTrue((out / "clash/demo-ip.mrs").read_bytes().startswith(b"MRS:ipcidr:"))
            self.assertEqual(
                (out / "releases/clash/demo/demo-ip.mrs").read_bytes(),
                (out / "clash/demo-ip.mrs").read_bytes(),
            )
            self.assertFalse((out / "sing-box").exists())
            self.assertIn(
                'add address="1.1.1.0/24" disabled=no list=demo-ip-list',
                (out / "routeros/demo-ip-list.rsc").read_text(encoding="utf-8"),
            )
            self.assertIn(
                "/ipv6 firewall address-list",
                (out / "routeros/demo-ip-list.rsc").read_text(encoding="utf-8"),
            )
            self.assertEqual(
                (out / "releases/routeros/demo/demo-ip-list.rsc").read_text(encoding="utf-8"),
                (out / "routeros/demo-ip-list.rsc").read_text(encoding="utf-8"),
            )

        rsc_v4_only = render_routeros_address_list(
            "china-ip-list", ["1.0.1.0/24"], include_ipv6=False, quote_address=False
        )
        self.assertNotIn("/ipv6", rsc_v4_only)
        self.assertIn("add address=1.0.1.0/24 disabled=no list=china-ip-list", rsc_v4_only)
        self.assertEqual(render_smartdns_whitelist(["1.0.1.0/24"]), "whitelist-ip 1.0.1.0/24\n")


if __name__ == "__main__":
    unittest.main()
