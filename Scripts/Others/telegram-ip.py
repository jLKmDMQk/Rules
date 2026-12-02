#!/usr/bin/env python3

import ipaddress
import json
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# Telegram 官方公布的 CIDR 列表
TELEGRAM_CIDR_URL = "https://core.telegram.org/resources/cidr.txt"

# RIPEstat BGP 实时宣告前缀接口，用于按官方 ASN 精确区分各 DC 所在区域
RIPESTAT_ANNOUNCED_PREFIXES_URL = (
    "https://stat.ripe.net/data/announced-prefixes/data.json"
    "?resource=AS{asn}&sourceapp=jLKmDMQk-Rules"
)

# Telegram 5 个官方 ASN 与实际物理区域/DC 映射（经 PeeringDB、BGP 路由与实测节点验证）：
# 当不同 ASN 宣告相同前缀长度时，按下方顺序优先归属更细分的区域 ASN（最后回退至欧洲主网 AS62041）。
TELEGRAM_REGIONS = (
    ("sg", 62014, "SG / Singapore (DC5, APAC)"),
    ("us", 59930, "US / Miami (DC1 & DC3, NA)"),
    ("in", 44907, "IN / Mumbai (India CDN)"),
    ("fi", 211157, "FI / Helsinki (Finland / EU Edge)"),
    ("nl", 62041, "NL / Amsterdam (DC2 & DC4, EUR)"),
)

RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}


def fetch_text(url):
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=30) as response:
                return response.read().decode("utf-8")
        except HTTPError as error:
            if error.code not in RETRYABLE_HTTP_CODES or attempt == 2:
                raise
            delay = 2 ** (attempt + 1)
            print(
                f"请求失败：{url}，HTTP {error.code}，{delay} 秒后重试（{attempt + 2}/3）",
                flush=True,
            )
            sleep(delay)
        except (URLError, TimeoutError) as error:
            if attempt == 2:
                raise
            delay = 2 ** (attempt + 1)
            print(
                f"请求失败：{url}，{error}，{delay} 秒后重试（{attempt + 2}/3）",
                flush=True,
            )
            sleep(delay)
    raise RuntimeError(f"无法获取数据：{url}")


def parse_network(cidr, label):
    network = ipaddress.ip_network(cidr.strip(), strict=False)
    if not network.is_global:
        raise ValueError(f"{label} 包含无效公网 CIDR：{cidr}")
    if network.version == 4 and network.prefixlen < 16:
        raise ValueError(f"{label} 包含异常宽泛的 IPv4 CIDR：{cidr}")
    if network.version == 6 and network.prefixlen < 29:
        raise ValueError(f"{label} 包含异常宽泛的 IPv6 CIDR：{cidr}")
    return network


def fetch_official_cidrs():
    text = fetch_text(TELEGRAM_CIDR_URL)
    v4_networks = []
    v6_networks = []
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        network = parse_network(line, "Telegram 官方 cidr.txt")
        if network.version == 4:
            v4_networks.append(network)
        else:
            v6_networks.append(network)

    if not v4_networks or not v6_networks:
        raise ValueError(
            f"Telegram 官方 cidr.txt 缺少完整的 IPv4/IPv6 前缀："
            f"IPv4={len(v4_networks)}，IPv6={len(v6_networks)}"
        )
    print(f"Telegram 官方 cidr.txt：{len(v4_networks)} v4 / {len(v6_networks)} v6")
    return v4_networks, v6_networks


def fetch_asn_prefixes(asn, region_label):
    data = json.loads(fetch_text(RIPESTAT_ANNOUNCED_PREFIXES_URL.format(asn=asn)))
    if not isinstance(data, dict) or data.get("status") != "ok":
        raise ValueError(f"RIPEstat 查询 AS{asn} 返回异常：{data}")
    raw_prefixes = data.get("data", {}).get("prefixes")
    if not isinstance(raw_prefixes, list) or not raw_prefixes:
        raise ValueError(f"RIPEstat 查询 AS{asn} 未返回宣告前缀")

    v4_networks = []
    v6_networks = []
    for item in raw_prefixes:
        prefix = item.get("prefix") if isinstance(item, dict) else None
        if not prefix:
            continue
        network = parse_network(prefix, f"AS{asn} ({region_label})")
        if network.version == 4:
            v4_networks.append(network)
        else:
            v6_networks.append(network)

    if not v4_networks or not v6_networks:
        raise ValueError(
            f"AS{asn} ({region_label}) 缺少完整的 IPv4/IPv6 宣告："
            f"IPv4={len(v4_networks)}，IPv6={len(v6_networks)}"
        )
    return v4_networks, v6_networks


def subtract_networks(base_networks, excluded_networks):
    if not base_networks:
        return []
    remaining = list(ipaddress.collapse_addresses(base_networks))
    if not excluded_networks:
        return remaining
    for excluded in ipaddress.collapse_addresses(excluded_networks):
        updated = []
        for network in remaining:
            if not network.overlaps(excluded):
                updated.append(network)
            elif excluded.supernet_of(network):
                continue
            else:
                updated.extend(network.address_exclude(excluded))
        remaining = updated
    return list(ipaddress.collapse_addresses(remaining))


def partition_by_lpm(raw_by_region, official_networks, version):
    """按 BGP 最长前缀匹配（LPM）将 5 个官方 ASN 的网段无重叠划分到各区域，并对齐官方 cidr.txt。"""
    region_order = [region for region, _, _ in TELEGRAM_REGIONS]
    region_rank = {region: idx for idx, region in enumerate(region_order)}

    announcements = []
    for region in region_order:
        for net in set(raw_by_region[region]):
            announcements.append((net, region))

    # 前缀长度从长到短处理（更精确的子前缀优先归属，如 91.108.56.0/23 归 SG，91.108.58.0/23 归 NL）
    announcements.sort(
        key=lambda item: (-item[0].prefixlen, region_rank[item[1]], int(item[0].network_address))
    )

    claimed = []
    assigned = {region: [] for region in region_order}
    for net, region in announcements:
        remainder = subtract_networks([net], claimed)
        if not remainder:
            continue
        assigned[region].extend(remainder)
        claimed.extend(remainder)

    for region in region_order:
        assigned[region] = list(ipaddress.collapse_addresses(assigned[region]))

    # 对齐官方 cidr.txt：若某个官方父网段（如 2a0a:f280::/32）仅包含单一区域 ASN 的已宣告子前缀，
    # 则将其未宣告余量一并归入该区域，确保区域集合并集完整覆盖官方 cidr.txt。
    all_claimed = [net for nets in assigned.values() for net in nets]
    for official_net in ipaddress.collapse_addresses(official_networks):
        uncovered = subtract_networks([official_net], all_claimed)
        if not uncovered:
            continue
        overlapping_regions = [
            region
            for region in region_order
            if any(net.overlaps(official_net) for net in assigned[region])
        ]
        if len(overlapping_regions) == 1:
            owner = overlapping_regions[0]
            assigned[owner] = list(
                ipaddress.collapse_addresses(assigned[owner] + uncovered)
            )
            all_claimed.extend(uncovered)
        else:
            print(
                f"警告：IPv{version} 官方网段 {official_net} 存在未唯一归属余量 "
                f"{[str(n) for n in uncovered]}（重叠区域：{overlapping_regions}），仅保留在全量 telegram-ip 中",
                flush=True,
            )

    # 严格校验：任意两个区域之间不得存在任何 IP 重叠
    for i, r1 in enumerate(region_order):
        for r2 in region_order[i + 1 :]:
            for n1 in assigned[r1]:
                for n2 in assigned[r2]:
                    if n1.overlaps(n2):
                        raise ValueError(
                            f"区域 IPv{version} 划分存在重叠：{r1}({n1}) 与 {r2}({n2})"
                        )

    return assigned


def collect_telegram_networks():
    official_v4, official_v6 = fetch_official_cidrs()

    raw_v4 = {}
    raw_v6 = {}
    for region, asn, desc in TELEGRAM_REGIONS:
        v4_nets, v6_nets = fetch_asn_prefixes(asn, desc)
        raw_v4[region] = v4_nets
        raw_v6[region] = v6_nets

    regional_v4 = partition_by_lpm(raw_v4, official_v4, version=4)
    regional_v6 = partition_by_lpm(raw_v6, official_v6, version=6)

    for region, asn, desc in TELEGRAM_REGIONS:
        if not regional_v4[region] or not regional_v6[region]:
            raise ValueError(
                f"区域 {region} (AS{asn}) 划分后缺少完整 IPv4/IPv6："
                f"v4={len(regional_v4[region])}，v6={len(regional_v6[region])}"
            )

    all_v4 = list(
        ipaddress.collapse_addresses(
            official_v4 + [n for nets in regional_v4.values() for n in nets]
        )
    )
    all_v6 = list(
        ipaddress.collapse_addresses(
            official_v6 + [n for nets in regional_v6.values() for n in nets]
        )
    )

    # 校验官方 cidr.txt 100% 被全量集合覆盖
    if subtract_networks(official_v4, all_v4):
        raise ValueError("全量 telegram-ip 未完整覆盖官方 IPv4 CIDR")
    if subtract_networks(official_v6, all_v6):
        raise ValueError("全量 telegram-ip 未完整覆盖官方 IPv6 CIDR")

    return (all_v4, all_v6), regional_v4, regional_v6


def write_rules(name, ipv4_networks, ipv6_networks, asns=()):
    networks = sorted(
        list(ipv4_networks) + list(ipv6_networks),
        key=lambda item: (item.version, int(item.network_address), item.prefixlen),
    )
    cidrs = [str(network) for network in networks]
    rules = [
        f"{'IP-CIDR' if network.version == 4 else 'IP-CIDR6'},{network}"
        for network in networks
    ]
    for asn in sorted(set(asns)):
        rules.append(f"IP-ASN,{asn}")

    address_list = f"{name}-list"
    routeros = []
    for version, menu in ((4, "/ip"), (6, "/ipv6")):
        routeros.extend(
            (
                f"{menu} firewall address-list remove [{menu} firewall address-list find list={address_list}]",
                f"{menu} firewall address-list",
            )
        )
        routeros.extend(
            f'add address="{network}" disabled=no list={address_list}'
            for network in networks
            if network.version == version
        )

    outputs = {
        f"list/{name}.list": "\n".join(cidrs) + "\n",
        f"surge/{name}-ruleset.list": "\n".join(rules) + "\n",
        f"clash/{name}.yaml": "# rule-provider 使用 behavior: classical\npayload:\n"
        + "".join(f'  - "{rule}"\n' for rule in rules),
        f"sing-box/{name}.json": json.dumps(
            {"version": 1, "rules": [{"ip_cidr": cidrs}]}, indent=2
        )
        + "\n",
        f"routeros/{address_list}.rsc": "\n".join(routeros) + "\n",
    }
    for filename, content in outputs.items():
        path = Path("result") / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    print(f"{name}：生成 {len(cidrs)} 条 CIDR，{len(asns)} 条 ASN，{len(outputs)} 种格式")


if __name__ == "__main__":
    (all_v4, all_v6), regional_v4, regional_v6 = collect_telegram_networks()
    all_asns = tuple(asn for _, asn, _ in TELEGRAM_REGIONS)

    # 先写出全量 Telegram IP 规则，再写出 5 个互斥的 DC 区域 IP 规则
    write_rules("telegram-ip", all_v4, all_v6, asns=all_asns)
    for region, asn, _ in sorted(TELEGRAM_REGIONS, key=lambda item: item[0]):
        write_rules(
            f"telegram-{region}-ip",
            regional_v4[region],
            regional_v6[region],
            asns=(asn,),
        )
