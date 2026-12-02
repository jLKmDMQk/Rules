"""Tests for shared IP/CIDR utilities."""

from __future__ import annotations

import ipaddress
import unittest

from rules_builder.core.ip import collapse_networks, sort_networks, subtract_networks


class TestIpUtils(unittest.TestCase):
    def test_sort_networks_v4_before_v6(self) -> None:
        nets = [
            ipaddress.IPv6Network("2001:db8::/32"),
            ipaddress.IPv4Network("10.0.0.0/8"),
            ipaddress.IPv4Network("1.1.1.0/24"),
        ]
        self.assertEqual(
            [str(n) for n in sort_networks(nets)],
            ["1.1.1.0/24", "10.0.0.0/8", "2001:db8::/32"],
        )

    def test_collapse_networks(self) -> None:
        nets = [
            ipaddress.IPv4Network("192.0.2.0/25"),
            ipaddress.IPv4Network("192.0.2.128/25"),
        ]
        self.assertEqual([str(n) for n in collapse_networks(nets)], ["192.0.2.0/24"])

    def test_subtract_networks_partial_and_full(self) -> None:
        base = [
            ipaddress.IPv4Network("198.51.100.0/24"),
            ipaddress.IPv4Network("203.0.113.0/24"),
        ]
        excluded = [
            ipaddress.IPv4Network("198.51.100.0/25"),
            ipaddress.IPv4Network("203.0.113.0/24"),
        ]
        self.assertEqual(
            [str(n) for n in subtract_networks(base, excluded)],
            ["198.51.100.128/25"],
        )

    def test_subtract_networks_ipv6(self) -> None:
        base = [ipaddress.IPv6Network("2606:4700::/32")]
        excluded = [ipaddress.IPv6Network("2606:4700::/33")]
        self.assertEqual(
            [str(n) for n in subtract_networks(base, excluded)],
            ["2606:4700:8000::/33"],
        )


if __name__ == "__main__":
    unittest.main()
