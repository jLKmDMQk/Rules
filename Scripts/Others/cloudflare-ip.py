#!/usr/bin/env python3

import ipaddress
import json
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# Cloudflare 官方 IP 列表 API（与 https://www.cloudflare.com/ips-v4/ 和 /ips-v6/ 一致）
CLOUDFLARE_IPS_URL = "https://api.cloudflare.com/client/v4/ips"

# Cloudflare 核心 ASN（主网络 + Spectrum/Magic Transit）
CLOUDFLARE_ASNS = (
    13335,   # CLOUDFLARENET - Cloudflare, Inc.
    209242,  # CLOUDFLARESPECTRUM - Cloudflare London, LLC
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


def cloudflare_networks():
    data = fetch_json(CLOUDFLARE_IPS_URL)
    if not isinstance(data, dict) or not data.get("success"):
        raise ValueError(f"Cloudflare API 返回异常：{data}")
    result = data.get("result")
    if not isinstance(result, dict):
        raise ValueError(f"Cloudflare API 缺少 result 字段：{data}")

    ipv4_raw = result.get("ipv4_cidrs")
    ipv6_raw = result.get("ipv6_cidrs")
    if not isinstance(ipv4_raw, list) or not ipv4_raw:
        raise ValueError("Cloudflare API 缺少非空 ipv4_cidrs")
    if not isinstance(ipv6_raw, list) or not ipv6_raw:
        raise ValueError("Cloudflare API 缺少非空 ipv6_cidrs")

    ipv4_networks = []
    for cidr in ipv4_raw:
        net = ipaddress.IPv4Network(cidr, strict=False)
        if not net.is_global:
            raise ValueError(f"Cloudflare 包含无效公网 IPv4 CIDR：{cidr}")
        ipv4_networks.append(net)

    ipv6_networks = []
    for cidr in ipv6_raw:
        net = ipaddress.IPv6Network(cidr, strict=False)
        if not net.is_global:
            raise ValueError(f"Cloudflare 包含无效公网 IPv6 CIDR：{cidr}")
        ipv6_networks.append(net)

    ipv4_collapsed = list(ipaddress.collapse_addresses(ipv4_networks))
    ipv6_collapsed = list(ipaddress.collapse_addresses(ipv6_networks))
    print(f"Cloudflare 官方 IP：{len(ipv4_collapsed)} v4 / {len(ipv6_collapsed)} v6")
    return ipv4_collapsed, ipv6_collapsed


def write_rules(name, ipv4_networks, ipv6_networks, asns=()):
    networks = sorted(
        list(ipv4_networks) + list(ipv6_networks),
        key=lambda item: (item.version, int(item.network_address), item.prefixlen),
    )
    cidrs = [str(network) for network in networks]
    ipv4_cidrs = [str(network) for network in sorted(ipv4_networks)]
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
        # 保留原有 cf-ipv4.list 产物以兼容已有引用
        "list/cf-ipv4.list": "\n".join(ipv4_cidrs) + "\n",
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
    print(f"{name}：生成 {len(cidrs)} 条 CIDR，{len(asns)} 条 ASN，5 种格式（含 cf-ipv4.list）")


if __name__ == "__main__":
    v4_nets, v6_nets = cloudflare_networks()
    write_rules("cloudflare-ip", v4_nets, v6_nets, asns=CLOUDFLARE_ASNS)
