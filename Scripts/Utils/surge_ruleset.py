#!/usr/bin/env python3
"""Parser and builder for Surge RULE-SET files supporting all Surge rule types.

Reference: https://manual.nssurge.com/rules/overview.html
"""

from __future__ import annotations

import argparse
import ipaddress
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

# Canonical output order: non-DNS rules first, then IP rules, then composite rules.
RULE_TYPE_ORDER: Tuple[str, ...] = (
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

RULE_TYPE_RANK: Dict[str, int] = {
    rule_type: idx for idx, rule_type in enumerate(RULE_TYPE_ORDER)
}

VALID_RULESET_TYPES: Set[str] = set(RULE_TYPE_ORDER)

# Cross-client aliases (Quantumult X / Clash / Shadowrocket -> Surge)
RULE_TYPE_ALIASES: Dict[str, str] = {
    "HOST": "DOMAIN",
    "HOST-SUFFIX": "DOMAIN-SUFFIX",
    "HOST-KEYWORD": "DOMAIN-KEYWORD",
    "HOST-WILDCARD": "DOMAIN-WILDCARD",
    "IP6-CIDR": "IP-CIDR6",
    "DST-PORT": "DEST-PORT",
    "SRC-IP-CIDR": "SRC-IP",
}

# Allowed per-line flags inside a Surge RULE-SET.
# Note: no-resolve and extended-matching are intentionally stripped so users control them
# on the RULE-SET line itself; pre-matching and dns-failed are top-level only.
ALLOWED_FLAGS: Dict[str, Set[str]] = {
    "PROCESS-NAME": {"include-children"},
    "SCRIPT": {"requires-resolve"},
}

FLAG_ORDER: Tuple[str, ...] = (
    "include-children",
    "requires-resolve",
)

ALLOWED_KV_OPTIONS: Dict[str, Set[str]] = {
    "RULE-SET": {"update-interval"},
    "DOMAIN-SET": {"update-interval"},
}

PROTOCOL_CANONICAL: Dict[str, str] = {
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

HOSTNAME_TYPE_CANONICAL: Dict[str, str] = {
    "ipv4": "IPv4",
    "ipv6": "IPv6",
    "domain": "DOMAIN",
    "simple": "SIMPLE",
}

CELLULAR_RADIO_CANONICAL: Dict[str, str] = {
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

SUBNET_TYPE_VALUES: Set[str] = {"WIFI", "WIRED", "CELLULAR"}

PORT_SINGLE_RE = re.compile(r"^(\d+)$")
PORT_RANGE_RE = re.compile(r"^(\d+)-(\d+)$")
PORT_CMP_RE = re.compile(r"^(>=|<=|>|<)(\d+)$")
GEOIP_RE = re.compile(r"^[A-Z]{2}$")
IP_ASN_RE = re.compile(r"^(?:AS)?(\d+)$")
MAC_RE = re.compile(r"^([0-9A-Fa-f]{2})([:\-])([0-9A-Fa-f]{2}\2){4}[0-9A-Fa-f]{2}$")
INT_RE = re.compile(r"^-?\d+$")

MAX_LOGICAL_DEPTH = 10


@dataclass
class SurgeRule:
    rule_type: str
    value: str
    flags: Set[str] = field(default_factory=set)
    kv_options: Dict[str, str] = field(default_factory=dict)

    def key(self) -> Tuple[str, str]:
        return (self.rule_type, self.value)

    def merge_options_from(self, other: "SurgeRule") -> None:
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


def _strip_outer_quotes(text: str) -> Tuple[str, bool]:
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
            # Quote closed before the end of the string.
            return text, False
        i += 1
    inner = text[1:-1]
    if quote == '"':
        inner = inner.replace('\\"', '"')
    return inner, True


def _strip_inline_comment(line: str) -> str:
    """Strip Surge inline comments (#, ;, //) outside quotes and parentheses."""
    quote: Optional[str] = None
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


def preprocess_line(raw_line: str) -> Optional[str]:
    """Clean raw input line from Surge, Clash (plain/YAML), or Quantumult X lists."""
    line = raw_line.replace("\r", "").strip()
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


def split_top_level_commas(text: str, track_braces: bool = False) -> List[str]:
    """Split text by commas outside quotes, parentheses, and optionally curly braces."""
    fields: List[str] = []
    buf: List[str] = []
    quote: Optional[str] = None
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


def _validate_port_expr(val: str) -> Optional[str]:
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


def _validate_subnet_expr(val: str) -> Optional[str]:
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


def _parse_logical_rule(rule_type: str, raw_value: str, depth: int) -> Optional[SurgeRule]:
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

    parsed_subs: List[SurgeRule] = []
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
) -> Tuple[Set[str], Dict[str, str]]:
    allowed_flags = ALLOWED_FLAGS.get(rule_type, set())
    allowed_kv = ALLOWED_KV_OPTIONS.get(rule_type, set())
    flags: Set[str] = set()
    kv_options: Dict[str, str] = {}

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


def parse_rule(raw_line: str, depth: int = 0) -> Optional[SurgeRule]:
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
        value = re.sub(r"[ \t]*#.*$", "", value).strip().rstrip(".").lower()
        if not value or any(ch.isspace() for ch in value) or "," in value:
            return None
    elif rule_type == "DOMAIN-SUFFIX":
        value = re.sub(r"[ \t]*#.*$", "", value).strip().lstrip(".").rstrip(".").lower()
        if not value or any(ch.isspace() for ch in value) or "," in value:
            return None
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
        # Preserve original case and inner spaces.
        value = unquoted_value.strip()
        if not value:
            return None

    flags, kv_options = _parse_options(rule_type, extra_fields)
    return SurgeRule(
        rule_type=rule_type, value=value, flags=flags, kv_options=kv_options
    )


def _sort_key(rule: SurgeRule) -> Tuple:
    rank = RULE_TYPE_RANK[rule.rule_type]
    if rule.rule_type in ("IP-CIDR", "IP-CIDR6"):
        net = ipaddress.ip_network(rule.value, strict=False)
        return (rank, 0, int(net.network_address), net.prefixlen, "")
    if rule.rule_type == "IP-ASN":
        if rule.value == "UNKNOWN":
            return (rank, 1, 0, 0, rule.value)
        return (rank, 0, int(rule.value), 0, "")
    return (rank, 0, 0, 0, rule.value)


def _load_exclusions(path: Optional[Path]) -> Tuple[Set[str], Set[str]]:
    excluded_domains: Set[str] = set()
    excluded_suffixes: Set[str] = set()
    if path is None or not path.exists():
        return excluded_domains, excluded_suffixes

    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        if "\t" in line:
            _, domain = line.split("\t", 1)
        else:
            domain = line
        domain = domain.strip().lower()
        if not domain:
            continue
        if domain.startswith("."):
            excluded_suffixes.add(domain[1:])
        else:
            excluded_domains.add(domain)
    return excluded_domains, excluded_suffixes


def _is_domain_excluded(
    domain: str, excluded_domains: Set[str], excluded_suffixes: Set[str]
) -> bool:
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


def cmd_extract(args: argparse.Namespace) -> None:
    src = Path(args.input)
    if not src.exists():
        return

    domain_lines: List[str] = []
    rule_lines: List[str] = []

    for raw in src.read_text(encoding="utf-8", errors="replace").splitlines():
        rule = parse_rule(raw)
        if rule is None:
            continue
        if args.domains_out:
            if rule.rule_type == "DOMAIN":
                domain_lines.append(f"1\t{rule.value}\n")
            elif rule.rule_type == "DOMAIN-SUFFIX":
                domain_lines.append(f"2\t.{rule.value}\n")
        if args.rules_out:
            rule_lines.append(rule.format() + "\n")

    if args.domains_out and domain_lines:
        with open(args.domains_out, "a", encoding="utf-8") as f:
            f.writelines(domain_lines)
    if args.rules_out and rule_lines:
        with open(args.rules_out, "a", encoding="utf-8") as f:
            f.writelines(rule_lines)


def _has_covering_suffix(
    domain: str, suffix_set: Set[str], include_self: bool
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


def _dedupe_domains(
    domains: Iterable[str], suffixes: Iterable[str]
) -> Tuple[List[str], List[str]]:
    suffix_set: Set[str] = {
        s.strip().lstrip(".").rstrip(".").lower()
        for s in suffixes
        if s.strip().lstrip(".").rstrip(".")
    }
    minimal_suffixes: Set[str] = {
        s
        for s in suffix_set
        if not _has_covering_suffix(s, suffix_set, include_self=False)
    }
    minimal_domains: Set[str] = set()
    for d in domains:
        clean = d.strip().rstrip(".").lower()
        if not clean:
            continue
        if not _has_covering_suffix(clean, minimal_suffixes, include_self=True):
            minimal_domains.add(clean)
    return sorted(minimal_domains), sorted(minimal_suffixes)


def _dedupe_domain_rules(rules: Iterable[SurgeRule]) -> List[SurgeRule]:
    plain_domains: List[str] = []
    plain_suffixes: List[str] = []
    result: List[SurgeRule] = []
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
    minimal_domains, minimal_suffixes = _dedupe_domains(plain_domains, plain_suffixes)
    for d in minimal_domains:
        result.append(SurgeRule("DOMAIN", d))
    for s in minimal_suffixes:
        result.append(SurgeRule("DOMAIN-SUFFIX", s))
    return result


def _collapse_ip_rules(rules: Iterable[SurgeRule]) -> List[SurgeRule]:
    ipv4_nets: List[ipaddress.IPv4Network] = []
    ipv6_nets: List[ipaddress.IPv6Network] = []
    result: List[SurgeRule] = []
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


def cmd_dedupe_domains(args: argparse.Namespace) -> None:
    src = Path(args.input)
    domains: List[str] = []
    suffixes: List[str] = []
    if src.exists():
        for raw in src.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.replace("\r", "").strip()
            if not line:
                continue
            if "\t" in line:
                _, entry = line.split("\t", 1)
                entry = entry.strip()
            else:
                entry = line
            if not entry or entry.startswith(("#", ";", "//")):
                continue
            if entry.startswith("."):
                suffixes.append(entry[1:])
            else:
                domains.append(entry)

    minimal_domains, minimal_suffixes = _dedupe_domains(domains, suffixes)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        for d in minimal_domains:
            f.write(f"{d}\n")
        for s in minimal_suffixes:
            f.write(f".{s}\n")


def cmd_build(args: argparse.Namespace) -> None:
    excluded_domains, excluded_suffixes = _load_exclusions(
        Path(args.excluded_domains) if args.excluded_domains else None
    )
    excluded_types: Set[str] = set()
    for raw_type in args.exclude_type or ():
        t = raw_type.strip().upper()
        t = RULE_TYPE_ALIASES.get(t, t)
        if t:
            excluded_types.add(t)

    registry: Dict[Tuple[str, str], SurgeRule] = {}

    def add_rule(rule: SurgeRule) -> None:
        if rule.rule_type in excluded_types:
            return
        if rule.rule_type in ("DOMAIN", "DOMAIN-SUFFIX") and _is_domain_excluded(
            rule.value, excluded_domains, excluded_suffixes
        ):
            return
        key = rule.key()
        if key in registry:
            registry[key].merge_options_from(rule)
        else:
            registry[key] = rule

    if args.domain_list:
        dl_path = Path(args.domain_list)
        if dl_path.exists():
            for raw in dl_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw.replace("\r", "").strip()
                if not line or line.startswith(("#", ";", "//")):
                    continue
                if line.startswith("."):
                    domain = line[1:].strip().rstrip(".").lower()
                    if domain:
                        add_rule(SurgeRule("DOMAIN-SUFFIX", domain))
                else:
                    domain = line.rstrip(".").lower()
                    if domain:
                        add_rule(SurgeRule("DOMAIN", domain))

    if args.rules:
        rules_path = Path(args.rules)
        if rules_path.exists():
            for raw in rules_path.read_text(encoding="utf-8", errors="replace").splitlines():
                rule = parse_rule(raw)
                if rule is not None:
                    add_rule(rule)

    deduped = _collapse_ip_rules(_dedupe_domain_rules(registry.values()))
    sorted_rules = sorted(deduped, key=_sort_key)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        for rule in sorted_rules:
            f.write(rule.format() + "\n")


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Surge RULE-SET parser and builder")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_extract = subparsers.add_parser(
        "extract", help="Extract domain entries and/or all Surge rules from a file"
    )
    p_extract.add_argument("input", help="Input rule file path")
    p_extract.add_argument("--domains-out", help="Append domain entries to this file")
    p_extract.add_argument("--rules-out", help="Append Surge ruleset lines to this file")
    p_extract.set_defaults(func=cmd_extract)

    p_dedupe = subparsers.add_parser(
        "dedupe-domains",
        help="Sort and deduplicate domain entries, removing subdomains covered by parent suffixes",
    )
    p_dedupe.add_argument("input", help="Input raw domain list path")
    p_dedupe.add_argument("--output", required=True, help="Output Surge DOMAIN-SET path")
    p_dedupe.set_defaults(func=cmd_dedupe_domains)

    p_build = subparsers.add_parser(
        "build", help="Merge, deduplicate, sort, and write a Surge RULE-SET file"
    )
    p_build.add_argument("--domain-list", help="Surge DOMAIN-SET file path")
    p_build.add_argument("--rules", help="Raw Surge rules file path")
    p_build.add_argument("--excluded-domains", help="Excluded domains file path")
    p_build.add_argument(
        "--exclude-type",
        action="append",
        default=[],
        help="Rule type to exclude from output (repeatable)",
    )
    p_build.add_argument("--output", required=True, help="Output Surge RULE-SET path")
    p_build.set_defaults(func=cmd_build)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
