"""Parser, deduplicator, and builder for Surge RULE-SET and domain lists.

Refactored from Scripts/Utils/surge_ruleset.py into a pure in-memory library.
Reference: https://manual.nssurge.com/rules/overview.html
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

# Canonical output order: non-DNS rules first, then IP rules, then composite rules.
RULE_TYPE_ORDER: tuple[str, ...] = (
    # Domain rules
    "DOMAIN",
    "DOMAIN-SUFFIX",
    "DOMAIN-KEYWORD",
    "DOMAIN-WILDCARD",
    "DOMAIN-SET",
    # HTTP / Process / Source & Port / Protocol & Network rules
    "USER-AGENT",
    "URL-REGEX",
    "PROCESS-NAME",
    "DEST-PORT",
    "SRC-PORT",
    "IN-PORT",
    "SRC-IP",
    "DEVICE-NAME",
    "MAC-ADDRESS",
    "PROTOCOL",
    "HOSTNAME-TYPE",
    "SUBNET",
    "CELLULAR-RADIO",
    "CELLULAR-CARRIER",
    # IP rules (may trigger DNS unless no-resolve)
    "IP-CIDR",
    "IP-CIDR6",
    "IP-ASN",
    "GEOIP",
    # Logical / Nested / Script rules
    "AND",
    "OR",
    "NOT",
    "RULE-SET",
    "SCRIPT",
)

RULE_TYPE_RANK: dict[str, int] = {
    rule_type: idx for idx, rule_type in enumerate(RULE_TYPE_ORDER)
}

VALID_RULESET_TYPES: frozenset[str] = frozenset(RULE_TYPE_ORDER)

# Default rule types excluded from built site Surge RULE-SET files.
DEFAULT_EXCLUDED_RULE_TYPES: tuple[str, ...] = (
    "DOMAIN-KEYWORD",
    "DOMAIN-WILDCARD",
)

# Cross-client aliases (Quantumult X / Clash / Shadowrocket -> Surge)
RULE_TYPE_ALIASES: dict[str, str] = {
    "HOST": "DOMAIN",
    "HOST-SUFFIX": "DOMAIN-SUFFIX",
    "HOST-KEYWORD": "DOMAIN-KEYWORD",
    "HOST-WILDCARD": "DOMAIN-WILDCARD",
    "IP6-CIDR": "IP-CIDR6",
    "DST-PORT": "DEST-PORT",
    "SRC-IP-CIDR": "SRC-IP",
    "NETWORK": "PROTOCOL",
}

# Allowed per-line flags inside a Surge RULE-SET.
# Note: no-resolve and extended-matching are intentionally stripped so users control them
# on the RULE-SET line itself; pre-matching and dns-failed are top-level only.
ALLOWED_FLAGS: dict[str, set[str]] = {
    "PROCESS-NAME": {"include-children"},
    "SCRIPT": {"requires-resolve"},
}

FLAG_ORDER: tuple[str, ...] = (
    "include-children",
    "requires-resolve",
)

ALLOWED_KV_OPTIONS: dict[str, set[str]] = {
    "RULE-SET": {"update-interval"},
    "DOMAIN-SET": {"update-interval"},
}

PROTOCOL_CANONICAL: dict[str, str] = {
    "http": "HTTP",
    "https": "HTTPS",
    "tcp": "TCP",
    "udp": "UDP",
    "quic": "QUIC",
    "stun": "STUN",
    "mtproto": "MTProto",
    "doh": "DOH",
    "doh3": "DOH3",
    "doq": "DOQ",
    "dot": "DOT",
    "dns": "DNS",
}

HOSTNAME_TYPE_CANONICAL: dict[str, str] = {
    "ipv4": "IPv4",
    "ipv6": "IPv6",
    "domain": "DOMAIN",
    "simple": "SIMPLE",
}

CELLULAR_RADIO_CANONICAL: dict[str, str] = {
    "gprs": "GPRS",
    "edge": "Edge",
    "wcdma": "WCDMA",
    "hsdpa": "HSDPA",
    "hsupa": "HSUPA",
    "cdma1x": "CDMA1x",
    "cdmaevdorev0": "CDMAEVDORev0",
    "cdmaevdoreva": "CDMAEVDORevA",
    "cdmaevdorevb": "CDMAEVDORevB",
    "ehrpd": "eHRPD",
    "hrpd": "HRPD",
    "lte": "LTE",
    "nrnsa": "NRNSA",
    "nr": "NR",
}

SUBNET_TYPE_VALUES: frozenset[str] = frozenset({"WIFI", "WIRED", "CELLULAR"})

PORT_SINGLE_RE = re.compile(r"^(\d+)$")
PORT_RANGE_RE = re.compile(r"^(\d+)-(\d+)$")
PORT_CMP_RE = re.compile(r"^(>=|<=|>|<)(\d+)$")
GEOIP_RE = re.compile(r"^[A-Z]{2}$")
IP_ASN_RE = re.compile(r"^(?:AS)?(\d+)$")
MAC_RE = re.compile(r"^([0-9A-Fa-f]{2})([:\-])([0-9A-Fa-f]{2}\2){4}[0-9A-Fa-f]{2}$")
INT_RE = re.compile(r"^-?\d+$")
DOMAIN_LIST_COMMENT_RE = re.compile(r"[ \t]*(?:#|;|//).*$")

MAX_LOGICAL_DEPTH = 10


@dataclass
class SurgeRule:
    rule_type: str
    value: str
    flags: set[str] = field(default_factory=set)
    kv_options: dict[str, str] = field(default_factory=dict)

    def key(self) -> tuple[str, str]:
        return (self.rule_type, self.value)

    def clone(self) -> SurgeRule:
        return SurgeRule(
            rule_type=self.rule_type,
            value=self.value,
            flags=set(self.flags),
            kv_options=dict(self.kv_options),
        )

    def merge_options_from(self, other: SurgeRule) -> None:
        self.flags.update(other.flags)
        for k, v in other.kv_options.items():
            if k not in self.kv_options:
                self.kv_options[k] = v

    def format_value(self) -> str:
        if self.rule_type in ("AND", "OR", "NOT"):
            return self.value
        needs_quote = (
            "," in self.value
            or self.value.startswith((" ", "\t"))
            or self.value.endswith((" ", "\t"))
        )
        if not needs_quote:
            return self.value
        if '"' not in self.value:
            return f'"{self.value}"'
        if "'" not in self.value:
            return f"'{self.value}'"
        escaped = self.value.replace('"', '\\"')
        return f'"{escaped}"'

    def format(self) -> str:
        parts = [self.rule_type, self.format_value()]
        for flag in FLAG_ORDER:
            if flag in self.flags:
                parts.append(flag)
        for k in sorted(self.kv_options):
            parts.append(f"{k}={self.kv_options[k]}")
        return ",".join(parts)


def _strip_outer_quotes(text: str) -> tuple[str, bool]:
    """Unwrap a single matching pair of outer quotes if they wrap the entire string."""
    if len(text) < 2 or text[0] not in ('"', "'") or text[-1] != text[0]:
        return text, False
    quote = text[0]
    i = 1
    n = len(text)
    while i < n - 1:
        ch = text[i]
        if ch == "\\" and quote == '"' and i + 1 < n - 1 and text[i + 1] == '"':
            i += 2
            continue
        if ch == quote:
            return text, False
        i += 1
    inner = text[1:-1]
    if quote == '"':
        inner = inner.replace('\\"', '"')
    return inner, True


def _strip_inline_comment(line: str) -> str:
    """Strip Surge inline comments (#, ;, //) outside quotes and parentheses."""
    quote: str | None = None
    paren_depth = 0
    n = len(line)
    i = 0
    while i < n:
        ch = line[i]
        if quote is not None:
            if ch == "\\" and quote == '"' and i + 1 < n and line[i + 1] == '"':
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue

        if ch in ('"', "'"):
            quote = ch
        elif ch == "(":
            paren_depth += 1
        elif ch == ")" and paren_depth > 0:
            paren_depth -= 1
        elif paren_depth == 0 and i > 0 and line[i - 1] in (" ", "\t"):
            if ch in ("#", ";") or (ch == "/" and i + 1 < n and line[i + 1] == "/"):
                return line[:i].rstrip()
        i += 1
    return line.rstrip()


def preprocess_line(raw_line: str) -> str | None:
    """Clean raw input line from Surge, Clash (plain/YAML), or Quantumult X lists."""
    line = raw_line.lstrip("\ufeff").replace("\r", "").strip()
    if not line:
        return None
    if line.startswith(("#", ";", "//", "[")):
        return None
    if line.lower() == "payload:":
        return None

    # Strip Clash YAML list marker `- `
    if len(line) >= 2 and line[0] == "-" and line[1] in (" ", "\t"):
        line = line[1:].strip()
        if not line:
            return None

    line = _strip_inline_comment(line)
    if not line or line.startswith(("#", ";", "//")):
        return None

    # Unwrap whole-line quoted entries (e.g. Clash YAML `- 'DOMAIN-SUFFIX,example.com'`)
    if len(line) >= 2 and line[0] in ('"', "'") and line[-1] == line[0]:
        unwrapped, did_unwrap = _strip_outer_quotes(line)
        if did_unwrap:
            line = unwrapped.strip()
            line = _strip_inline_comment(line)

    if not line or line.startswith(("#", ";", "//")):
        return None

    return line


def split_top_level_commas(text: str, track_braces: bool = False) -> list[str]:
    """Split text by commas outside quotes, parentheses, and optionally curly braces."""
    fields: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    paren_depth = 0
    brace_depth = 0
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if quote is not None:
            buf.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < n and text[i + 1] == '"':
                buf.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue

        if ch in ('"', "'"):
            quote = ch
            buf.append(ch)
        elif ch == "(":
            paren_depth += 1
            buf.append(ch)
        elif ch == ")" and paren_depth > 0:
            paren_depth -= 1
            buf.append(ch)
        elif track_braces and ch == "{":
            brace_depth += 1
            buf.append(ch)
        elif track_braces and ch == "}" and brace_depth > 0:
            brace_depth -= 1
            buf.append(ch)
        elif ch == "," and paren_depth == 0 and (not track_braces or brace_depth == 0):
            fields.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1

    fields.append("".join(buf))
    return fields


def _validate_port_expr(val: str) -> str | None:
    v = val.strip()
    m = PORT_SINGLE_RE.fullmatch(v)
    if m:
        port = int(m.group(1))
        return str(port) if 0 <= port <= 65535 else None
    m = PORT_RANGE_RE.fullmatch(v)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        return f"{lo}-{hi}" if 0 <= lo <= hi <= 65535 else None
    m = PORT_CMP_RE.fullmatch(v)
    if m:
        op, port = m.group(1), int(m.group(2))
        return f"{op}{port}" if 0 <= port <= 65535 else None
    return None


def _validate_subnet_expr(val: str) -> str | None:
    v = val.strip()
    if not v:
        return None
    if ":" in v:
        prefix, rest = v.split(":", 1)
        upper_prefix = prefix.upper()
        if upper_prefix == "TYPE":
            upper_rest = rest.strip().upper()
            if upper_rest in SUBNET_TYPE_VALUES:
                return f"TYPE:{upper_rest}"
            return None
        if upper_prefix == "ROUTER":
            try:
                addr = ipaddress.ip_address(rest.strip())
                return f"ROUTER:{addr}"
            except ValueError:
                return None
        if upper_prefix == "MCCMNC":
            digits = rest.strip()
            return f"MCCMNC:{digits}" if digits.isdigit() else None
        if upper_prefix in ("SSID", "BSSID"):
            return f"{upper_prefix}:{rest}" if rest else None
    return v


def _parse_logical_rule(rule_type: str, raw_value: str, depth: int) -> SurgeRule | None:
    if depth >= MAX_LOGICAL_DEPTH:
        return None
    v = raw_value.strip()
    if not (v.startswith("(") and v.endswith(")")):
        return None
    inner = v[1:-1].strip()
    if not inner:
        return None
    sub_items = split_top_level_commas(inner)
    if rule_type == "NOT":
        if len(sub_items) != 1:
            return None
    else:
        if len(sub_items) < 2:
            return None

    parsed_subs: list[SurgeRule] = []
    for item in sub_items:
        s = item.strip()
        if not (s.startswith("(") and s.endswith(")")):
            return None
        sub_rule = parse_rule(s[1:-1], depth=depth + 1)
        if sub_rule is None:
            return None
        parsed_subs.append(sub_rule)

    canonical_val = "(" + ",".join(f"({sub.format()})" for sub in parsed_subs) + ")"
    return SurgeRule(rule_type=rule_type, value=canonical_val)


def _parse_options(
    rule_type: str, extra_fields: Sequence[str]
) -> tuple[set[str], dict[str, str]]:
    allowed_flags = ALLOWED_FLAGS.get(rule_type, set())
    allowed_kv = ALLOWED_KV_OPTIONS.get(rule_type, set())
    flags: set[str] = set()
    kv_options: dict[str, str] = {}

    for raw_opt in extra_fields:
        opt = raw_opt.strip()
        if not opt:
            continue
        opt_lower = opt.lower()
        if opt_lower in allowed_flags:
            flags.add(opt_lower)
        elif "=" in opt:
            k, v = opt.split("=", 1)
            k_lower = k.strip().lower()
            v_clean = v.strip()
            if k_lower in allowed_kv:
                if k_lower == "update-interval" and INT_RE.fullmatch(v_clean):
                    kv_options[k_lower] = v_clean
    return flags, kv_options


DOMAIN_ASCII_RE = re.compile(
    r"^[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?(?:\.[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?)*$"
)


def normalize_domain(raw: str, *, is_suffix: bool = False) -> str | None:
    """Normalize a domain or suffix to lowercase ASCII (IDNA punycode for Unicode IDNs).

    Returns None when empty, containing whitespace/commas/empty labels, failing IDNA
    encoding, or ending with an all-numeric label (e.g. bare IPv4 addresses).
    """
    value = re.sub(r"[ \t]*#.*$", "", raw).strip()
    if is_suffix:
        value = value.lstrip(".")
    value = value.rstrip(".")
    if not value or any(ch.isspace() for ch in value) or "," in value or ".." in value:
        return None
    if not value.isascii():
        try:
            value = value.encode("idna").decode("ascii")
        except UnicodeError:
            return None
    value = value.lower()
    if not DOMAIN_ASCII_RE.fullmatch(value):
        return None
    if value.rsplit(".", 1)[-1].isdigit():
        return None
    return value


def is_disallowed_short_tld(
    domain: str,
    allowed_cctlds: frozenset[str] = frozenset(),
) -> bool:
    """Return True for 1-2 char single-label domains (e.g. ccTLDs) not explicitly allowed.

    Protects service rulesets against upstream regex bugs that accidentally emit bare
    2-letter ccTLDs (such as `DOMAIN-SUFFIX,hk` or `DOMAIN-SUFFIX,ar`), which would
    hijack every domain under that country TLD and subsume legitimate entries.
    """
    clean = domain.strip().lstrip(".").rstrip(".").lower()
    if "." in clean or len(clean) > 2:
        return False
    return clean not in allowed_cctlds


def _normalize_allowed_cctlds(allowed_cctlds: Iterable[str]) -> frozenset[str]:
    return frozenset(
        clean
        for item in allowed_cctlds
        if (clean := item.strip().lstrip(".").rstrip(".").lower())
    )


def parse_rule(raw_line: str, depth: int = 0) -> SurgeRule | None:
    """Parse a single rule line into a normalized SurgeRule suitable for RULE-SET."""
    line = preprocess_line(raw_line) if depth == 0 else raw_line.strip()
    if not line:
        return None

    first_comma = line.find(",")
    if first_comma <= 0:
        return None

    raw_type = line[:first_comma].strip().upper()
    rule_type = RULE_TYPE_ALIASES.get(raw_type, raw_type)
    if rule_type == "FINAL" or rule_type not in VALID_RULESET_TYPES:
        return None

    fields = split_top_level_commas(line, track_braces=(rule_type == "URL-REGEX"))
    if len(fields) < 2:
        return None

    raw_value = fields[1].strip()
    extra_fields = fields[2:]

    if rule_type in ("AND", "OR", "NOT"):
        return _parse_logical_rule(rule_type, raw_value, depth)

    unquoted_value, _ = _strip_outer_quotes(raw_value)
    value = unquoted_value.strip()
    if not value:
        return None

    if rule_type == "DOMAIN":
        normalized = normalize_domain(value, is_suffix=False)
        if normalized is None:
            return None
        value = normalized
    elif rule_type == "DOMAIN-SUFFIX":
        normalized = normalize_domain(value, is_suffix=True)
        if normalized is None:
            return None
        value = normalized
    elif rule_type == "DOMAIN-KEYWORD":
        if not value:
            return None
    elif rule_type == "DOMAIN-WILDCARD":
        if any(ch.isspace() for ch in value):
            return None
    elif rule_type == "IP-CIDR":
        try:
            net = ipaddress.IPv4Network(value, strict=False)
            value = str(net)
        except ValueError:
            try:
                net6 = ipaddress.IPv6Network(value, strict=False)
                rule_type = "IP-CIDR6"
                value = str(net6)
            except ValueError:
                return None
    elif rule_type == "IP-CIDR6":
        try:
            net6 = ipaddress.IPv6Network(value, strict=False)
            value = str(net6)
        except ValueError:
            return None
    elif rule_type == "GEOIP":
        upper = value.upper()
        if upper != "UNKNOWN" and not GEOIP_RE.fullmatch(upper):
            return None
        value = upper
    elif rule_type == "IP-ASN":
        upper = value.upper()
        if upper == "UNKNOWN":
            value = "UNKNOWN"
        else:
            m = IP_ASN_RE.fullmatch(upper)
            if not m:
                return None
            value = m.group(1)
    elif rule_type in ("DEST-PORT", "SRC-PORT", "IN-PORT"):
        validated = _validate_port_expr(value)
        if validated is None:
            return None
        value = validated
    elif rule_type == "SRC-IP":
        try:
            if "/" in value:
                value = str(ipaddress.ip_network(value, strict=False))
            else:
                value = str(ipaddress.ip_address(value))
        except ValueError:
            return None
    elif rule_type == "MAC-ADDRESS":
        if not MAC_RE.fullmatch(value):
            return None
        value = value.replace("-", ":").upper()
    elif rule_type == "PROTOCOL":
        canonical = PROTOCOL_CANONICAL.get(value.lower())
        if canonical is None:
            return None
        value = canonical
    elif rule_type == "HOSTNAME-TYPE":
        canonical = HOSTNAME_TYPE_CANONICAL.get(value.lower())
        if canonical is None:
            return None
        value = canonical
    elif rule_type == "CELLULAR-RADIO":
        canonical = CELLULAR_RADIO_CANONICAL.get(value.lower())
        if canonical is None:
            return None
        value = canonical
    elif rule_type == "CELLULAR-CARRIER":
        if not value.isdigit():
            return None
    elif rule_type == "SUBNET":
        validated = _validate_subnet_expr(value)
        if validated is None:
            return None
        value = validated
    elif rule_type in (
        "USER-AGENT",
        "URL-REGEX",
        "PROCESS-NAME",
        "DEVICE-NAME",
        "SCRIPT",
        "RULE-SET",
        "DOMAIN-SET",
    ):
        value = unquoted_value.strip()
        if not value:
            return None

    flags, kv_options = _parse_options(rule_type, extra_fields)
    return SurgeRule(
        rule_type=rule_type, value=value, flags=flags, kv_options=kv_options
    )


def _parse_clash_payload_item(raw_line: str) -> SurgeRule | None:
    """Parse a comma-less Clash YAML `payload:` entry (behavior: domain or ipcidr)."""
    line = preprocess_line(raw_line)
    if not line or "," in line or any(ch.isspace() for ch in line):
        return None

    if line.startswith("+."):
        suffix = normalize_domain(line[2:], is_suffix=True)
        return SurgeRule("DOMAIN-SUFFIX", suffix) if suffix else None
    if line.startswith("."):
        suffix = normalize_domain(line[1:], is_suffix=True)
        return SurgeRule("DOMAIN-SUFFIX", suffix) if suffix else None

    if "/" in line:
        try:
            net4 = ipaddress.IPv4Network(line, strict=False)
            return SurgeRule("IP-CIDR", str(net4))
        except ValueError:
            try:
                net6 = ipaddress.IPv6Network(line, strict=False)
                return SurgeRule("IP-CIDR6", str(net6))
            except ValueError:
                return None

    domain = normalize_domain(line, is_suffix=False)
    if domain and "." in domain:
        return SurgeRule("DOMAIN", domain)
    return None


def parse_domain_list_lines(lines: Iterable[str]) -> tuple[list[str], list[str]]:
    """Parse Surge DOMAIN-SET, plain domain lists, and Clash domain YAML into (domains, suffixes).

    Supports:
    - Plain Surge DOMAIN-SET (`.example.com` -> suffix, `api.example.com` -> exact domain)
    - Clash `behavior: domain` YAML (`payload:`, `- '+.example.com'`, `- '.example.com'`, `- 'api.example.com'`)
    - UTF-8 BOM, inline comments (`#`, `;`, `//`), and Unicode IDN -> Punycode normalization
    """
    domains: list[str] = []
    suffixes: list[str] = []
    for raw in lines:
        line = raw.lstrip("\ufeff").replace("\r", "").strip()
        if not line or line.startswith(("#", ";", "//", "[")):
            continue
        if line.lower() == "payload:":
            continue
        if len(line) >= 2 and line[0] == "-" and line[1] in (" ", "\t"):
            line = line[1:].strip()
            if not line:
                continue
        line = DOMAIN_LIST_COMMENT_RE.sub("", line).strip()
        if not line:
            continue
        unwrapped, did_unwrap = _strip_outer_quotes(line)
        if did_unwrap:
            line = DOMAIN_LIST_COMMENT_RE.sub("", unwrapped.strip()).strip()
        if not line:
            continue

        if line.startswith("+."):
            suffix = normalize_domain(line[2:], is_suffix=True)
            if suffix:
                suffixes.append(suffix)
        elif line.startswith("."):
            suffix = normalize_domain(line[1:], is_suffix=True)
            if suffix:
                suffixes.append(suffix)
        else:
            domain = normalize_domain(line, is_suffix=False)
            if domain:
                domains.append(domain)
    return domains, suffixes


def extract_from_lines(
    lines: Iterable[str],
) -> tuple[list[str], list[str], list[SurgeRule]]:
    """Parse rule lines (Surge, Quantumult X, Clash classical/domain/ipcidr YAML).

    Returns (domains, suffixes, all_parsed_rules).
    """
    domains: list[str] = []
    suffixes: list[str] = []
    rules: list[SurgeRule] = []
    in_yaml_payload = False

    for raw in lines:
        stripped = raw.lstrip("\ufeff").replace("\r", "").strip()
        if stripped.lower() == "payload:":
            in_yaml_payload = True
            continue

        rule = parse_rule(raw)
        if rule is None and in_yaml_payload:
            rule = _parse_clash_payload_item(raw)
        if rule is None:
            continue

        rules.append(rule)
        if rule.rule_type == "DOMAIN":
            domains.append(rule.value)
        elif rule.rule_type == "DOMAIN-SUFFIX":
            suffixes.append(rule.value)
    return domains, suffixes, rules


def is_domain_excluded(
    domain: str,
    excluded_domains: set[str],
    excluded_suffixes: set[str],
) -> bool:
    """Return True if domain matches an exact excluded domain or any excluded suffix."""
    if not excluded_domains and not excluded_suffixes:
        return False
    d = domain.lstrip(".").lower()
    if d in excluded_domains:
        return True
    suffix = d
    while True:
        if suffix in excluded_suffixes:
            return True
        dot = suffix.find(".")
        if dot == -1:
            return False
        suffix = suffix[dot + 1 :]


def filter_excluded_domains(
    domains: Iterable[str],
    suffixes: Iterable[str],
    excluded_domains: set[str],
    excluded_suffixes: set[str],
) -> tuple[list[str], list[str]]:
    """Filter out domains and suffixes covered by excluded_domains / excluded_suffixes."""
    if not excluded_domains and not excluded_suffixes:
        return list(domains), list(suffixes)
    kept_domains = [
        d for d in domains if not is_domain_excluded(d, excluded_domains, excluded_suffixes)
    ]
    kept_suffixes = [
        s for s in suffixes if not is_domain_excluded(s, excluded_domains, excluded_suffixes)
    ]
    return kept_domains, kept_suffixes


def _has_covering_suffix(
    domain: str, suffix_set: set[str], include_self: bool
) -> bool:
    candidate = domain
    if not include_self:
        dot = candidate.find(".")
        if dot == -1:
            return False
        candidate = candidate[dot + 1 :]
    while True:
        if candidate in suffix_set:
            return True
        dot = candidate.find(".")
        if dot == -1:
            return False
        candidate = candidate[dot + 1 :]


def dedupe_domains(
    domains: Iterable[str],
    suffixes: Iterable[str],
    *,
    allowed_cctlds: Iterable[str] = (),
) -> tuple[list[str], list[str]]:
    """Normalize, guard against bare ccTLDs, deduplicate, and remove subsumed subdomains."""
    allowed_set = _normalize_allowed_cctlds(allowed_cctlds)
    suffix_set: set[str] = set()
    for s in suffixes:
        clean = normalize_domain(s, is_suffix=True)
        if clean and not is_disallowed_short_tld(clean, allowed_set):
            suffix_set.add(clean)

    minimal_suffixes: set[str] = {
        s
        for s in suffix_set
        if not _has_covering_suffix(s, suffix_set, include_self=False)
    }
    minimal_domains: set[str] = set()
    for d in domains:
        clean = normalize_domain(d, is_suffix=False)
        if not clean or is_disallowed_short_tld(clean, allowed_set):
            continue
        if not _has_covering_suffix(clean, minimal_suffixes, include_self=True):
            minimal_domains.add(clean)
    return sorted(minimal_domains), sorted(minimal_suffixes)


def _dedupe_domain_rules(
    rules: Iterable[SurgeRule],
    *,
    allowed_cctlds: frozenset[str] = frozenset(),
) -> list[SurgeRule]:
    plain_domains: list[str] = []
    plain_suffixes: list[str] = []
    result: list[SurgeRule] = []
    for rule in rules:
        if rule.rule_type == "DOMAIN" and not rule.flags and not rule.kv_options:
            plain_domains.append(rule.value)
        elif (
            rule.rule_type == "DOMAIN-SUFFIX"
            and not rule.flags
            and not rule.kv_options
        ):
            plain_suffixes.append(rule.value)
        else:
            result.append(rule)
    minimal_domains, minimal_suffixes = dedupe_domains(
        plain_domains, plain_suffixes, allowed_cctlds=allowed_cctlds
    )
    for d in minimal_domains:
        result.append(SurgeRule("DOMAIN", d))
    for s in minimal_suffixes:
        result.append(SurgeRule("DOMAIN-SUFFIX", s))
    return result


def _collapse_ip_rules(rules: Iterable[SurgeRule]) -> list[SurgeRule]:
    ipv4_nets: list[ipaddress.IPv4Network] = []
    ipv6_nets: list[ipaddress.IPv6Network] = []
    result: list[SurgeRule] = []
    for rule in rules:
        if rule.rule_type == "IP-CIDR" and not rule.flags and not rule.kv_options:
            ipv4_nets.append(ipaddress.IPv4Network(rule.value, strict=False))
        elif rule.rule_type == "IP-CIDR6" and not rule.flags and not rule.kv_options:
            ipv6_nets.append(ipaddress.IPv6Network(rule.value, strict=False))
        else:
            result.append(rule)
    for net in ipaddress.collapse_addresses(ipv4_nets):
        result.append(SurgeRule("IP-CIDR", str(net)))
    for net6 in ipaddress.collapse_addresses(ipv6_nets):
        result.append(SurgeRule("IP-CIDR6", str(net6)))
    return result


def _sort_key(rule: SurgeRule) -> tuple[int, int, int, int, str]:
    rank = RULE_TYPE_RANK[rule.rule_type]
    if rule.rule_type in ("IP-CIDR", "IP-CIDR6"):
        net = ipaddress.ip_network(rule.value, strict=False)
        return (rank, 0, int(net.network_address), net.prefixlen, "")
    if rule.rule_type == "IP-ASN":
        if rule.value == "UNKNOWN":
            return (rank, 1, 0, 0, rule.value)
        return (rank, 0, int(rule.value), 0, "")
    return (rank, 0, 0, 0, rule.value)


def build_ruleset(
    *,
    domains: Iterable[str] = (),
    suffixes: Iterable[str] = (),
    rules: Iterable[SurgeRule] = (),
    excluded_domains: set[str] | None = None,
    excluded_suffixes: set[str] | None = None,
    excluded_types: Iterable[str] = DEFAULT_EXCLUDED_RULE_TYPES,
    allowed_cctlds: Iterable[str] = (),
) -> list[SurgeRule]:
    """Merge, filter, deduplicate, collapse CIDRs, and sort Surge rules in memory."""
    excl_domains = excluded_domains or set()
    excl_suffixes = excluded_suffixes or set()
    allowed_cctld_set = _normalize_allowed_cctlds(allowed_cctlds)
    excl_types: set[str] = set()
    for raw_type in excluded_types:
        t = raw_type.strip().upper()
        t = RULE_TYPE_ALIASES.get(t, t)
        if t:
            excl_types.add(t)

    registry: dict[tuple[str, str], SurgeRule] = {}

    def add_rule(rule: SurgeRule) -> None:
        if rule.rule_type in excl_types:
            return
        if rule.rule_type in ("DOMAIN", "DOMAIN-SUFFIX"):
            if is_disallowed_short_tld(rule.value, allowed_cctld_set):
                return
            if is_domain_excluded(rule.value, excl_domains, excl_suffixes):
                return
        key = rule.key()
        if key in registry:
            registry[key].merge_options_from(rule)
        else:
            registry[key] = rule.clone()

    for d in domains:
        clean = normalize_domain(d, is_suffix=False)
        if clean:
            add_rule(SurgeRule("DOMAIN", clean))
    for s in suffixes:
        clean = normalize_domain(s, is_suffix=True)
        if clean:
            add_rule(SurgeRule("DOMAIN-SUFFIX", clean))
    for rule in rules:
        add_rule(rule)

    deduped = _collapse_ip_rules(
        _dedupe_domain_rules(registry.values(), allowed_cctlds=allowed_cctld_set)
    )
    return sorted(deduped, key=_sort_key)
