#!/usr/bin/env python3

import ipaddress
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# Apple 官方 APNs 网络要求文档（公布 APNs 专用 IPv4/IPv6 网段）
APPLE_APNS_DOC_URL = "https://support.apple.com/en-us/102266"

# Apple 官方拥有的公网 IP 块（参考 https://support.apple.com/en-us/101555）
APPLE_IPV4_SPACE = (ipaddress.IPv4Network("17.0.0.0/8"),)
APPLE_IPV6_SPACE = (
    ipaddress.IPv6Network("2403:300::/32"),
    ipaddress.IPv6Network("2620:149::/32"),
    ipaddress.IPv6Network("2a01:b740::/32"),
)

# Apple 通用 CDN 网段（承载 App Store / 系统更新 / iCloud 等），绝不纳入 APNs 专属 IP 规则
EXCLUDED_APPLE_V4 = (ipaddress.IPv4Network("17.253.0.0/16"),)

# 全球实测在役的生产级 APNs 双栈 Courier 节点（用于动态补充 Apple 102266 文档尚未收录的新集群，
# 如印度 apac-in 与欧洲西北 eu-nw 的最新 IPv4/IPv6 段）
APNS_COURIER_HOSTS = (
    "us-central-courier-vs.push-apple.com.akadns.net",
    "us-ne-courier-vs.push-apple.com.akadns.net",
    "us-nw-courier-vs.push-apple.com.akadns.net",
    "us-se-courier-vs.push-apple.com.akadns.net",
    "us-sw-courier-vs.push-apple.com.akadns.net",
    "us-north-courier-vs.push-apple.com.akadns.net",
    "us-south-courier-vs.push-apple.com.akadns.net",
    "eu-central-courier-vs.push-apple.com.akadns.net",
    "eu-north-courier-vs.push-apple.com.akadns.net",
    "eu-nw-courier-vs.push-apple.com.akadns.net",
    "gb-courier-vs.push-apple.com.akadns.net",
    "apac-asia-courier-vs.push-apple.com.akadns.net",
    "apac-china-courier-vs.push-apple.com.akadns.net",
    "apac-au-courier-vs.push-apple.com.akadns.net",
    "apac-in-courier-vs.push-apple.com.akadns.net",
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


def is_valid_apns_network(network):
    if not network.is_global:
        return False
    if network.version == 4:
        if network.prefixlen < 16:
            return False
        if not any(network.subnet_of(space) for space in APPLE_IPV4_SPACE):
            return False
        if any(network.overlaps(excl) for excl in EXCLUDED_APPLE_V4):
            return False
        return True
    if network.prefixlen < 40:
        return False
    return any(network.subnet_of(space) for space in APPLE_IPV6_SPACE)


def fetch_official_apns_cidrs():
    html = fetch_text(APPLE_APNS_DOC_URL)
    # 定位 IPv4 / IPv6 列表正文区，避免误抓正文提及的整段 17.0.0.0/8
    plain = re.sub(r"<[^>]+>", "\n", html)
    section_match = re.search(
        r"^[ \t]*IPv4[ \t]*$(.*?)^[ \t]*IPv6[ \t]*$(.*?)(?:^[ \t]*Learn more[ \t]*$|^[ \t]*Published Date\b|\Z)",
        plain,
        re.M | re.S,
    )
    if section_match is None:
        raise ValueError(f"Apple APNs 文档缺少 IPv4/IPv6 网段小节：{APPLE_APNS_DOC_URL}")

    v4_networks = []
    for raw in re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}/\d{1,2}\b", section_match.group(1)):
        net = ipaddress.IPv4Network(raw, strict=False)
        if not is_valid_apns_network(net):
            raise ValueError(f"Apple APNs 文档包含异常 IPv4 网段：{raw}")
        v4_networks.append(net)

    v6_networks = []
    for raw in re.findall(r"\b[0-9a-fA-F:]+::/\d{1,3}\b", section_match.group(2)):
        net = ipaddress.IPv6Network(raw, strict=False)
        if not is_valid_apns_network(net):
            raise ValueError(f"Apple APNs 文档包含异常 IPv6 网段：{raw}")
        v6_networks.append(net)

    if not v4_networks or not v6_networks:
        raise ValueError(
            f"Apple APNs 文档解析结果不完整：IPv4={len(v4_networks)}，IPv6={len(v6_networks)}"
        )

    v4_collapsed = list(ipaddress.collapse_addresses(v4_networks))
    v6_collapsed = list(ipaddress.collapse_addresses(v6_networks))
    print(f"Apple 102266 官方 APNs 网段：{len(v4_collapsed)} v4 / {len(v6_collapsed)} v6")
    return v4_collapsed, v6_collapsed


def resolve_courier_host(hostname):
    v4_addrs = set()
    v6_addrs = set()
    for record_type, version in ((1, 4), (28, 6)):
        query = urlencode({"name": hostname, "type": record_type})
        data = None
        for attempt in range(3):
            try:
                data = json.loads(fetch_text(f"https://dns.google/resolve?{query}"))
            except (URLError, TimeoutError) as error:
                if isinstance(error, HTTPError) or attempt == 2:
                    raise
                sleep(2 ** (attempt + 1))
                continue
            if data.get("Status") != 2 or attempt == 2:
                break
            sleep(2 ** (attempt + 1))

        if not isinstance(data, dict) or data.get("Status") == 3:
            continue
        if data.get("Status") != 0 or data.get("TC", False):
            raise ValueError(f"DoH 查询失败：{hostname}，类型 {record_type}，响应 {data}")
        for answer in data.get("Answer", []):
            if answer.get("type") != record_type:
                continue
            addr = ipaddress.ip_address(answer["data"])
            if addr.version != version or not addr.is_global:
                continue
            if version == 4:
                v4_addrs.add(addr)
            else:
                v6_addrs.add(addr)
    return v4_addrs, v6_addrs


def collect_apns_networks():
    official_v4, official_v6 = fetch_official_apns_cidrs()

    extra_v4 = []
    extra_v6 = []
    resolved_hosts = 0
    with ThreadPoolExecutor(max_workers=8) as executor:
        for v4_addrs, v6_addrs in executor.map(resolve_courier_host, APNS_COURIER_HOSTS):
            if v4_addrs or v6_addrs:
                resolved_hosts += 1
            for addr in v4_addrs:
                if any(addr in net for net in official_v4):
                    continue
                # 按 /28 归并集群子网（16 IP），避免轮询单 IP 导致每日无意义抖动
                cluster = ipaddress.IPv4Network(f"{addr}/28", strict=False)
                if is_valid_apns_network(cluster):
                    extra_v4.append(cluster)
            for addr in v6_addrs:
                if any(addr in net for net in official_v6):
                    continue
                # 按 /64 归并单集群 IPv6 子网，避免主机位轮询抖动且不扩大到整个 /48
                cluster = ipaddress.IPv6Network(f"{addr}/64", strict=False)
                if is_valid_apns_network(cluster):
                    extra_v6.append(cluster)

    if resolved_hosts == 0:
        raise ValueError("所有 APNs Courier 节点均未解析到有效公网 IP")

    all_v4 = list(ipaddress.collapse_addresses(official_v4 + extra_v4))
    all_v6 = list(ipaddress.collapse_addresses(official_v6 + extra_v6))

    # 严格校验不误含 17.0.0.0/8 或 Apple 通用 CDN 17.253.0.0/16
    for net in all_v4:
        if not is_valid_apns_network(net):
            raise ValueError(f"最终 APNs IPv4 包含异常网段：{net}")
    for net in all_v6:
        if not is_valid_apns_network(net):
            raise ValueError(f"最终 APNs IPv6 包含异常网段：{net}")

    extra_v4_collapsed = list(ipaddress.collapse_addresses(extra_v4))
    extra_v6_collapsed = list(ipaddress.collapse_addresses(extra_v6))
    print(
        f"全球生产 Courier 实测补充（{resolved_hosts}/{len(APNS_COURIER_HOSTS)} 节点在线）："
        f"+{len(extra_v4_collapsed)} v4 ({[str(n) for n in extra_v4_collapsed]}) / "
        f"+{len(extra_v6_collapsed)} v6 ({[str(n) for n in extra_v6_collapsed]})"
    )
    return all_v4, all_v6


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
    v4_nets, v6_nets = collect_apns_networks()
    write_rules("apns-ip", v4_nets, v6_nets)
