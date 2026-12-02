"""Shared IPv4/IPv6 CIDR parsing, sorting, collapsing, and set-difference helpers."""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from typing import TypeAlias, TypeVar

IPNetwork: TypeAlias = ipaddress.IPv4Network | ipaddress.IPv6Network
NetT = TypeVar("NetT", ipaddress.IPv4Network, ipaddress.IPv6Network)


def network_sort_key(net: IPNetwork) -> tuple[int, int, int]:
    """Canonical sort key: IPv4 before IPv6, ascending address, ascending prefix length."""
    return (net.version, int(net.network_address), net.prefixlen)


def sort_networks(networks: Iterable[IPNetwork]) -> list[IPNetwork]:
    """Return networks sorted in canonical order."""
    return sorted(networks, key=network_sort_key)


def collapse_networks(networks: Iterable[NetT]) -> list[NetT]:
    """Collapse overlapping and adjacent same-version CIDR networks."""
    items = list(networks)
    if not items:
        return []
    return list(ipaddress.collapse_addresses(items))


def subtract_networks(
    base_networks: Iterable[NetT],
    excluded_networks: Iterable[NetT],
) -> list[NetT]:
    """Compute set difference (base_networks - excluded_networks) as collapsed CIDRs."""
    remaining = collapse_networks(base_networks)
    if not remaining:
        return []
    excluded_collapsed = collapse_networks(excluded_networks)
    if not excluded_collapsed:
        return remaining

    for excluded in excluded_collapsed:
        updated: list[NetT] = []
        for network in remaining:
            if not network.overlaps(excluded):
                updated.append(network)
            elif excluded.supernet_of(network):
                continue
            else:
                updated.extend(network.address_exclude(excluded))
        remaining = updated

    return collapse_networks(remaining)
