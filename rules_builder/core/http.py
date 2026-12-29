"""Thread-safe HTTP client with retry/backoff, in-memory URL caching, and DoH resolution."""

from __future__ import annotations

import http.client
import ipaddress
import json
import os
import random
import threading
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from time import sleep
from typing import Any, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlencode, urlparse
from urllib.request import Request, urlopen

DEFAULT_USER_AGENT = "Mozilla/5.0"
DEFAULT_TIMEOUT = 30
DEFAULT_RETRIES = 5
DEFAULT_MAX_RETRY_DELAY = 30.0
DEFAULT_MAX_PER_HOST = 4
# RIPEstat 官方限制单 IP 最多 8 并发；CI runner 可能共享出口 NAT，保守限制单主机并发为 2。
DEFAULT_HOST_MAX_CONCURRENCY: dict[str, int] = {
    "stat.ripe.net": 2,
}
RETRYABLE_HTTP_CODES = frozenset({429, 500, 502, 503, 504})
GITHUB_API_VERSION = "2022-11-28"
GITHUB_RAW_FALLBACK_RETRIES = 3
DOH_ENDPOINT = "https://dns.google/resolve"

_TRANSIENT_NETWORK_ERRORS = (
    URLError,
    TimeoutError,
    http.client.HTTPException,
    ConnectionError,
)


def github_raw_to_api_url(url: str) -> str | None:
    """Convert a GitHub raw file URL to the official GitHub Contents API URL.

    Supports both ``raw.githubusercontent.com`` and ``github.com/<o>/<r>/raw/...``
    URLs (including ``refs/heads/<branch>`` and ``refs/tags/<tag>`` forms).
    Returns ``None`` for non-GitHub URLs or URLs with query strings/fragments.
    """
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.query or parsed.fragment:
        return None

    host = parsed.netloc.lower()
    segments = [seg for seg in parsed.path.split("/") if seg]

    if host == "raw.githubusercontent.com":
        if len(segments) < 4:
            return None
        owner, repo = segments[0], segments[1]
        rest = segments[2:]
    elif host == "github.com":
        if len(segments) < 5 or segments[2] != "raw":
            return None
        owner, repo = segments[0], segments[1]
        rest = segments[3:]
    else:
        return None

    if len(rest) >= 2 and rest[0] == "refs" and rest[1] in ("heads", "tags"):
        if len(rest) < 4:
            return None
        ref = "/".join(rest[:3])
        file_path = "/".join(rest[3:])
    elif len(rest) >= 2:
        ref = rest[0]
        file_path = "/".join(rest[1:])
    else:
        return None

    if not file_path:
        return None

    query = urlencode({"ref": unquote(ref)})
    return f"https://api.github.com/repos/{owner}/{repo}/contents/{file_path}?{query}"


class HttpClient:
    """Thread-safe HTTP and DoH fetcher with per-URL cache and per-host throttling."""

    def __init__(
        self,
        *,
        timeout: int = DEFAULT_TIMEOUT,
        retries: int = DEFAULT_RETRIES,
        max_per_host: int = DEFAULT_MAX_PER_HOST,
        host_max_concurrency: Mapping[str, int] | None = None,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self.timeout = timeout
        self.retries = max(1, retries)
        self.max_per_host = max(1, max_per_host)
        raw_host_caps = (
            DEFAULT_HOST_MAX_CONCURRENCY
            if host_max_concurrency is None
            else host_max_concurrency
        )
        self._host_max_concurrency = {
            host.lower(): max(1, cap) for host, cap in raw_host_caps.items()
        }
        self.user_agent = user_agent
        self._cache: dict[str, str] = {}
        self._guard = threading.Lock()
        self._url_locks: dict[str, threading.Lock] = {}
        self._host_semaphores: dict[str, threading.BoundedSemaphore] = {}

    def _get_url_lock(self, key: str) -> threading.Lock:
        with self._guard:
            lock = self._url_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._url_locks[key] = lock
            return lock

    def _get_host_semaphore(self, url: str) -> threading.BoundedSemaphore:
        host = urlparse(url).netloc.lower()
        if host == "github.com" and github_raw_to_api_url(url) is not None:
            host = "raw.githubusercontent.com"
        with self._guard:
            sem = self._host_semaphores.get(host)
            if sem is None:
                host_cap = self._host_max_concurrency.get(host, self.max_per_host)
                sem = threading.BoundedSemaphore(max(1, min(self.max_per_host, host_cap)))
                self._host_semaphores[host] = sem
            return sem

    def _parse_retry_after(self, value: str) -> float | None:
        stripped = value.strip()
        if not stripped:
            return None
        if stripped.isdigit():
            return float(stripped)
        try:
            retry_dt = parsedate_to_datetime(stripped)
        except (TypeError, ValueError):
            return None
        if retry_dt.tzinfo is None:
            retry_dt = retry_dt.replace(tzinfo=timezone.utc)
        return max(0.0, (retry_dt - datetime.now(timezone.utc)).total_seconds())

    def _retry_delay(self, attempt: int, error: HTTPError | None = None) -> float:
        base_delay = min(DEFAULT_MAX_RETRY_DELAY, float(2 ** (attempt + 1)))
        delay = base_delay
        if error is not None and error.headers:
            retry_after = error.headers.get("Retry-After")
            if retry_after:
                parsed_delay = self._parse_retry_after(retry_after)
                if parsed_delay is not None:
                    delay = max(delay, parsed_delay)
        jitter = random.uniform(0.0, min(2.0, base_delay * 0.25))
        return min(60.0, delay + jitter)

    def _fetch_once_with_retry(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        retry_http_codes: frozenset[int] = RETRYABLE_HTTP_CODES,
        max_retries: int | None = None,
        timeout: int | None = None,
        allow_github_api_fallback: bool = True,
    ) -> str:
        req_headers = {"User-Agent": self.user_agent}
        if headers:
            req_headers.update(headers)
        request = Request(url, headers=req_headers)
        host_sem = self._get_host_semaphore(url)
        attempts = max(1, self.retries if max_retries is None else max_retries)
        request_timeout = self.timeout if timeout is None else max(1, timeout)
        last_retryable_error: BaseException | None = None

        for attempt in range(attempts):
            try:
                with host_sem:
                    with urlopen(request, timeout=request_timeout) as response:
                        return response.read().decode("utf-8", errors="replace")
            except HTTPError as error:
                if error.code not in retry_http_codes:
                    raise
                last_retryable_error = error
                if attempt == attempts - 1:
                    break
                delay = self._retry_delay(attempt, error)
                print(
                    f"请求失败：{url}，HTTP {error.code}，{delay:.1f} 秒后重试"
                    f"（{attempt + 2}/{attempts}）",
                    flush=True,
                )
                sleep(delay)
            except _TRANSIENT_NETWORK_ERRORS as error:
                last_retryable_error = error
                if attempt == attempts - 1:
                    break
                delay = self._retry_delay(attempt)
                print(
                    f"请求失败：{url}，{error}，{delay:.1f} 秒后重试"
                    f"（{attempt + 2}/{attempts}）",
                    flush=True,
                )
                sleep(delay)

        if (
            allow_github_api_fallback
            and not headers
            and last_retryable_error is not None
        ):
            api_url = github_raw_to_api_url(url)
            if api_url is not None:
                print(
                    f"GitHub Raw 多次请求失败，回退至 GitHub Contents API：{url}",
                    flush=True,
                )
                fallback_headers = {
                    "Accept": "application/vnd.github.raw+json",
                    "X-GitHub-Api-Version": GITHUB_API_VERSION,
                }
                github_token = (os.environ.get("GITHUB_TOKEN") or "").strip()
                if github_token:
                    fallback_headers["Authorization"] = f"Bearer {github_token}"
                try:
                    return self._fetch_once_with_retry(
                        api_url,
                        headers=fallback_headers,
                        retry_http_codes=retry_http_codes,
                        max_retries=min(GITHUB_RAW_FALLBACK_RETRIES, self.retries),
                        timeout=timeout,
                        allow_github_api_fallback=False,
                    )
                except Exception as fallback_error:
                    print(
                        f"GitHub Contents API 回退失败：{api_url}，{fallback_error}",
                        flush=True,
                    )

        if last_retryable_error is not None:
            raise last_retryable_error

        raise RuntimeError(f"无法获取数据：{url}")

    def fetch_text(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        use_cache: bool = True,
        retry_http_codes: frozenset[int] = RETRYABLE_HTTP_CODES,
        max_retries: int | None = None,
        timeout: int | None = None,
    ) -> str:
        """Fetch UTF-8 text from a URL, deduplicating concurrent requests when cached."""
        if not use_cache or headers:
            return self._fetch_once_with_retry(
                url,
                headers=headers,
                retry_http_codes=retry_http_codes,
                max_retries=max_retries,
                timeout=timeout,
            )

        with self._guard:
            cached = self._cache.get(url)
            if cached is not None:
                return cached

        lock = self._get_url_lock(url)
        with lock:
            with self._guard:
                cached = self._cache.get(url)
                if cached is not None:
                    return cached

            text = self._fetch_once_with_retry(
                url,
                retry_http_codes=retry_http_codes,
                max_retries=max_retries,
                timeout=timeout,
            )
            with self._guard:
                self._cache[url] = text
            return text

    def fetch_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        use_cache: bool = True,
        retry_http_codes: frozenset[int] = RETRYABLE_HTTP_CODES,
        max_retries: int | None = None,
        timeout: int | None = None,
    ) -> Any:
        """Fetch and parse JSON from a URL."""
        return json.loads(
            self.fetch_text(
                url,
                headers=headers,
                use_cache=use_cache,
                retry_http_codes=retry_http_codes,
                max_retries=max_retries,
                timeout=timeout,
            )
        )

    def resolve_doh(
        self,
        hostname: str,
        *,
        strict_global: bool = True,
    ) -> tuple[set[ipaddress.IPv4Address], set[ipaddress.IPv6Address]]:
        """Resolve A and AAAA records via Google DoH to avoid fake-ip / host DNS bias.

        When strict_global is True, non-global addresses raise ValueError; otherwise
        non-global addresses are silently skipped.
        """
        v4_addrs: set[ipaddress.IPv4Address] = set()
        v6_addrs: set[ipaddress.IPv6Address] = set()

        for record_type, version in ((1, 4), (28, 6)):
            query = urlencode({"name": hostname, "type": record_type})
            url = f"{DOH_ENDPOINT}?{query}"
            data: Any = None

            for attempt in range(self.retries):
                try:
                    data = self.fetch_json(url, use_cache=False)
                except (URLError, TimeoutError) as error:
                    if isinstance(error, HTTPError) or attempt == self.retries - 1:
                        raise
                    failure = str(error)
                else:
                    if not isinstance(data, dict) or data.get("Status") != 2 or attempt == self.retries - 1:
                        break
                    failure = "SERVFAIL"

                delay = 2 ** (attempt + 1)
                print(
                    f"DNS 查询失败：{hostname}，类型 {record_type}，{failure}，"
                    f"{delay} 秒后重试（{attempt + 2}/{self.retries}）",
                    flush=True,
                )
                sleep(delay)

            if not isinstance(data, dict) or data.get("Status") == 3:
                # NXDOMAIN: endpoint not publicly published in this region.
                continue
            if data.get("Status") != 0 or data.get("TC", False):
                raise ValueError(
                    f"DNS 查询失败：{hostname}，类型 {record_type}，响应 {data}"
                )

            for answer in data.get("Answer", []):
                if answer.get("type") != record_type:
                    continue
                addr = ipaddress.ip_address(answer["data"])
                if addr.version != version or not addr.is_global:
                    if strict_global:
                        raise ValueError(
                            f"DNS 返回了无效的公网地址：{hostname}，{addr}"
                        )
                    continue
                if isinstance(addr, ipaddress.IPv4Address):
                    v4_addrs.add(addr)
                else:
                    v6_addrs.add(addr)

        return v4_addrs, v6_addrs
