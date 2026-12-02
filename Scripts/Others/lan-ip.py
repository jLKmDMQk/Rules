#!/usr/bin/env python3

import csv
import io
import ipaddress
import json
import re
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# IANA 官方 Special-Purpose Address Registries（权威数据源）
IANA_IPV4_SPECIAL_URL = (
    "https://www.iana.org/assignments/iana-ipv4-special-registry/"
    "iana-ipv4-special-registry-1.csv"
)
IANA_IPV6_SPECIAL_URL = (
    "https://www.iana.org/assignments/iana-ipv6-special-registry/"
    "iana-ipv6-special-registry-1.csv"
)

# IANA Multicast 位于独立注册表，且部分已弃用/站点本地网段不再列于 Special-Purpose CSV
SUPPLEMENTAL_IPV4 = (
    ipaddress.IPv4Network("192.88.99.0/24"),  # RFC 7526 Deprecated 6to4 Relay Anycast
    ipaddress.IPv4Network("224.0.0.0/4"),     # RFC 5771 IPv4 Multicast (mDNS/SSDP/IGMP)
)
SUPPLEMENTAL_IPV6 = (
    ipaddress.IPv6Network("fec0::/10"),       # RFC 3879 Deprecated Site-Local Unicast
    ipaddress.IPv6Network("ff00::/8"),        # RFC 4291 IPv6 Multicast (mDNS/NDP/DHCPv6)
)

# 显式排除网段：
# - 198.18.0.0/15：RFC 2544 基准测试网段，现被 Surge (198.18.0.0/16)、Clash/Mihomo、
#   sing-box (198.18.0.0/15) 广泛用作默认 Fake-IP 地址池；纳入 LAN 旁路/RouterOS 规则
#   会导致 Fake-IP 流量在嵌套代理或透明网关场景下失效（与 Surge 内置 LAN、SukkaW 保持一致）。
# - ::ffff:0:0/96：IPv4-mapped IPv6 地址，双栈套接字可能将公网 IPv4 映射为 ::ffff:x.x.x.x，
#   绝不能作为 LAN 直连网段。
# - 64:ff9b::/96：RFC 6052 Well-Known NAT64（映射公网 IPv4），绝不能纳入 LAN。
EXCLUDED_IPV4 = (
    ipaddress.IPv4Network("198.18.0.0/15"),
)
EXCLUDED_IPV6 = (
    ipaddress.IPv6Network("::ffff:0:0/96"),
    ipaddress.IPv6Network("64:ff9b::/96"),
)

# 校验用的必含核心私有/保留地址与禁含公网/Fake-IP 地址
REQUIRED_IPV4_SAMPLES = (
    "0.0.0.1",
    "10.0.0.1",
    "100.64.0.1",
    "127.0.0.1",
    "169.254.169.254",
    "172.16.0.1",
    "192.0.0.1",
    "192.0.2.1",
    "192.168.1.1",
    "198.51.100.1",
    "203.0.113.1",
    "224.0.0.251",
    "255.255.255.255",
)
FORBIDDEN_IPV4_SAMPLES = (
    "1.1.1.1",
    "8.8.8.8",
    "192.31.196.1",     # AS112-v4 (Globally Reachable = True)
    "192.52.193.1",     # AMT (Globally Reachable = True)
    "192.175.48.1",     # Direct Delegation AS112 (Globally Reachable = True)
    "198.18.0.1",       # Fake-IP pool
    "198.19.255.254",   # Fake-IP pool
)
REQUIRED_IPV6_SAMPLES = (
    "::",
    "::1",
    "64:ff9b:1::1",
    "100::1",
    "2001:db8::1",
    "3fff::1",
    "fc00::1",
    "fd00::1",
    "fe80::1",
    "fec0::1",
    "ff02::fb",
)
FORBIDDEN_IPV6_SAMPLES = (
    "2606:4700:4700::1111",
    "::ffff:8.8.8.8",       # IPv4-mapped public IPv4
    "64:ff9b::8.8.8.8",     # Well-Known NAT64 public IPv4
    "2001::1",              # Teredo (Globally Reachable = N/A)
    "2001:3::1",            # AMT (Globally Reachable = True)
    "2001:4:112::1",        # AS112-v6 (Globally Reachable = True)
    "2001:20::1",           # ORCHIDv2 (Globally Reachable = True)
    "2620:4f:8000::1",      # Direct Delegation AS112 (Globally Reachable = True)
)

RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}
FOOTNOTE_RE = re.compile(r"\s*\[\d+\]")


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


def parse_iana_special_registry(csv_text, version, skip_parents_with_global_children):
    net_cls = ipaddress.IPv4Network if version == 4 else ipaddress.IPv6Network
    false_nets = []
    non_false_nets = []

    for row in csv.DictReader(io.StringIO(csv_text)):
        raw_block = FOOTNOTE_RE.sub("", row.get("Address Block", "")).strip()
        if not raw_block:
            continue
        glob = FOOTNOTE_RE.sub("", row.get("Globally Reachable", "")).strip().lower()
        for token in raw_block.split(","):
            cidr = token.strip()
            if not cidr:
                continue
            net = net_cls(cidr, strict=False)
            if glob == "false":
                false_nets.append(net)
            elif glob in ("true", "n/a"):
                non_false_nets.append(net)

    selected = []
    for net in false_nets:
        if skip_parents_with_global_children and any(
            child.subnet_of(net) and child != net for child in non_false_nets
        ):
            # 跳过内含公网可达子网的父分配块（例如 IPv6 的 2001::/23 内含 Teredo/AMT/ORCHIDv2）
            continue
        selected.append(net)
    return selected


def collect_lan_networks():
    v4_csv = fetch_text(IANA_IPV4_SPECIAL_URL)
    v6_csv = fetch_text(IANA_IPV6_SPECIAL_URL)

    # IPv4 保留 192.0.0.0/24 整体（与 Surge 内置 LAN 一致，避免为本地 ISP PCP/TURN Anycast 拆碎为 8 段）
    raw_v4 = parse_iana_special_registry(
        v4_csv, version=4, skip_parents_with_global_children=False
    )
    raw_v6 = parse_iana_special_registry(
        v6_csv, version=6, skip_parents_with_global_children=True
    )

    v4_filtered = [
        net
        for net in (raw_v4 + list(SUPPLEMENTAL_IPV4))
        if not any(net.overlaps(excl) for excl in EXCLUDED_IPV4)
    ]
    v6_filtered = [
        net
        for net in (raw_v6 + list(SUPPLEMENTAL_IPV6))
        if not any(net.overlaps(excl) for excl in EXCLUDED_IPV6)
    ]

    v4_collapsed = list(ipaddress.collapse_addresses(v4_filtered))
    v6_collapsed = list(ipaddress.collapse_addresses(v6_filtered))

    for sample in REQUIRED_IPV4_SAMPLES:
        addr = ipaddress.IPv4Address(sample)
        if not any(addr in net for net in v4_collapsed):
            raise ValueError(f"LAN IPv4 缺少必须覆盖的私有/保留地址：{sample}")
    for sample in FORBIDDEN_IPV4_SAMPLES:
        addr = ipaddress.IPv4Address(sample)
        if any(addr in net for net in v4_collapsed):
            raise ValueError(f"LAN IPv4 误包含公网或 Fake-IP 地址：{sample}")

    for sample in REQUIRED_IPV6_SAMPLES:
        addr = ipaddress.IPv6Address(sample)
        if not any(addr in net for net in v6_collapsed):
            raise ValueError(f"LAN IPv6 缺少必须覆盖的私有/保留地址：{sample}")
    for sample in FORBIDDEN_IPV6_SAMPLES:
        addr = ipaddress.IPv6Address(sample)
        if any(addr in net for net in v6_collapsed):
            raise ValueError(f"LAN IPv6 误包含公网或映射地址：{sample}")

    print(f"IANA LAN 网段：{len(v4_collapsed)} v4 / {len(v6_collapsed)} v6")
    return v4_collapsed, v6_collapsed


def write_rules(name, ipv4_networks, ipv6_networks):
    networks = sorted(
        list(ipv4_networks) + list(ipv6_networks),
        key=lambda item: (item.version, int(item.network_address), item.prefixlen),
    )
    cidrs = [str(network) for network in networks]
    rules = [
        f"{'IP-CIDR' if network.version == 4 else 'IP-CIDR6'},{network}"
        for network in networks
    ]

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
    print(f"{name}：生成 {len(cidrs)} 条 CIDR，{len(outputs)} 种格式")


if __name__ == "__main__":
    v4_nets, v6_nets = collect_lan_networks()
    write_rules("lan-ip", v4_nets, v6_nets)
