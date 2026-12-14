"""Exercise retry decisions without network access or real sleeps."""

import io
import json
from pathlib import Path
import ssl
import subprocess
import unittest
import urllib.error
from unittest.mock import Mock, patch

from tools.network import fetch, github_json, retry, retry_hint, retryable


class NetworkTests(unittest.TestCase):
    def test_transient_failure_then_success(self):
        operation = Mock(side_effect=[ConnectionResetError(), b"complete"])
        sleep = Mock()
        self.assertEqual(retry(operation, sleep=sleep, jitter=lambda: 0), b"complete")
        sleep.assert_called_once_with(2)

    def test_exhaustion_preserves_failure(self):
        error = ConnectionResetError("unavailable")
        operation = Mock(side_effect=error)
        with self.assertRaises(ConnectionResetError):
            retry(operation, attempts=3, sleep=lambda _: None, jitter=lambda: 0)
        self.assertEqual(operation.call_count, 3)

    def test_permanent_failures_are_not_retried(self):
        for error in [ValueError("checksum"), ssl.SSLCertVerificationError(),
                      urllib.error.URLError(ssl.SSLCertVerificationError()),
                      urllib.error.HTTPError("https://example.com", 401, "denied", {}, io.BytesIO())]:
            with self.subTest(error=type(error).__name__):
                operation = Mock(side_effect=error)
                with self.assertRaises(type(error)):
                    retry(operation)
                self.assertEqual(operation.call_count, 1)

    def test_retry_after_above_budget_fails_without_sleep(self):
        error = urllib.error.HTTPError("https://example.com", 429, "limited",
                                       {"Retry-After": "500"}, io.BytesIO())
        sleep = Mock()
        with self.assertRaises(TimeoutError):
            retry(Mock(side_effect=error), sleep=sleep)
        sleep.assert_not_called()

    def test_retry_after_date_and_reset(self):
        self.assertEqual(retry_hint({"Retry-After": "Thu, 01 Jan 1970 00:01:00 GMT"}, 0), 60)
        self.assertEqual(retry_hint({"X-RateLimit-Reset": "60"}, 20), 40)
        self.assertEqual(retry_hint({"Retry-After": "bad"}, 0), 0)

    def test_missing_resource_is_not_transient(self):
        self.assertFalse(retryable(urllib.error.HTTPError("url", 404, "missing", {}, None)))

    def test_invalid_budget_is_rejected(self):
        for kwargs in [{"attempts": 0}, {"budget": 0}, {"delay": -1}]:
            with self.assertRaises(ValueError):
                retry(lambda _: None, **kwargs)

    def test_transfer_timeouts_and_credentials_are_bounded_and_private(self):
        def response(arguments, **kwargs):
            self.assertEqual(arguments[arguments.index("--connect-timeout") + 1], "5")
            self.assertLessEqual(float(arguments[arguments.index("--max-time") + 1]), 30)
            self.assertEqual(arguments[arguments.index("--retry") + 1], "0")
            self.assertFalse(any("private-token" in argument for argument in arguments))
            secret = Path(arguments[arguments.index("--header") + 1].removeprefix("@"))
            self.assertEqual(secret.stat().st_mode & 0o777, 0o600)
            Path(arguments[arguments.index("--dump-header") + 1]).write_bytes(b"HTTP/2 200\r\nContent-Type: application/json\r\n\r\n")
            Path(arguments[arguments.index("--output") + 1]).write_bytes(b'{"complete":true}')
            return subprocess.CompletedProcess(arguments, 0, "200", "")
        with patch("tools.network.subprocess.run", side_effect=response):
            body, _ = fetch("https://example.com", {"Authorization": "Bearer private-token"})
        self.assertTrue(json.loads(body)["complete"])

    def test_malformed_success_is_not_retried(self):
        with patch("tools.network.github_headers", return_value={}), patch(
            "tools.network.fetch", return_value=(b"{broken", {})
        ) as request:
            with self.assertRaises(json.JSONDecodeError):
                github_json("https://api.github.com/example")
            self.assertEqual(request.call_count, 1)
