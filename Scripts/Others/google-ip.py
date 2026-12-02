#!/usr/bin/env python3

import ipaddress
import json
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# Google 官方公布的 IP 范围 JSON：
# - goog.json：Google 拥有的全部公网 IP 段（含 Google 服务与 Google Cloud）
# - cloud.json：Google Cloud 客户资源使用的外部 IP 段
# 按 Google 官方文档方法，从 goog.json 减去 cloud.json 可得到 Google APIs 与自有服务的 IP 段。
# 参考：https://docs.cloud.google.com/vpc/docs/configure-private-google-access
GOOG_IP_RANGES_URL = "https://www.gstatic.com/ipranges/goog.json"
CLOUD_IP_RANGES_URL = "https://www.gstatic.com/ipranges/cloud.json"

# Google 与 YouTube 自有服务的核心 ASN（不含 AS396982 Google Cloud 客户网络与 AS16591 Google Fiber）
GOOGLE_SERVICE_ASNS = (
    15169,  # GOOGLE - Google LLC
    19527,  # GOOGLE-2 - Google LLC
    36040,  # YOUTUBE - Google LLC
    43515,  # YOUTUBE - Google Ireland Limited
)


def fetch_json(url):
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except (URLError, TimeoutError) as error:
            if isinstance(error, HTTPError) or attempt == 2:
                raise
            delay = 2 ** (attempt + 1)
            print(
                f"请求失败：{url}，{error}，{delay} 秒后重试（{attempt + 2}/3）",
                flush=True,
            )
            sleep(delay)
    raise RuntimeError(f"无法获取数据：{url}")


def parse_prefixes(data, label):
    prefixes = data.get("prefixes")
    if not isinstance(prefixes, list) or not prefixes:
        raise ValueError(f"{label} 缺少非空 prefixes 字段")

    ipv4_networks = []
    ipv6_networks = []
    for item in prefixes:
        if not isinstance(item, dict) or not any(
            field in item for field in ("ipv4Prefix", "ipv6Prefix")
        ):
            raise ValueError(f"{label} 包含未知前缀格式：{item}")
        if "ipv4Prefix" in item:
            network = ipaddress.IPv4Network(item["ipv4Prefix"], strict=False)
            if not network.is_global:
                raise ValueError(f"{label} 包含无效的公网 IPv4 CIDR：{item['ipv4Prefix']}")
            ipv4_networks.append(network)
        if "ipv6Prefix" in item:
            network = ipaddress.IPv6Network(item["ipv6Prefix"], strict=False)
            if not network.is_global:
                raise ValueError(f"{label} 包含无效的公网 IPv6 CIDR：{item['ipv6Prefix']}")
            ipv6_networks.append(network)

    if not ipv4_networks or not ipv6_networks:
        raise ValueError(
            f"{label} 缺少完整的 IPv4/IPv6 前缀：IPv4={len(ipv4_networks)}，IPv6={len(ipv6_networks)}"
        )
    return ipv4_networks, ipv6_networks


def subtract_networks(base_networks, excluded_networks):
    remaining = list(ipaddress.collapse_addresses(base_networks))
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


def google_service_networks():
    goog_data = fetch_json(GOOG_IP_RANGES_URL)
    cloud_data = fetch_json(CLOUD_IP_RANGES_URL)

    goog_v4, goog_v6 = parse_prefixes(goog_data, "Google goog.json")
    cloud_v4, cloud_v6 = parse_prefixes(cloud_data, "Google cloud.json")

    service_v4 = subtract_networks(goog_v4, cloud_v4)
    service_v6 = subtract_networks(goog_v6, cloud_v6)
    if not service_v4 or not service_v6:
        raise ValueError(
            f"Google 服务 IP 差集结果为空：IPv4={len(service_v4)}，IPv6={len(service_v6)}"
        )

    # 校验差集与 cloud.json 完全不重叠
    collapsed_cloud_v4 = list(ipaddress.collapse_addresses(cloud_v4))
    collapsed_cloud_v6 = list(ipaddress.collapse_addresses(cloud_v6))
    if any(n.overlaps(c) for n in service_v4 for c in collapsed_cloud_v4):
        raise ValueError("Google 服务 IPv4 差集仍包含 cloud.json 重叠网段")
    if any(n.overlaps(c) for n in service_v6 for c in collapsed_cloud_v6):
        raise ValueError("Google 服务 IPv6 差集仍包含 cloud.json 重叠网段")

    print(
        f"Google 官方 IP：goog.json({len(goog_v4)} v4 / {len(goog_v6)} v6) - "
        f"cloud.json({len(cloud_v4)} v4 / {len(cloud_v6)} v6) = "
        f"{len(service_v4)} v4 / {len(service_v6)} v6"
    )
    return list(service_v4) + list(service_v6)


def write_rules(name, networks, asns=()):
    networks = sorted(
        networks, key=lambda item: (item.version, int(item.network_address), item.prefixlen)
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
    google_ips = google_service_networks()
    write_rules("google-ip", google_ips, asns=GOOGLE_SERVICE_ASNS)
