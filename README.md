# Rules

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)

基于纯 Python（零第三方依赖）与 TOML 声明式配置构建的个人网络分流规则集仓库。通过 GitHub Actions 每日定时拉取权威官方数据源与上游社区规则，自动去重、合并 CIDR 并输出至各客户端专属分支。

## 特性

- **零第三方依赖**：仅使用 Python 3.11+ 标准库（`tomllib`、`ipaddress`、`urllib`、`concurrent.futures` 等），CI 运行于 Python 3.15。
- **配置与代码分离**：所有站点规则集、运营商 IP 列表与本地 DNS 映射均在 `configs/*.toml` 中声明式维护，新增常规站点无需改代码。
- **智能去重与聚合**：
  - 域名自动执行父后缀覆盖去重、IDN Punycode 归一化及裸 2 字母 ccTLD 防污染保护（按需显式放行如 `china-max` 的 `.cn`）。
  - IPv4 / IPv6 网段自动执行 CIDR 聚合（`collapse_addresses`）与合法性校验。
  - Surge `RULE-SET` 支持全部规则类型归一化、跨客户端别名转换（Clash / Quantumult X → Surge），默认剥离 `no-resolve` / `extended-matching` 并过滤 `DOMAIN-KEYWORD` / `DOMAIN-WILDCARD`。
  - Clash / Mihomo 规则集严格遵守 Mihomo 规范：站点同时生成 `domain` YAML、`domain` 二进制 `.mrs` 与 `classical` 综合 `*-ruleset.yaml`（自动转换 `DST-PORT` / `SRC-IP-CIDR` / `NETWORK` 并过滤 Surge 专属规则如 `USER-AGENT` / `URL-REGEX` / `HOSTNAME-TYPE`）；IP 列表同时生成 `ipcidr` YAML、`ipcidr` 二进制 `.mrs` 与含 ASN 的 `classical` `*-ruleset.yaml`。
- **并发构建与原子发布**：DAG 自动解析目标依赖，并发拉取并缓存远端 URL，自动拉取官方最新版 Mihomo 编译 `.mrs`，全量构建先写入临时目录校验通过后再原子切换，避免半成品污染发布分支。

## 产物分支与订阅方式

每日北京时间 `03:37`（UTC `19:37`）自动构建并强制推送至以下 6 个独立分支，同时刷新 jsDelivr CDN 缓存：

| 分支 | 用途 / 格式说明 |
| :--- | :--- |
| `releases` | **统一归类产物分支**（推荐）：按 `<格式大类>/<归属分组>/<文件名>` 两级目录组织全部产物（多厂商聚合混合规则统一归入 `hybrid/`） |
| `surge` | Surge `DOMAIN-SET`（`*-domain.list`）、`RULE-SET`（`*-ruleset.list`）及本地 DNS 映射模块（`local-dns-mapping.sgmodule`） |
| `clash` | Clash / Mihomo `rule-providers`：站点包含 `*-domain.yaml`（`domain`）、`*-domain.mrs`（`domain` 二进制）与 `*-ruleset.yaml`（`classical`）；IP 包含 `*-ip.yaml`（`ipcidr`）、`*-ip.mrs`（`ipcidr` 二进制）与 `*-ip-ruleset.yaml`（`classical`，含 ASN） |
| `list` | 纯域名列表与纯 CIDR 列表（`*.list`） |
| `routeros` | MikroTik RouterOS `/ip` & `/ipv6` `firewall address-list` 脚本（`*.rsc`） |
| `smartdns` | SmartDNS `whitelist-ip.conf` |

### `releases` 分支目录结构

`releases` 分支包含上述 5 个扁平分支的完整镜像，按两级目录组织：

```text
releases/
├── surge/
│   ├── alibaba/      # alibaba-domain.list, alibaba-ruleset.list
│   ├── anthropic/    # anthropic-domain.list, anthropic-ruleset.list, anthropic-ip-ruleset.list
│   ├── google/       # google-domain.list, google-ruleset.list, google-ip-ruleset.list
│   ├── telegram/     # telegram-domain.list, telegram-ruleset.list, telegram-{,fi,in,nl,sg,us}-ip-ruleset.list
│   ├── tencent/      # tencent-domain.list, tencent-ruleset.list
│   ├── lan/          # lan-domain.list, lan-ruleset.list, lan-ip-ruleset.list
│   ├── meta/         # meta-domain.list, meta-ruleset.list, meta-ip-ruleset.list
│   ├── jd_price/     # jd_price.js, jd_price.sgmodule（京东历史比价 Surge 模块与脚本）
│   ├── hybrid/       # china-site / china-max-site / china-ip / overseas-site / ai / cryptocurrency / porn / local-dns-mapping.sgmodule
│   └── ...           # apns, apple, baidu, bilibili, bytedance, cloudflare, muse, openai, qihoo, speedtest, whatsapp
├── clash/            # 同上：<group>/*-domain.{yaml,mrs}、*-ruleset.yaml、*-ip.{yaml,mrs}、*-ip-ruleset.yaml（含 hybrid/always-real-ip-*）
├── list/             # 同上：<group>/<file>.list（含 sharepoint/）
├── routeros/         # 同上：<group>/<file>.rsc（含 cernet/、cmcc/、unicom/、github/、sharepoint/）
└── smartdns/
    └── hybrid/       # whitelist-ip.conf
```

订阅链接模板：

- **`releases` 分支（按目录归类）**：
  - GitHub Raw：`https://raw.githubusercontent.com/jLKmDMQk/Rules/releases/<format>/<group>/<file>`
  - jsDelivr CDN：`https://cdn.jsdelivr.net/gh/jLKmDMQk/Rules@releases/<format>/<group>/<file>`
- **兼容扁平分支（保持原有路径不变）**：
  - GitHub Raw：`https://raw.githubusercontent.com/jLKmDMQk/Rules/<branch>/<file>`
  - jsDelivr CDN：`https://cdn.jsdelivr.net/gh/jLKmDMQk/Rules@<branch>/<file>`

示例：

- Surge Google 规则集：`https://cdn.jsdelivr.net/gh/jLKmDMQk/Rules@releases/surge/google/google-ruleset.list`
- Surge Telegram 新加坡 DC5 IP：`https://cdn.jsdelivr.net/gh/jLKmDMQk/Rules@releases/surge/telegram/telegram-sg-ip-ruleset.list`
- Surge 京东历史比价模块：`https://raw.githubusercontent.com/jLKmDMQk/Rules/releases/surge/jd_price/jd_price.sgmodule`
- Mihomo Overseas 域名集（MRS）：`https://cdn.jsdelivr.net/gh/jLKmDMQk/Rules@releases/clash/hybrid/overseas-site-domain.mrs`
- Mihomo Google 综合规则集（classical）：`https://cdn.jsdelivr.net/gh/jLKmDMQk/Rules@releases/clash/google/google-ruleset.yaml`
- Mihomo Always Real IP（MRS，适用于 `fake-ip-filter`）：`https://cdn.jsdelivr.net/gh/jLKmDMQk/Rules@releases/clash/hybrid/always-real-ip-domain.mrs`
- RouterOS 国内 IP 地址池：`https://cdn.jsdelivr.net/gh/jLKmDMQk/Rules@releases/routeros/hybrid/china-ip-list.rsc`

## 规则集一览

### 1. 动态官方 IP 规则集

均直接从官方 API / 文档 / BGP 路由实时计算并输出 `list`、`surge`、`clash`（含 `.yaml` 与 `.mrs`）、`routeros`（部分附带额外兼容文件）：

| 目标 | 产物前缀 | 数据源与处理逻辑 |
| :--- | :--- | :--- |
| `ai-ip` | `anthropic-ip`、`openai-ip` | Anthropic 官方文档 + AWS 全商用区域端点 DoH 探测（含 AS399358）；OpenAI 官方 JSON |
| `apns-ip` | `apns-ip` | Apple 102266 官方文档 + 全球 15 组 Courier 节点 DoH 实测补充（排除 17.253.0.0/16 通用 CDN） |
| `cloudflare-ip` | `cloudflare-ip`（另含 `list/cf-ipv4.list`） | Cloudflare 官方 `/client/v4/ips?networks=jdcloud` API（剔除中国大陆 JD Cloud 节点网段，含 AS13335、AS209242） |
| `google-ip` | `google-ip` | Google 官方 `goog.json` 减去 `cloud.json` 差集（含 AS15169、AS19527、AS36040、AS43515） |
| `lan-ip` | `lan-ip` | IANA Special-Purpose IPv4/IPv6 CSV + 组播段，排除 Fake-IP（`198.18.0.0/15`）、IPv4-mapped 与 NAT64 |
| `meta-ip` | `meta-ip` | RIPEstat Meta (Facebook) 官方 BGP 宣告前缀（含 AS32934 主网与 AS63293 边缘 CDN） |
| `telegram-ip` | `telegram-ip`、`telegram-{fi,in,nl,sg,us}-ip` | Telegram 官方 `cidr.txt` + RIPEstat 5 大官方 ASN 按 BGP LPM 无重叠分区 |
| `github-ip` | `routeros/github-ip-list.rsc` | GitHub `/meta` API（`web` / `api` / `git` / `hooks` IPv4 段） |
| `sharepoint` | `routeros/sharepoint-ip-list.rsc`、`list/sharepoint-domain.list` | Microsoft 365 Worldwide & China 官方 Endpoints |

### 2. 声明式 IP 列表（`configs/ip_lists.toml`）

- `china-ip`：中国大陆 IP（输出 `list`、`surge`、`smartdns`、`clash` 含 `.yaml` / `.mrs` / `-ruleset.yaml`、`routeros`）
- `cernet`、`cmcc-ip`、`unicom_cnc-ip`：教育网 / 移动 / 联通 RouterOS 地址列表（`*.rsc`）

### 3. 站点规则集（`configs/sites.toml`）

- **综合分流**：`china`、`china-max`、`overseas`（排除 `apple@all`）、`always-real-ip`（Mihomo `fake-ip-filter` 专用）、`lan`（融合 IANA 本地服务 `.arpa` 区域与 `lan-ip`）
- **国际服务**：`ai`、`anthropic`、`apns`、`apple`、`cloudflare`、`cryptocurrency`、`google`、`meta`（Facebook / Meta 全家桶）、`muse`（Meta Muse）、`openai`、`porn`、`speedtest`、`telegram`、`whatsapp`
- **国内服务**：`360`（产物前缀 `qihoo`）、`alibaba`、`baidu`、`bilibili`、`bytedance`、`tencent`

### 4. 派生模块与静态产物（`configs/dns_mapping.toml` / `configs/static_assets.toml`）

- `local-dns-mapping`：聚合国内主流大厂域名与局域网域名，生成 `surge/local-dns-mapping.sgmodule`。
- `jd_price`：京东商品详情页历史比价 Surge 专用优化脚本与模块，归档至 `releases` 分支 `surge/jd_price/{jd_price.js,jd_price.sgmodule}`。

## 项目结构

```text
.
├── .github/workflows/job.yaml   # CI：PR 测试校验 + 定时/推送构建、多分支发布与 CDN 刷新
├── Assets/                      # 静态产物源文件（脚本、Surge 模块等，归档至 releases 分支）
├── Rules/                       # 手工维护的补充规则（直接本地读取）
├── configs/
│   ├── dependencies.toml        # 上游 Git 依赖仓库
│   ├── sites.toml               # 25 个站点规则集声明
│   ├── ip_lists.toml            # 声明式 IP 列表任务
│   ├── dns_mapping.toml         # Local DNS Mapping 模块配置
│   └── static_assets.toml       # 静态产物归档发布配置
├── rules_builder/
│   ├── cli.py                   # CLI 入口
│   ├── config.py                # TOML 配置加载与严格校验
│   ├── pipeline.py              # DAG 编排、并发执行与原子发布
│   ├── core/                    # HTTP/DoH 缓存客户端、IP 运算、Git 依赖、Geosite、Surge 解析器、Mihomo 规范与 MRS 编译
│   ├── emitters/                # 各客户端格式输出器
│   └── providers/               # 动态官方 IP / DNS 区域抓取器
├── tests/                       # 标准库 unittest 单元测试
├── LICENSE                      # MIT + NO CLAUDE License (MITNC-1.0)
└── pyproject.toml
```

## 本地使用

环境要求：**Python 3.11+** 与 `git`，无需安装额外 Python 包（编译 `.mrs` 时若本机未安装 `mihomo` 会自动下载官方最新二进制至 `dependence/bin/mihomo`，亦可通过 `--mihomo-bin` 或 `MIHOMO_BIN` 指定路径）。

```bash
# 校验所有 TOML 配置、依赖关系和本地文件引用
python3 -m rules_builder validate

# 查看全部可构建目标
python3 -m rules_builder list

# 全量构建（产物输出至 ./result/）
python3 -m rules_builder build

# 按需构建指定目标（自动解析并补跑其前置依赖，如 lan 会自动先构建 lan-ip）
python3 -m rules_builder build google lan

# 跳过重新拉取已有 ./dependence/，或强制重新拉取上游仓库与最新 mihomo
python3 -m rules_builder build --skip-deps
python3 -m rules_builder build --refresh-deps

# 运行单元测试
python3 -m unittest discover -s tests -v
```

## 维护指南

### 新增或修改站点规则

1. 如需手工补充域名/进程规则，在 `Rules/` 下新增或编辑 `.list` 文件。
2. 编辑 `configs/sites.toml`，添加一个 `[sites.<name>]` 表：

```toml
[sites.example]
group = "example" # releases/<format>/<group>/ 归属目录（聚合规则请用 "hybrid"）
depends = []      # 可选：依赖的 IP provider（如 "google-ip"）
rule_sets = [
    "local:Rules/example.list",                          # 本仓库本地文件
    "generated:surge/example-ip-ruleset.list",           # 前置阶段生成的产物
    "acl4ssr:Clash/Ruleset/Example.list",                # dependence/ACL4SSR 内路径（支持 dependencies.toml 中任意仓库名）
    "lm_firefly:Domestic-Services/Example.list",         # dependence/LM-Firefly-Rules 内路径
    "provider:iana-lan-zones",                           # 内存动态规则源
    "https://example.com/upstream.list",                 # 远端 URL（兼容 Surge / QX / Clash classical/domain/ipcidr YAML）
]
domain_lists = []                                        # 纯域名列表或 Clash domain YAML（. / +. 前缀表示后缀）
geosite = ["example@all"]                                # v2fly/domain-list-community 条目
excluded_geosite = []                                    # 排除的 geosite 条目
excluded_domains = []                                    # 精确排除的域名/单标签后缀（不误伤子域）
allowed_cctlds = []                                      # 显式放行的 2 字母 ccTLD（默认拦截防上游污染，如 china-max 放行 ["cn"]）
excluded_rule_types = []                                 # 额外过滤的规则类型

[sites.example.outputs]
surge_domain = "surge/example-domain.list"
surge_ruleset = "surge/example-ruleset.list"
list = "list/example-site.list"
clash_domain = "clash/example-domain.yaml"
clash_domain_mrs = "clash/example-domain.mrs"
clash_ruleset = "clash/example-ruleset.yaml"
```

3. 运行 `python3 -m rules_builder validate` 与 `python3 -m unittest discover -s tests -v` 验证通过即可。

### 新增动态 IP Provider

1. 在 `rules_builder/providers/` 下新建模块并实现 `run(http: HttpClient, output_dir: Path) -> None`，可复用 `rules_builder.core.ip` 与 `rules_builder.emitters.ip.write_standard_ip_bundle`。
2. 在 `rules_builder/providers/__init__.py` 的 `IP_PROVIDERS` 中注册名称。

## 上游数据源致谢

- [v2fly/domain-list-community](https://github.com/v2fly/domain-list-community)
- [Loyalsoldier/surge-rules](https://github.com/Loyalsoldier/surge-rules)
- [ACL4SSR/ACL4SSR](https://github.com/ACL4SSR/ACL4SSR)
- [LM-Firefly/Rules](https://github.com/LM-Firefly/Rules)
- [dler-io/Rules](https://github.com/dler-io/Rules)、[sve1r/Rules-For-Quantumult-X](https://github.com/sve1r/Rules-For-Quantumult-X)、[GeQ1an/Rules](https://github.com/GeQ1an/Rules)、[Hackl0us/SS-Rule-Snippet](https://github.com/Hackl0us/SS-Rule-Snippet)、[zqzess/rule_for_quantumultX](https://github.com/zqzess/rule_for_quantumultX)
- [gaoyifan/china-operator-ip](https://github.com/gaoyifan/china-operator-ip)
- [blackmatrix7/ios_rule_script](https://github.com/blackmatrix7/ios_rule_script)（已归档，仅少量未标注外部上游的规则仍保留引用）
- 以及 Anthropic、OpenAI、Apple、Cloudflare、Google、IANA、Telegram / RIPEstat、GitHub、Microsoft 365 等官方数据源与社区维护规则列表。

## 许可证

本仓库的原创代码、配置与自维护规则采用 [MIT + NO CLAUDE License (`MITNC-1.0`)](LICENSE)（SPDX：`LicenseRef-MITNC-1.0`，源自 [the-shop/mitnc](https://github.com/the-shop/mitnc)）。

> 引用自上游第三方项目的数据源、规则集及改编脚本（如 `Assets/surge/jd_price/jd_price.js`）仍受其各自原有许可协议与版权声明约束。
