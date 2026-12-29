"""Offline unit tests for HttpClient retry, backoff, throttling, and GitHub API fallback."""

from __future__ import annotations

import http.client
import io
import os
import unittest
from datetime import datetime, timedelta, timezone
from email.message import Message
from email.utils import format_datetime
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request

from rules_builder.core.http import HttpClient, github_raw_to_api_url


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


def _http_error(
    url: str,
    code: int,
    msg: str,
    *,
    headers: dict[str, str] | None = None,
) -> HTTPError:
    hdrs = Message()
    for key, value in (headers or {}).items():
        hdrs[key] = value
    return HTTPError(url, code, msg, hdrs, io.BytesIO(b""))


class TestHttpClient(unittest.TestCase):
    def test_github_raw_to_api_url_variants(self) -> None:
        self.assertEqual(
            github_raw_to_api_url(
                "https://raw.githubusercontent.com/gaoyifan/china-operator-ip/refs/heads/ip-lists/unicom.txt"
            ),
            "https://api.github.com/repos/gaoyifan/china-operator-ip/contents/unicom.txt?ref=refs%2Fheads%2Fip-lists",
        )
        self.assertEqual(
            github_raw_to_api_url(
                "https://raw.githubusercontent.com/owner/repo/refs/tags/v1.0/dir/file.list"
            ),
            "https://api.github.com/repos/owner/repo/contents/dir/file.list?ref=refs%2Ftags%2Fv1.0",
        )
        self.assertEqual(
            github_raw_to_api_url(
                "https://raw.githubusercontent.com/dler-io/Rules/main/Clash/Provider/Google%20FCM.yaml"
            ),
            "https://api.github.com/repos/dler-io/Rules/contents/Clash/Provider/Google%20FCM.yaml?ref=main",
        )
        self.assertEqual(
            github_raw_to_api_url(
                "https://github.com/Loyalsoldier/surge-rules/raw/release/cncidr.txt"
            ),
            "https://api.github.com/repos/Loyalsoldier/surge-rules/contents/cncidr.txt?ref=release",
        )
        self.assertEqual(
            github_raw_to_api_url(
                "https://github.com/gaoyifan/china-operator-ip/raw/refs/heads/ip-lists/unicom.txt"
            ),
            "https://api.github.com/repos/gaoyifan/china-operator-ip/contents/unicom.txt?ref=refs%2Fheads%2Fip-lists",
        )

        # Non-raw, non-GitHub, query-bearing, or truncated URLs must return None.
        self.assertIsNone(github_raw_to_api_url("https://example.com/list.txt"))
        self.assertIsNone(
            github_raw_to_api_url("https://github.com/Loyalsoldier/surge-rules/blob/release/cncidr.txt")
        )
        self.assertIsNone(
            github_raw_to_api_url("https://raw.githubusercontent.com/owner/repo/refs/heads/main")
        )
        self.assertIsNone(
            github_raw_to_api_url(
                "https://raw.githubusercontent.com/owner/repo/main/file.txt?token=abc"
            )
        )

    def test_retry_delay_respects_retry_after_and_jitter(self) -> None:
        client = HttpClient(retries=5)
        with mock.patch("rules_builder.core.http.random.uniform", return_value=0.5):
            self.assertEqual(client._retry_delay(0), 2.5)
            self.assertEqual(client._retry_delay(3), 16.5)
            self.assertEqual(client._retry_delay(4), 30.5)

            err_int = _http_error("https://example.invalid", 503, "Busy", headers={"Retry-After": "12"})
            self.assertEqual(client._retry_delay(0, err_int), 12.5)

            future = datetime.now(timezone.utc) + timedelta(seconds=20)
            err_date = _http_error(
                "https://example.invalid",
                503,
                "Busy",
                headers={"Retry-After": format_datetime(future, usegmt=True)},
            )
            delay_date = client._retry_delay(0, err_date)
            self.assertGreaterEqual(delay_date, 18.0)
            self.assertLessEqual(delay_date, 22.0)

    def test_retries_transient_503_and_connection_errors_then_succeeds(self) -> None:
        client = HttpClient(retries=4)
        url = "https://example.invalid/data.txt"
        calls = 0

        def fake_urlopen(_req: Request, timeout: int = 30) -> _FakeResponse:
            nonlocal calls
            del timeout
            calls += 1
            if calls == 1:
                raise _http_error(url, 503, "Backend.max_conn reached")
            if calls == 2:
                raise http.client.RemoteDisconnected("closed")
            if calls == 3:
                raise ConnectionResetError("reset by peer")
            return _FakeResponse(b"ok\n")

        with (
            mock.patch("rules_builder.core.http.urlopen", side_effect=fake_urlopen),
            mock.patch("rules_builder.core.http.sleep") as mock_sleep,
        ):
            self.assertEqual(client.fetch_text(url), "ok\n")
            self.assertEqual(calls, 4)
            self.assertEqual(mock_sleep.call_count, 3)

    def test_raw_github_503_falls_back_to_contents_api_and_caches(self) -> None:
        client = HttpClient(retries=3)
        raw_url = "https://raw.githubusercontent.com/gaoyifan/china-operator-ip/refs/heads/ip-lists/unicom.txt"
        expected_api_url = (
            "https://api.github.com/repos/gaoyifan/china-operator-ip/contents/unicom.txt"
            "?ref=refs%2Fheads%2Fip-lists"
        )
        seen_requests: list[Request] = []

        def fake_urlopen(req: Request, timeout: int = 30) -> _FakeResponse:
            del timeout
            seen_requests.append(req)
            if req.full_url == raw_url:
                raise _http_error(raw_url, 503, "Backend.max_conn reached")
            if req.full_url == expected_api_url:
                self.assertEqual(req.get_header("Accept"), "application/vnd.github.raw+json")
                self.assertEqual(req.get_header("Authorization"), "Bearer test-token")
                return _FakeResponse(b"1.1.8.0/24\n")
            raise AssertionError(f"Unexpected URL: {req.full_url}")

        with (
            mock.patch.dict(os.environ, {"GITHUB_TOKEN": "test-token"}, clear=False),
            mock.patch("rules_builder.core.http.urlopen", side_effect=fake_urlopen),
            mock.patch("rules_builder.core.http.sleep"),
        ):
            text = client.fetch_text(raw_url)
            self.assertEqual(text, "1.1.8.0/24\n")
            # Second call hits in-memory cache without issuing further HTTP requests.
            self.assertEqual(client.fetch_text(raw_url), "1.1.8.0/24\n")

        self.assertEqual(len(seen_requests), 4)
        self.assertEqual([r.full_url for r in seen_requests[:3]], [raw_url] * 3)
        self.assertEqual(seen_requests[3].full_url, expected_api_url)

    def test_raw_github_404_fails_fast_without_api_fallback(self) -> None:
        client = HttpClient(retries=3)
        raw_url = "https://raw.githubusercontent.com/owner/repo/main/missing.list"
        seen_urls: list[str] = []

        def fake_urlopen(req: Request, timeout: int = 30) -> _FakeResponse:
            del timeout
            seen_urls.append(req.full_url)
            raise _http_error(raw_url, 404, "Not Found")

        with (
            mock.patch("rules_builder.core.http.urlopen", side_effect=fake_urlopen),
            mock.patch("rules_builder.core.http.sleep") as mock_sleep,
        ):
            with self.assertRaises(HTTPError) as ctx:
                client.fetch_text(raw_url)

        self.assertEqual(ctx.exception.code, 404)
        self.assertEqual(seen_urls, [raw_url])
        mock_sleep.assert_not_called()

    def test_raw_github_raises_original_error_when_fallback_also_fails(self) -> None:
        client = HttpClient(retries=2)
        raw_url = "https://raw.githubusercontent.com/owner/repo/main/file.txt"

        def fake_urlopen(req: Request, timeout: int = 30) -> _FakeResponse:
            del timeout
            if req.full_url == raw_url:
                raise _http_error(raw_url, 503, "Backend.max_conn reached")
            raise _http_error(req.full_url, 403, "rate limit exceeded")

        with (
            mock.patch("rules_builder.core.http.urlopen", side_effect=fake_urlopen),
            mock.patch("rules_builder.core.http.sleep"),
        ):
            with self.assertRaises(HTTPError) as ctx:
                client.fetch_text(raw_url)

        self.assertEqual(ctx.exception.code, 503)
        self.assertEqual(ctx.exception.reason, "Backend.max_conn reached")

    def test_github_raw_redirect_shares_raw_host_semaphore(self) -> None:
        client = HttpClient(max_per_host=4)
        sem_direct = client._get_host_semaphore(
            "https://raw.githubusercontent.com/Loyalsoldier/surge-rules/release/cncidr.txt"
        )
        sem_redirect = client._get_host_semaphore(
            "https://github.com/Loyalsoldier/surge-rules/raw/release/cncidr.txt"
        )
        sem_other = client._get_host_semaphore("https://github.com/MetaCubeX/mihomo/releases/latest")
        self.assertIs(sem_direct, sem_redirect)
        self.assertIsNot(sem_direct, sem_other)

    def test_host_max_concurrency_caps_ripestat(self) -> None:
        client = HttpClient(max_per_host=4)
        ripe_sem = client._get_host_semaphore(
            "https://stat.ripe.net/data/ris-prefixes/data.json?resource=AS62014"
        )
        other_sem = client._get_host_semaphore("https://ip.guide/AS62014")
        # Acquire non-blocking to verify exact semaphore capacity.
        self.assertTrue(ripe_sem.acquire(blocking=False))
        self.assertTrue(ripe_sem.acquire(blocking=False))
        self.assertFalse(ripe_sem.acquire(blocking=False))
        ripe_sem.release()
        ripe_sem.release()

        for _ in range(4):
            self.assertTrue(other_sem.acquire(blocking=False))
        self.assertFalse(other_sem.acquire(blocking=False))
        for _ in range(4):
            other_sem.release()

        # Global max_per_host lower than host cap must still apply.
        tight_client = HttpClient(max_per_host=1)
        tight_ripe = tight_client._get_host_semaphore(
            "https://stat.ripe.net/data/ris-prefixes/data.json?resource=AS62014"
        )
        self.assertTrue(tight_ripe.acquire(blocking=False))
        self.assertFalse(tight_ripe.acquire(blocking=False))
        tight_ripe.release()

    def test_fetch_text_honors_per_request_retries_and_timeout(self) -> None:
        client = HttpClient(retries=5, timeout=30)
        url = "https://example.invalid/slow.json"
        seen_timeouts: list[int] = []

        def fake_urlopen(_req: Request, timeout: int = 30) -> _FakeResponse:
            seen_timeouts.append(timeout)
            raise _http_error(url, 502, "Bad Gateway")

        with (
            mock.patch("rules_builder.core.http.urlopen", side_effect=fake_urlopen),
            mock.patch("rules_builder.core.http.sleep") as mock_sleep,
        ):
            with self.assertRaises(HTTPError) as ctx:
                client.fetch_text(url, max_retries=2, timeout=12)

        self.assertEqual(ctx.exception.code, 502)
        self.assertEqual(seen_timeouts, [12, 12])
        self.assertEqual(mock_sleep.call_count, 1)


if __name__ == "__main__":
    unittest.main()
