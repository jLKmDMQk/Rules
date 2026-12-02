"""Mihomo (Clash Meta) rule normalization, ruleset builder, and MRS binary compiler.

References:
- https://wiki.metacubex.one/config/rules/
- https://wiki.metacubex.one/config/rule-providers/
- https://github.com/MetaCubeX/mihomo (rules/parser.go, rules/provider/mrs_converter.go)
"""

from __future__ import annotations

import gzip
import ipaddress
import os
import platform
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from rules_builder.core.surge_ruleset import (
    DEFAULT_EXCLUDED_RULE_TYPES,
    PORT_CMP_RE,
    PORT_RANGE_RE,
    PORT_SINGLE_RE,
    SurgeRule,
    build_ruleset,
    parse_rule,
    split_top_level_commas,
)

MrsCompiler = Callable[[str, str], bytes]

MIHOMO_RELEASES_LATEST_URL = "https://github.com/MetaCubeX/mihomo/releases/latest"
MIHOMO_DOWNLOAD_TEMPLATE = (
    "https://github.com/MetaCubeX/mihomo/releases/download/{tag}/mihomo-{platform_key}-{tag}.gz"
)
MIHOMO_USER_AGENT = "Mozilla/5.0"

# Canonical output order for Mihomo classical rule-providers.
MIHOMO_RULE_TYPE_ORDER: tuple[str, ...] = (
    "DOMAIN",
    "DOMAIN-SUFFIX",
    "DOMAIN-KEYWORD",
    "DOMAIN-WILDCARD",
    "DOMAIN-REGEX",
    "PROCESS-NAME",
    "PROCESS-PATH",
    "DST-PORT",
    "SRC-PORT",
    "IN-PORT",
    "SRC-IP-CIDR",
    "NETWORK",
    "IP-CIDR",
    "IP-CIDR6",
    "IP-ASN",
    "GEOIP",
    "AND",
    "OR",
    "NOT",
)

MIHOMO_RULE_TYPE_RANK: dict[str, int] = {
    rule_type: idx for idx, rule_type in enumerate(MIHOMO_RULE_TYPE_ORDER)
}

MIHOMO_VALID_MRS_BEHAVIORS: frozenset[str] = frozenset({"domain", "ipcidr"})


def convert_port_expr_to_mihomo(expr: str) -> str | None:
    """Convert a Surge port expression to Mihomo unsigned range syntax.

    Mihomo accepts single ports (`80`) and inclusive ranges (`80-443`), but not
    Surge comparison operators (`>=80`, `<=443`, `>80`, `<443`).
    """
    v = expr.strip()
    if PORT_SINGLE_RE.fullmatch(v):
        port = int(v)
        return str(port) if 0 <= port <= 65535 else None

    m_range = PORT_RANGE_RE.fullmatch(v)
    if m_range:
        lo, hi = int(m_range.group(1)), int(m_range.group(2))
        return f"{lo}-{hi}" if 0 <= lo <= hi <= 65535 else None

    m_cmp = PORT_CMP_RE.fullmatch(v)
    if m_cmp:
        op, port = m_cmp.group(1), int(m_cmp.group(2))
        if not (0 <= port <= 65535):
            return None
        if op == ">=":
            return f"{port}-65535"
        if op == ">":
            return f"{port + 1}-65535" if port < 65535 else None
        if op == "<=":
            return f"0-{port}"
        if op == "<":
            return f"0-{port - 1}" if port > 0 else None

    return None


def _convert_logical_rule_to_mihomo(rule: SurgeRule) -> SurgeRule | None:
    v = rule.value.strip()
    if not (v.startswith("(") and v.endswith(")")):
        return None
    inner = v[1:-1].strip()
    if not inner:
        return None
    sub_items = split_top_level_commas(inner)
    if rule.rule_type == "NOT":
        if len(sub_items) != 1:
            return None
    elif len(sub_items) < 2:
        return None

    converted_subs: list[SurgeRule] = []
    for item in sub_items:
        s = item.strip()
        if not (s.startswith("(") and s.endswith(")")):
            return None
        parsed_sub = parse_rule(s[1:-1], depth=1)
        if parsed_sub is None:
            return None
        mihomo_sub = convert_rule_to_mihomo(parsed_sub)
        if mihomo_sub is None:
            return None
        converted_subs.append(mihomo_sub)

    canonical_val = "(" + ",".join(f"({sub.format()})" for sub in converted_subs) + ")"
    return SurgeRule(rule_type=rule.rule_type, value=canonical_val)


def convert_rule_to_mihomo(rule: SurgeRule) -> SurgeRule | None:
    """Translate a normalized SurgeRule into a strict Mihomo classical rule.

    Returns None for Surge-only rule types unsupported by Mihomo classical
    rule-providers (such as USER-AGENT, URL-REGEX, HOSTNAME-TYPE, SUBNET,
    DEVICE-NAME, MAC-ADDRESS, CELLULAR-*, DOMAIN-SET, RULE-SET, SCRIPT).
    """
    t = rule.rule_type
    val = rule.value

    if t in ("DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "DOMAIN-WILDCARD"):
        if not val or "," in val:
            return None
        return SurgeRule(t, val)

    if t == "PROCESS-NAME":
        # Mihomo PROCESS-NAME does not accept Surge's `include-children` flag
        # and ParseRulePayload splits strictly on commas.
        if not val or "," in val:
            return None
        return SurgeRule("PROCESS-NAME", val)

    if t in ("DEST-PORT", "SRC-PORT", "IN-PORT"):
        port_expr = convert_port_expr_to_mihomo(val)
        if port_expr is None:
            return None
        mihomo_type = "DST-PORT" if t == "DEST-PORT" else t
        return SurgeRule(mihomo_type, port_expr)

    if t == "SRC-IP":
        try:
            net = ipaddress.ip_network(val, strict=False)
        except ValueError:
            return None
        return SurgeRule("SRC-IP-CIDR", str(net))

    if t == "PROTOCOL":
        upper = val.upper()
        if upper not in ("TCP", "UDP"):
            return None
        return SurgeRule("NETWORK", upper)

    if t == "IP-CIDR":
        try:
            net4 = ipaddress.IPv4Network(val, strict=False)
        except ValueError:
            return None
        return SurgeRule("IP-CIDR", str(net4))

    if t == "IP-CIDR6":
        try:
            net6 = ipaddress.IPv6Network(val, strict=False)
        except ValueError:
            return None
        return SurgeRule("IP-CIDR6", str(net6))

    if t == "IP-ASN":
        if not val.isdigit():
            return None
        return SurgeRule("IP-ASN", val)

    if t == "GEOIP":
        upper = val.upper()
        if upper == "UNKNOWN":
            return None
        return SurgeRule("GEOIP", upper)

    if t in ("AND", "OR", "NOT"):
        return _convert_logical_rule_to_mihomo(rule)

    return None


def _mihomo_sort_key(rule: SurgeRule) -> tuple[int, int, int, int, str]:
    rank = MIHOMO_RULE_TYPE_RANK[rule.rule_type]
    if rule.rule_type in ("IP-CIDR", "IP-CIDR6", "SRC-IP-CIDR"):
        net = ipaddress.ip_network(rule.value, strict=False)
        return (rank, net.version, int(net.network_address), net.prefixlen, "")
    if rule.rule_type == "IP-ASN":
        return (rank, 0, int(rule.value), 0, "")
    return (rank, 0, 0, 0, rule.value)


def build_mihomo_ruleset(
    *,
    domains: Iterable[str] = (),
    suffixes: Iterable[str] = (),
    rules: Iterable[SurgeRule] = (),
    excluded_domains: set[str] | None = None,
    excluded_suffixes: set[str] | None = None,
    excluded_types: Iterable[str] = DEFAULT_EXCLUDED_RULE_TYPES,
    allowed_cctlds: Iterable[str] = (),
) -> list[SurgeRule]:
    """Build a strictly Mihomo-compliant, deduplicated, sorted classical ruleset."""
    surge_rules = build_ruleset(
        domains=domains,
        suffixes=suffixes,
        rules=rules,
        excluded_domains=excluded_domains,
        excluded_suffixes=excluded_suffixes,
        excluded_types=excluded_types,
        allowed_cctlds=allowed_cctlds,
    )
    deduped: dict[tuple[str, str], SurgeRule] = {}
    for rule in surge_rules:
        converted = convert_rule_to_mihomo(rule)
        if converted is None:
            continue
        deduped.setdefault(converted.key(), converted)
    return sorted(deduped.values(), key=_mihomo_sort_key)


def _detect_mihomo_platform_key() -> str:
    system = platform.system().lower()
    machine = platform.machine().lower()

    if machine in ("x86_64", "amd64"):
        arch = "amd64-compatible"
    elif machine in ("aarch64", "arm64"):
        arch = "arm64"
    else:
        raise RuntimeError(f"暂不支持当前 CPU 架构自动下载 mihomo：{system}/{machine}")

    if system not in ("linux", "darwin"):
        raise RuntimeError(f"暂不支持当前操作系统自动下载 mihomo：{system}/{machine}")

    return f"{system}-{arch}"


def _resolve_latest_mihomo_tag(*, timeout: int = 30, retries: int = 4) -> str:
    """Resolve latest MetaCubeX/mihomo release tag via redirect (no GitHub API quota)."""
    req = Request(
        MIHOMO_RELEASES_LATEST_URL,
        method="HEAD",
        headers={"User-Agent": MIHOMO_USER_AGENT},
    )
    for attempt in range(retries):
        try:
            with urlopen(req, timeout=timeout) as resp:
                final_url = resp.geturl().rstrip("/")
            tag = final_url.rsplit("/", 1)[-1]
            if not tag.startswith("v"):
                raise ValueError(f"无法从重定向 URL 解析 mihomo 版本号：{final_url}")
            return tag
        except (HTTPError, URLError, TimeoutError, ValueError) as exc:
            if attempt == retries - 1:
                raise RuntimeError(f"获取最新 mihomo 版本失败：{exc}") from exc
            sleep(2 ** (attempt + 1))
    raise RuntimeError("获取最新 mihomo 版本失败")


def _download_bytes(url: str, *, timeout: int = 60, retries: int = 4) -> bytes:
    req = Request(url, headers={"User-Agent": MIHOMO_USER_AGENT})
    for attempt in range(retries):
        try:
            with urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except (HTTPError, URLError, TimeoutError) as exc:
            if attempt == retries - 1:
                raise RuntimeError(f"下载 mihomo 失败（{url}）：{exc}") from exc
            sleep(2 ** (attempt + 1))
    raise RuntimeError(f"下载 mihomo 失败：{url}")


def ensure_mihomo(
    root_dir: Path,
    *,
    mihomo_bin: str | Path | None = None,
    refresh: bool = False,
) -> Path:
    """Locate or download the official Mihomo binary for compiling `.mrs` rulesets."""
    explicit = mihomo_bin or os.environ.get("MIHOMO_BIN")
    if explicit:
        candidate = Path(explicit).expanduser().resolve()
        if not candidate.is_file() or not os.access(candidate, os.X_OK):
            raise FileNotFoundError(f"指定的 mihomo 可执行文件无效：{candidate}")
        return candidate

    if not refresh:
        on_path = shutil.which("mihomo")
        if on_path:
            return Path(on_path)

    cached = root_dir / "dependence" / "bin" / "mihomo"
    if not refresh and cached.is_file() and os.access(cached, os.X_OK):
        return cached

    platform_key = _detect_mihomo_platform_key()
    tag = _resolve_latest_mihomo_tag()
    download_url = MIHOMO_DOWNLOAD_TEMPLATE.format(tag=tag, platform_key=platform_key)
    print(f"下载 Mihomo {tag}（{platform_key}）以编译 .mrs 规则集...", flush=True)

    gz_bytes = _download_bytes(download_url)
    binary_bytes = gzip.decompress(gz_bytes)

    cached.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=cached.parent, prefix=".mihomo-", delete=False) as tmp:
        tmp.write(binary_bytes)
        tmp_path = Path(tmp.name)
    try:
        tmp_path.chmod(0o755)
        tmp_path.replace(cached)
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink()
        raise

    ver = subprocess.run(
        [str(cached), "-v"],
        capture_output=True,
        text=True,
        check=True,
    )
    first_line = ver.stdout.strip().splitlines()[0] if ver.stdout.strip() else tag
    print(f"已就绪：{first_line}", flush=True)
    return cached


class MihomoConverter:
    """Thread-safe wrapper around `mihomo convert-ruleset <behavior> yaml <src> <dst>`."""

    def __init__(self, binary_path: Path) -> None:
        self.binary_path = binary_path

    def __call__(self, behavior: str, yaml_content: str) -> bytes:
        if behavior not in MIHOMO_VALID_MRS_BEHAVIORS:
            raise ValueError(
                f"Mihomo MRS 仅支持 {sorted(MIHOMO_VALID_MRS_BEHAVIORS)} 行为，不支持：{behavior!r}"
            )
        with tempfile.TemporaryDirectory(prefix="mihomo-mrs-") as tmp:
            tmp_dir = Path(tmp)
            src = tmp_dir / "input.yaml"
            dst = tmp_dir / "output.mrs"
            src.write_text(yaml_content, encoding="utf-8")

            proc = subprocess.run(
                [
                    str(self.binary_path),
                    "convert-ruleset",
                    behavior,
                    "yaml",
                    str(src),
                    str(dst),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            combined_output = "\n".join(
                part.strip() for part in (proc.stdout, proc.stderr) if part.strip()
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    f"mihomo convert-ruleset ({behavior}) 失败（退出码 {proc.returncode}）：{combined_output}"
                )
            if "skip invalid" in combined_output or "invalid Ipcidr" in combined_output:
                raise RuntimeError(
                    f"mihomo convert-ruleset ({behavior}) 检测到非法条目被跳过：{combined_output}"
                )
            if not dst.is_file() or dst.stat().st_size == 0:
                raise RuntimeError(f"mihomo convert-ruleset ({behavior}) 未生成有效 .mrs 文件")
            return dst.read_bytes()
