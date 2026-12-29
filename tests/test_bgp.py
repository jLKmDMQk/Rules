"""Offline unit tests for resilient multi-source BGP ASN prefix fetching."""

from __future__ import annotations

import io
import ipaddress
import unittest
from email.message import Message
from urllib.error import HTTPError

from rules_builder.core import bgp


def _http_502(url: str) -> HTTPError:
    return HTTPError(url, 502, "Bad Gateway", Message(), io.BytesIO(b""))


class TestBgpPrefixFetcher(unittest.TestCase):
    def test_primary_ris_prefixes_succeeds_without_fallback(self) -> None:
        seen_urls: list[str] = []

        class FakeHttp:
            def fetch_json(self, url: str, **_kwargs: object) -> object:
                seen_urls.append(url)
                if "ris-prefixes" in url:
                    return {
                        "status": "ok",
                        "data": {
                            "prefixes": {
                                "v4": {"originating": ["91.108.56.0/23"]},
                                "v6": {"originating": ["2001:b28:f23f::/48"]},
                            }
                        },
                    }
                raise AssertionError(f"Unexpected fallback call: {url}")

        v4, v6 = bgp.fetch_asn_prefixes(FakeHttp(), 62014)  # type: ignore[arg-type]
        self.assertEqual(v4, [ipaddress.IPv4Network("91.108.56.0/23")])
        self.assertEqual(v6, [ipaddress.IPv6Network("2001:b28:f23f::/48")])
        self.assertEqual(len(seen_urls), 1)
        self.assertIn("types=o", seen_urls[0])
        self.assertIn("noise=filter", seen_urls[0])

    def test_falls_back_to_announced_prefixes_and_filters_withdrawn(self) -> None:
        seen_urls: list[str] = []

        class FakeHttp:
            def fetch_json(self, url: str, **_kwargs: object) -> object:
                seen_urls.append(url)
                if "ris-prefixes" in url:
                    raise _http_502(url)
                if "announced-prefixes" in url:
                    return {
                        "status": "ok",
                        "data": {
                            "query_endtime": "2026-12-29T00:00:00",
                            "prefixes": [
                                {
                                    "prefix": "157.240.0.0/17",
                                    "timelines": [
                                        {
                                            "starttime": "2026-12-28T00:00:00",
                                            "endtime": "2026-12-29T00:00:00",
                                        }
                                    ],
                                },
                                {
                                    "prefix": "2a03:2887:ff30::/48",
                                    "timelines": [
                                        {
                                            "starttime": "2026-12-28T00:00:00",
                                            "endtime": "2026-12-28T08:00:00",
                                        }
                                    ],
                                },
                                {
                                    "prefix": "2a03:2880::/32",
                                    "timelines": [
                                        {
                                            "starttime": "2026-12-28T00:00:00",
                                            "endtime": "2026-12-29T00:00:00",
                                        }
                                    ],
                                },
                            ],
                        },
                    }
                raise AssertionError(f"Unexpected call: {url}")

        v4, v6 = bgp.fetch_asn_prefixes(FakeHttp(), 63293)  # type: ignore[arg-type]
        self.assertEqual(v4, [ipaddress.IPv4Network("157.240.0.0/17")])
        self.assertEqual(v6, [ipaddress.IPv6Network("2a03:2880::/32")])
        self.assertEqual(len(seen_urls), 2)
        self.assertIn("starttime=", seen_urls[1])

    def test_falls_back_to_ip_guide_when_ripestat_is_down(self) -> None:
        seen_calls: list[tuple[str, dict[str, object]]] = []

        class FakeHttp:
            def fetch_json(self, url: str, **kwargs: object) -> object:
                seen_calls.append((url, dict(kwargs)))
                if "stat.ripe.net" in url:
                    raise TimeoutError("The read operation timed out")
                if url == "https://ip.guide/AS211157":
                    return {
                        "asn": 211157,
                        "routes": {
                            "v4": ["91.105.192.0/23", "185.76.151.0/24"],
                            "v6": ["2a0a:f280::/32"],
                        },
                    }
                raise AssertionError(f"Unexpected URL: {url}")

        v4, v6 = bgp.fetch_asn_prefixes(FakeHttp(), 211157)  # type: ignore[arg-type]
        self.assertEqual(
            v4,
            [
                ipaddress.IPv4Network("91.105.192.0/23"),
                ipaddress.IPv4Network("185.76.151.0/24"),
            ],
        )
        self.assertEqual(v6, [ipaddress.IPv6Network("2a0a:f280::/32")])
        self.assertEqual(len(seen_calls), 3)
        self.assertEqual(seen_calls[2][1].get("headers"), {"Accept": "application/json"})

    def test_falls_back_when_primary_fails_custom_validation_or_missing_af(self) -> None:
        class FakeHttp:
            def fetch_json(self, url: str, **_kwargs: object) -> object:
                if "ris-prefixes" in url:
                    # Invalid overly broad prefix rejected by custom parse_prefix
                    return {
                        "status": "ok",
                        "data": {
                            "prefixes": {
                                "v4": {"originating": ["1.0.0.0/8"]},
                                "v6": {"originating": ["2001:b28:f23f::/48"]},
                            }
                        },
                    }
                if "announced-prefixes" in url:
                    # Missing IPv6 prefixes -> rejected by require_ipv6=True
                    return {
                        "status": "ok",
                        "data": {"prefixes": [{"prefix": "91.108.56.0/23"}]},
                    }
                if url == "https://ip.guide/AS62014":
                    return {
                        "asn": 62014,
                        "routes": {
                            "v4": ["91.108.56.0/23"],
                            "v6": ["2001:b28:f23f::/48"],
                        },
                    }
                raise AssertionError(f"Unexpected URL: {url}")

        def strict_parser(cidr: str) -> bgp.IPNetwork:
            net = ipaddress.ip_network(cidr, strict=False)
            if net.version == 4 and net.prefixlen < 16:
                raise ValueError("too broad")
            return net

        v4, v6 = bgp.fetch_asn_prefixes(
            FakeHttp(),  # type: ignore[arg-type]
            62014,
            parse_prefix=strict_parser,
        )
        self.assertEqual(v4, [ipaddress.IPv4Network("91.108.56.0/23")])
        self.assertEqual(v6, [ipaddress.IPv6Network("2001:b28:f23f::/48")])

    def test_raises_runtime_error_when_all_sources_fail_or_asn_mismatches(self) -> None:
        class FakeHttp:
            def fetch_json(self, url: str, **_kwargs: object) -> object:
                if "stat.ripe.net" in url:
                    raise _http_502(url)
                return {
                    "asn": 99999,
                    "routes": {"v4": ["91.108.56.0/23"], "v6": ["2001:b28:f23f::/48"]},
                }

        with self.assertRaises(RuntimeError) as ctx:
            bgp.fetch_asn_prefixes(FakeHttp(), 62014)  # type: ignore[arg-type]

        msg = str(ctx.exception)
        self.assertIn("RIPEstat ris-prefixes", msg)
        self.assertIn("RIPEstat announced-prefixes", msg)
        self.assertIn("ip.guide", msg)
        self.assertIn("99999", msg)


if __name__ == "__main__":
    unittest.main()
