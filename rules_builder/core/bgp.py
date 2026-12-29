"""Resilient BGP ASN announced-prefix fetcher with multi-source fallback."""

from __future__ import annotations

import ipaddress
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from rules_builder.core.http import HttpClient
from rules_builder.core.ip import IPNetwork

RIPESTAT_SOURCE_APP = "jLKmDMQk-Rules"

# 主数据源：RIPEstat RIS 预计算快照（00:00 / 08:00 / 16:00 UTC），仅返回由目标 ASN
# 原始宣告（types=o）且过滤私有/单主机/默认路由噪声（noise=filter）的前缀，后端耗时约 25ms。
RIPESTAT_RIS_PREFIXES_URL = (
    "https://stat.ripe.net/data/ris-prefixes/data.json"
    f"?resource=AS{{asn}}&list_prefixes=true&types=o&noise=filter&sourceapp={RIPESTAT_SOURCE_APP}"
)

# 备用数据源 1：RIPEstat announced-prefixes（限定最近 24 小时窗口，避免默认 14 天全量历史扫描超时）
RIPESTAT_ANNOUNCED_PREFIXES_URL = (
    "https://stat.ripe.net/data/announced-prefixes/data.json"
    f"?resource=AS{{asn}}&starttime={{starttime}}&sourceapp={RIPESTAT_SOURCE_APP}"
)

# 备用数据源 2：ip.guide（完全独立于 RIPEstat 的主机与基础设施，每 8 小时刷新 BGP 路由表）
IP_GUIDE_ASN_URL = "https://ip.guide/AS{asn}"

RIPESTAT_RIS_RETRIES = 3
RIPESTAT_RIS_TIMEOUT = 15
RIPESTAT_ANNOUNCED_RETRIES = 2
RIPESTAT_ANNOUNCED_TIMEOUT = 15
IP_GUIDE_TIMEOUT = 20


def _announced_prefixes_starttime(now: datetime | None = None) -> str:
    """Return a UTC day-aligned start time (~24-48h window) for RIPEstat cache efficiency."""
    current = datetime.now(timezone.utc) if now is None else now.astimezone(timezone.utc)
    return (current - timedelta(hours=24)).strftime("%Y-%m-%dT00:00:00")


def _extract_string_list(value: object, *, field: str, source: str, asn: int) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"{source} 查询 AS{asn} 缺少 {field} 列表")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"{source} 查询 AS{asn} 的 {field} 包含非字符串项：{item!r}")
        stripped = item.strip()
        if stripped:
            result.append(stripped)
    return result


def _fetch_from_ripestat_ris(http: HttpClient, asn: int) -> list[str]:
    url = RIPESTAT_RIS_PREFIXES_URL.format(asn=asn)
    data = http.fetch_json(
        url,
        max_retries=RIPESTAT_RIS_RETRIES,
        timeout=RIPESTAT_RIS_TIMEOUT,
    )
    if not isinstance(data, dict) or data.get("status") != "ok":
        raise ValueError(f"RIPEstat ris-prefixes 查询 AS{asn} 返回异常：{data}")
    payload = data.get("data")
    prefixes_obj = payload.get("prefixes") if isinstance(payload, dict) else None
    if not isinstance(prefixes_obj, dict):
        raise ValueError(f"RIPEstat ris-prefixes 查询 AS{asn} 缺少 prefixes 对象")

    v4_obj = prefixes_obj.get("v4")
    v6_obj = prefixes_obj.get("v6")
    v4_raw = (
        _extract_string_list(
            v4_obj.get("originating", []),
            field="v4.originating",
            source="RIPEstat ris-prefixes",
            asn=asn,
        )
        if isinstance(v4_obj, dict)
        else []
    )
    v6_raw = (
        _extract_string_list(
            v6_obj.get("originating", []),
            field="v6.originating",
            source="RIPEstat ris-prefixes",
            asn=asn,
        )
        if isinstance(v6_obj, dict)
        else []
    )
    prefixes = [*v4_raw, *v6_raw]
    if not prefixes:
        raise ValueError(f"RIPEstat ris-prefixes 查询 AS{asn} 未返回原始宣告前缀")
    return prefixes


def _fetch_from_ripestat_announced(http: HttpClient, asn: int) -> list[str]:
    url = RIPESTAT_ANNOUNCED_PREFIXES_URL.format(
        asn=asn,
        starttime=_announced_prefixes_starttime(),
    )
    data = http.fetch_json(
        url,
        max_retries=RIPESTAT_ANNOUNCED_RETRIES,
        timeout=RIPESTAT_ANNOUNCED_TIMEOUT,
    )
    if not isinstance(data, dict) or data.get("status") != "ok":
        raise ValueError(f"RIPEstat announced-prefixes 查询 AS{asn} 返回异常：{data}")
    payload = data.get("data")
    raw_prefixes = payload.get("prefixes") if isinstance(payload, dict) else None
    if not isinstance(raw_prefixes, list) or not raw_prefixes:
        raise ValueError(f"RIPEstat announced-prefixes 查询 AS{asn} 未返回宣告前缀")

    query_endtime = payload.get("query_endtime") if isinstance(payload, dict) else None
    has_timelines = any(
        isinstance(item, dict) and isinstance(item.get("timelines"), list)
        for item in raw_prefixes
    )

    prefixes: list[str] = []
    for item in raw_prefixes:
        if not isinstance(item, dict):
            continue
        prefix = item.get("prefix")
        if not isinstance(prefix, str) or not prefix.strip():
            continue
        if isinstance(query_endtime, str) and query_endtime and has_timelines:
            timelines = item.get("timelines")
            if not isinstance(timelines, list) or not any(
                isinstance(tl, dict) and tl.get("endtime") == query_endtime
                for tl in timelines
            ):
                continue
        prefixes.append(prefix.strip())

    if not prefixes:
        raise ValueError(f"RIPEstat announced-prefixes 查询 AS{asn} 无当前活跃宣告前缀")
    return prefixes


def _fetch_from_ip_guide(http: HttpClient, asn: int) -> list[str]:
    url = IP_GUIDE_ASN_URL.format(asn=asn)
    data = http.fetch_json(
        url,
        headers={"Accept": "application/json"},
        timeout=IP_GUIDE_TIMEOUT,
    )
    if not isinstance(data, dict):
        raise ValueError(f"ip.guide 查询 AS{asn} 响应不是 JSON 对象")
    if "asn" in data and data.get("asn") != asn:
        raise ValueError(f"ip.guide 查询 AS{asn} 返回了不匹配的 ASN：{data.get('asn')!r}")
    routes = data.get("routes")
    if not isinstance(routes, dict):
        raise ValueError(f"ip.guide 查询 AS{asn} 缺少 routes 字段")

    v4_raw = _extract_string_list(
        routes.get("v4") or [], field="routes.v4", source="ip.guide", asn=asn
    )
    v6_raw = _extract_string_list(
        routes.get("v6") or [], field="routes.v6", source="ip.guide", asn=asn
    )
    prefixes = [*v4_raw, *v6_raw]
    if not prefixes:
        raise ValueError(f"ip.guide 查询 AS{asn} 未返回宣告前缀")
    return prefixes


BGP_SOURCES: tuple[tuple[str, Callable[[HttpClient, int], list[str]]], ...] = (
    ("RIPEstat ris-prefixes", _fetch_from_ripestat_ris),
    ("RIPEstat announced-prefixes", _fetch_from_ripestat_announced),
    ("ip.guide", _fetch_from_ip_guide),
)


def _default_parse_prefix(cidr: str, display: str) -> IPNetwork:
    network = ipaddress.ip_network(cidr.strip(), strict=False)
    if not network.is_global:
        raise ValueError(f"{display} 包含无效公网 CIDR：{cidr}")
    return network


def fetch_asn_prefixes(
    http: HttpClient,
    asn: int,
    *,
    label: str | None = None,
    parse_prefix: Callable[[str], IPNetwork] | None = None,
    require_ipv4: bool = True,
    require_ipv6: bool = True,
) -> tuple[list[ipaddress.IPv4Network], list[ipaddress.IPv6Network]]:
    """Fetch originated BGP IPv4/IPv6 prefixes for an ASN with automatic source fallback.

    Tries RIPEstat ``ris-prefixes`` (fast latest RIS dump snapshot), then RIPEstat
    ``announced-prefixes`` (narrow 24h window filtered to active announcements), and
    finally ``ip.guide`` (independent infrastructure) if RIPEstat is unavailable or
    returns invalid/incomplete data.
    """
    display = label or f"AS{asn}"
    parser = parse_prefix or (lambda cidr: _default_parse_prefix(cidr, display))
    errors: list[tuple[str, Exception]] = []

    for index, (source_name, fetcher) in enumerate(BGP_SOURCES):
        try:
            raw_prefixes = fetcher(http, asn)
            v4_networks: list[ipaddress.IPv4Network] = []
            v6_networks: list[ipaddress.IPv6Network] = []
            for cidr in raw_prefixes:
                network = parser(cidr)
                if isinstance(network, ipaddress.IPv4Network):
                    v4_networks.append(network)
                else:
                    v6_networks.append(network)

            if (require_ipv4 and not v4_networks) or (require_ipv6 and not v6_networks):
                raise ValueError(
                    f"{display} 缺少完整的 IPv4/IPv6 宣告："
                    f"IPv4={len(v4_networks)}，IPv6={len(v6_networks)}"
                )

            if index > 0:
                print(
                    f"{display}：已通过备用源 {source_name} 获取 "
                    f"{len(v4_networks)} v4 / {len(v6_networks)} v6",
                    flush=True,
                )
            return v4_networks, v6_networks
        except Exception as exc:
            errors.append((source_name, exc))
            if index + 1 < len(BGP_SOURCES):
                next_name = BGP_SOURCES[index + 1][0]
                print(
                    f"{display}：数据源 {source_name} 失败（{exc}），回退至 {next_name}",
                    flush=True,
                )

    summary = "; ".join(f"{name}: {exc}" for name, exc in errors)
    raise RuntimeError(f"{display} 所有 BGP 数据源均失败：{summary}") from errors[-1][1]
