"""Tests for Surge RULE-SET parser, domain deduplicator, and builder."""

from __future__ import annotations

import unittest

from rules_builder.core.surge_ruleset import (
    DEFAULT_EXCLUDED_RULE_TYPES,
    build_ruleset,
    dedupe_domains,
    extract_from_lines,
    filter_excluded_domains,
    parse_domain_list_lines,
    parse_rule,
)


class TestSurgeRuleset(unittest.TestCase):
    def test_parse_aliases_and_strip_options(self) -> None:
        r1 = parse_rule("  - 'HOST-SUFFIX,Example.COM.,no-resolve' # trailing comment")
        self.assertIsNotNone(r1)
        assert r1 is not None
        self.assertEqual(r1.format(), "DOMAIN-SUFFIX,example.com")

        r2 = parse_rule("IP6-CIDR,2001:db8::1/32,no-resolve,extended-matching")
        self.assertIsNotNone(r2)
        assert r2 is not None
        self.assertEqual(r2.format(), "IP-CIDR6,2001:db8::/32")

        r3 = parse_rule("PROCESS-NAME,Telegram Desktop,include-children,no-resolve")
        self.assertIsNotNone(r3)
        assert r3 is not None
        self.assertEqual(r3.format(), "PROCESS-NAME,Telegram Desktop,include-children")

        r4 = parse_rule("IP-ASN,AS13335,no-resolve")
        self.assertIsNotNone(r4)
        assert r4 is not None
        self.assertEqual(r4.format(), "IP-ASN,13335")

        self.assertIsNone(parse_rule("FINAL,DIRECT"))

    def test_parse_logical_rules(self) -> None:
        rule = parse_rule("AND,((PROTOCOL,UDP),(DEST-PORT,443))")
        self.assertIsNotNone(rule)
        assert rule is not None
        self.assertEqual(rule.format(), "AND,((PROTOCOL,UDP),(DEST-PORT,443))")

    def test_dedupe_domains_subsumption(self) -> None:
        domains, suffixes = dedupe_domains(
            domains=["a.example.com", "example.com", "keep.org"],
            suffixes=["sub.example.com", "example.com", "other.net"],
        )
        self.assertEqual(domains, ["keep.org"])
        self.assertEqual(suffixes, ["example.com", "other.net"])

    def test_parse_domain_list_lines_and_exclusions(self) -> None:
        raw_lines = [
            "# header",
            "api.apple.com // inline comment",
            ".apple.com",
            "keep.example.org ; semi comment",
            ".keep.net",
        ]
        domains, suffixes = parse_domain_list_lines(raw_lines)
        self.assertEqual(domains, ["api.apple.com", "keep.example.org"])
        self.assertEqual(suffixes, ["apple.com", "keep.net"])

        kept_d, kept_s = filter_excluded_domains(
            domains, suffixes, excluded_domains=set(), excluded_suffixes={"apple.com"}
        )
        self.assertEqual(kept_d, ["keep.example.org"])
        self.assertEqual(kept_s, ["keep.net"])

    def test_build_ruleset_filters_collapses_and_orders(self) -> None:
        lines = [
            "DOMAIN-KEYWORD,google",
            "DOMAIN-WILDCARD,*.google.*",
            "DOMAIN,sub.example.com",
            "DOMAIN-SUFFIX,example.com",
            "DOMAIN-SUFFIX,excluded.com",
            "IP-CIDR,1.1.1.0/25,no-resolve",
            "IP-CIDR,1.1.1.128/25,no-resolve",
            "PROCESS-NAME,DemoApp",
        ]
        domains, suffixes, rules = extract_from_lines(lines)
        built = build_ruleset(
            domains=domains,
            suffixes=suffixes,
            rules=rules,
            excluded_suffixes={"excluded.com"},
            excluded_types=DEFAULT_EXCLUDED_RULE_TYPES,
        )
        self.assertEqual(
            [r.format() for r in built],
            [
                "DOMAIN-SUFFIX,example.com",
                "PROCESS-NAME,DemoApp",
                "IP-CIDR,1.1.1.0/24",
            ],
        )

    def test_upstream_format_compatibility_bom_clash_yaml_and_qx(self) -> None:
        # UTF-8 BOM + Clash classical YAML
        bom_yaml = [
            "\ufeffpayload:",
            "  - PROCESS-NAME,com.google.android.gms",
            "  - DOMAIN-SUFFIX,google.com",
        ]
        d, s, rules = extract_from_lines(bom_yaml)
        self.assertEqual(d, [])
        self.assertEqual(s, ["google.com"])
        self.assertEqual(
            [r.format() for r in rules],
            ["PROCESS-NAME,com.google.android.gms", "DOMAIN-SUFFIX,google.com"],
        )

        # Clash behavior: domain & ipcidr YAML in extract_from_lines
        clash_domain_yaml = [
            "\ufeffpayload:",
            "  - '+.a1.mzstatic.com'",
            "  - '.icloud.com'",
            "  - 'api.example.com'",
            "  - '1.1.1.0/24'",
            "  - '2606:4700::/32'",
            "  - 'not a valid domain'",
        ]
        d2, s2, rules2 = extract_from_lines(clash_domain_yaml)
        self.assertEqual(d2, ["api.example.com"])
        self.assertEqual(s2, ["a1.mzstatic.com", "icloud.com"])
        self.assertEqual(
            [r.format() for r in rules2],
            [
                "DOMAIN-SUFFIX,a1.mzstatic.com",
                "DOMAIN-SUFFIX,icloud.com",
                "DOMAIN,api.example.com",
                "IP-CIDR,1.1.1.0/24",
                "IP-CIDR6,2606:4700::/32",
            ],
        )

        # Clash behavior: domain YAML in parse_domain_list_lines
        d3, s3 = parse_domain_list_lines(
            [
                "\ufeffpayload:",
                "  - '+.example.org'",
                "  - '.sub.net'",
                "  - 'exact.com'",
            ]
        )
        self.assertEqual(d3, ["exact.com"])
        self.assertEqual(s3, ["example.org", "sub.net"])

        # Quantumult X lowercase with trailing policy name
        qx_lines = [
            "host-suffix,aaplimg.com,Apple",
            "host,exact.apple.com,Apple",
            "user-agent,QIYI*,iQiyi",
            "ip6-cidr,2001:db8::/32,Direct",
            "host-suffix,Domestic Media.cc,Domestic Media",
        ]
        d4, s4, rules4 = extract_from_lines(qx_lines)
        self.assertEqual(d4, ["exact.apple.com"])
        self.assertEqual(s4, ["aaplimg.com"])
        self.assertEqual(
            [r.format() for r in rules4],
            [
                "DOMAIN-SUFFIX,aaplimg.com",
                "DOMAIN,exact.apple.com",
                "USER-AGENT,QIYI*",
                "IP-CIDR6,2001:db8::/32",
            ],
        )

    def test_domain_normalization_idna_and_invalid_entries(self) -> None:
        from rules_builder.core.surge_ruleset import normalize_domain

        # Unicode IDNs normalize to RFC 5890 ASCII punycode and deduplicate with punycode twins
        self.assertEqual(normalize_domain("万网.cn", is_suffix=True), "xn--chqp51j.cn")
        self.assertEqual(
            normalize_domain("はじめよう.みんな", is_suffix=True),
            "xn--p8j9a0d9c9a.xn--q9jyb4c",
        )
        self.assertEqual(normalize_domain("腾讯.中国", is_suffix=True), "xn--r70as2s.xn--fiqs8s")
        self.assertEqual(normalize_domain("_dmarc.Example.COM.", is_suffix=False), "_dmarc.example.com")

        # Invalid hostnames & bare IPv4 rejected
        self.assertIsNone(normalize_domain("1.2.3.4", is_suffix=True))
        self.assertIsNone(normalize_domain("foo..bar.com", is_suffix=True))
        self.assertIsNone(normalize_domain("-bad.com", is_suffix=True))
        self.assertIsNone(normalize_domain(".exact.com", is_suffix=False))

        # Deduplication merges Unicode IDN with its punycode twin
        d, s, rules = extract_from_lines(
            [
                "DOMAIN-SUFFIX,腾讯.中国",
                "DOMAIN-SUFFIX,xn--r70as2s.xn--fiqs8s",
                "DOMAIN-SUFFIX,1.2.3.4",
            ]
        )
        self.assertEqual(d, [])
        self.assertEqual(s, ["xn--r70as2s.xn--fiqs8s", "xn--r70as2s.xn--fiqs8s"])
        built = build_ruleset(domains=d, suffixes=s, rules=rules)
        self.assertEqual([r.format() for r in built], ["DOMAIN-SUFFIX,xn--r70as2s.xn--fiqs8s"])

    def test_short_cctld_guard_and_exact_exclusion(self) -> None:
        # Corrupted 2-letter ccTLDs (e.g. from LM-Firefly/PROXY/Google.list) are dropped by default
        # so legitimate subdomains like google.com.hk / youtube.tw are NOT subsumed.
        raw_lines = [
            "DOMAIN-SUFFIX,hk",
            "DOMAIN-SUFFIX,tw",
            "DOMAIN-SUFFIX,ar",
            "DOMAIN-SUFFIX,google.com.hk",
            "DOMAIN-SUFFIX,youtube.tw",
            "DOMAIN-SUFFIX,google",
            "DOMAIN-SUFFIX,gle",
            "DOMAIN-SUFFIX,and",
            "DOMAIN-SUFFIX,goo",
            "DOMAIN-SUFFIX,goo.gl",
            "DOMAIN-SUFFIX,android.com",
        ]
        d, s, rules = extract_from_lines(raw_lines)
        kept_d, kept_s = filter_excluded_domains(
            d, s, excluded_domains={"and", "goo"}, excluded_suffixes=set()
        )
        min_d, min_s = dedupe_domains(kept_d, kept_s)
        self.assertEqual(min_d, [])
        self.assertEqual(
            min_s,
            ["android.com", "gle", "goo.gl", "google", "google.com.hk", "youtube.tw"],
        )

        built = build_ruleset(
            domains=min_d,
            suffixes=min_s,
            rules=rules,
            excluded_domains={"and", "goo"},
        )
        self.assertEqual(
            [r.format() for r in built],
            [
                "DOMAIN-SUFFIX,android.com",
                "DOMAIN-SUFFIX,gle",
                "DOMAIN-SUFFIX,goo.gl",
                "DOMAIN-SUFFIX,google",
                "DOMAIN-SUFFIX,google.com.hk",
                "DOMAIN-SUFFIX,youtube.tw",
            ],
        )

        # Explicit allowed_cctlds opt-in (e.g. china-max allowing .cn) keeps .cn and subsumes *.cn
        min_d_cn, min_s_cn = dedupe_domains(
            [],
            ["cn", "baidu.cn", "hk", "example.hk"],
            allowed_cctlds=("cn",),
        )
        self.assertEqual(min_d_cn, [])
        self.assertEqual(min_s_cn, ["cn", "example.hk"])


if __name__ == "__main__":
    unittest.main()
