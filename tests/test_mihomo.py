"""Tests for Mihomo classical rule conversion and MRS compilation."""

from __future__ import annotations

import unittest

from rules_builder.core.mihomo import (
    build_mihomo_ruleset,
    convert_port_expr_to_mihomo,
    convert_rule_to_mihomo,
)
from rules_builder.core.surge_ruleset import SurgeRule, extract_from_lines


class TestMihomoRules(unittest.TestCase):
    def test_port_conversion_to_mihomo_ranges(self) -> None:
        self.assertEqual(convert_port_expr_to_mihomo("443"), "443")
        self.assertEqual(convert_port_expr_to_mihomo("80-443"), "80-443")
        self.assertEqual(convert_port_expr_to_mihomo(">=1024"), "1024-65535")
        self.assertEqual(convert_port_expr_to_mihomo(">80"), "81-65535")
        self.assertEqual(convert_port_expr_to_mihomo("<=1023"), "0-1023")
        self.assertEqual(convert_port_expr_to_mihomo("<1024"), "0-1023")
        self.assertIsNone(convert_port_expr_to_mihomo(">65535"))
        self.assertIsNone(convert_port_expr_to_mihomo("<0"))

    def test_surge_to_mihomo_translation_and_filtering(self) -> None:
        raw_lines = [
            "DOMAIN,exact.example.com",
            "DOMAIN-SUFFIX,example.org",
            "DOMAIN-KEYWORD,ignored-kw",
            "DOMAIN-WILDCARD,*.ignored.*",
            "USER-AGENT,AppleNews*",
            "URL-REGEX,https://www.google.com/.*",
            "HOSTNAME-TYPE,SIMPLE",
            "PROCESS-NAME,Telegram Desktop,include-children",
            "DEST-PORT,>=8000",
            "SRC-IP,192.168.1.10",
            "PROTOCOL,UDP",
            "PROTOCOL,QUIC",
            "IP-CIDR,1.1.1.0/25,no-resolve",
            "IP-CIDR,1.1.1.128/25,no-resolve",
            "IP-CIDR6,2606:4700::/32,no-resolve",
            "IP-ASN,AS13335",
            "IP-ASN,UNKNOWN",
            "GEOIP,CN",
            "GEOIP,UNKNOWN",
            "AND,((PROTOCOL,UDP),(DEST-PORT,443))",
            "AND,((PROTOCOL,QUIC),(DEST-PORT,443))",
            "NETWORK,TCP",
        ]
        domains, suffixes, rules = extract_from_lines(raw_lines)
        built = build_mihomo_ruleset(domains=domains, suffixes=suffixes, rules=rules)
        formatted = [r.format() for r in built]
        self.assertEqual(
            formatted,
            [
                "DOMAIN,exact.example.com",
                "DOMAIN-SUFFIX,example.org",
                "PROCESS-NAME,Telegram Desktop",
                "DST-PORT,8000-65535",
                "SRC-IP-CIDR,192.168.1.10/32",
                "NETWORK,TCP",
                "NETWORK,UDP",
                "IP-CIDR,1.1.1.0/24",
                "IP-CIDR6,2606:4700::/32",
                "IP-ASN,13335",
                "GEOIP,CN",
                "AND,((NETWORK,UDP),(DST-PORT,443))",
            ],
        )

    def test_comma_in_process_name_dropped_for_mihomo(self) -> None:
        self.assertIsNone(convert_rule_to_mihomo(SurgeRule("PROCESS-NAME", "App,Inc")))


if __name__ == "__main__":
    unittest.main()
