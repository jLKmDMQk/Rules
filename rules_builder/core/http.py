"""Thread-safe HTTP client with retry/backoff, in-memory URL caching, and DoH resolution."""

from __future__ import annotations

import ipaddress
import json
import threading
from time import sleep
from typing import Any, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

DEFAULT_USER_AGENT = "Mozilla/5.0"
DEFAULT_TIMEOUT = 30
DEFAULT_RETRIES = 4
DEFAULT_MAX_PER_HOST = 4
RETRYABLE_HTTP_CODES = frozenset({429, 500, 502, 503, 504})
DOH_ENDPOINT = "https://dns.google/resolve"


class HttpClient:
    """Thread-safe HTTP and DoH fetcher with per-URL cache and per-host throttling."""

    def __init__(
        self,
        *,
        timeout: int = DEFAULT_TIMEOUT,
        retries: int = DEFAULT_RETRIES,
        max_per_host: int = DEFAULT_MAX_PER_HOST,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self.timeout = timeout
        self.retries = retries
        self.max_per_host = max(1, max_per_host)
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
        with self._guard:
            sem = self._host_semaphores.get(host)
            if sem is None:
                sem = threading.BoundedSemaphore(self.max_per_host)
                self._host_semaphores[host] = sem
            return sem

    def _retry_delay(self, attempt: int, error: HTTPError | None = None) -> float:
        default_delay = float(2 ** (attempt + 1))
        if error is not None and error.headers:
            retry_after = error.headers.get("Retry-After")
            if retry_after and retry_after.strip().isdigit():
                return min(60.0, max(default_delay, float(retry_after.strip())))
        return default_delay

    def _fetch_once_with_retry(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        retry_http_codes: frozenset[int] = RETRYABLE_HTTP_CODES,
    ) -> str:
        req_headers = {"User-Agent": self.user_agent}
        if headers:
            req_headers.update(headers)
        request = Request(url, headers=req_headers)
        host_sem = self._get_host_semaphore(url)

        for attempt in range(self.retries):
            try:
                with host_sem:
                    with urlopen(request, timeout=self.timeout) as response:
                        return response.read().decode("utf-8", errors="replace")
            except HTTPError as error:
                if error.code not in retry_http_codes or attempt == self.retries - 1:
                    raise
                delay = self._retry_delay(attempt, error)
                print(
                    f"请求失败：{url}，HTTP {error.code}，{delay:g} 秒后重试"
                    f"（{attempt + 2}/{self.retries}）",
                    flush=True,
                )
                sleep(delay)
            except (URLError, TimeoutError) as error:
                if attempt == self.retries - 1:
                    raise
                delay = self._retry_delay(attempt)
                print(
                    f"请求失败：{url}，{error}，{delay:g} 秒后重试"
                    f"（{attempt + 2}/{self.retries}）",
                    flush=True,
                )
                sleep(delay)

        raise RuntimeError(f"无法获取数据：{url}")

    def fetch_text(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        use_cache: bool = True,
        retry_http_codes: frozenset[int] = RETRYABLE_HTTP_CODES,
    ) -> str:
        """Fetch UTF-8 text from a URL, deduplicating concurrent requests when cached."""
        if not use_cache or headers:
            return self._fetch_once_with_retry(
                url, headers=headers, retry_http_codes=retry_http_codes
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

            text = self._fetch_once_with_retry(url, retry_http_codes=retry_http_codes)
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
    ) -> Any:
        """Fetch and parse JSON from a URL."""
        return json.loads(
            self.fetch_text(
                url,
                headers=headers,
                use_cache=use_cache,
                retry_http_codes=retry_http_codes,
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
