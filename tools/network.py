"""Bounded network operations with explicit transient failure classification."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from email import message_from_bytes
import http.client
import io
import json
import os
import random
import re
import socket
import ssl
import subprocess
import sys
import time
import tempfile
import urllib.error
import urllib.parse
import urllib.request

TRANSIENT = {408, 425, 429, 500, 502, 503, 504}


class TransientError(OSError):
    """An operation is safe to replay after a transport failure."""


def retryable(error):
    if isinstance(error, urllib.error.HTTPError):
        return error.code in TRANSIENT or (
            error.code == 403 and error.headers.get("X-RateLimit-Remaining") == "0")
    if isinstance(error, (ssl.SSLError, ssl.CertificateError)):
        return False
    if isinstance(error, urllib.error.URLError):
        return retryable(error.reason)
    return isinstance(error, (TransientError, TimeoutError, ConnectionError,
                              socket.gaierror, http.client.IncompleteRead,
                              http.client.RemoteDisconnected))


def retry_hint(headers, now=None):
    now = datetime.now(timezone.utc).timestamp() if now is None else now
    value = headers.get("Retry-After", "").strip()
    if value.isdigit():
        return int(value)
    if value:
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - now)
        except (ValueError, TypeError, OverflowError):
            pass  # An invalid optional hint does not remove the bounded backoff.
    reset = headers.get("X-RateLimit-Reset", "")
    return max(0, int(reset) - now) if reset.isdigit() else 0


def retry(operation, *, attempts=4, budget=150, delay=2, clock=time.monotonic,
          sleep=time.sleep, jitter=random.random):
    """Call operation(remaining_seconds); validation belongs outside this loop."""
    if attempts < 1 or budget <= 0 or delay < 0:
        raise ValueError("Invalid retry limits")
    deadline = clock() + budget
    for attempt in range(attempts):
        remaining = deadline - clock()
        if remaining <= 0:
            raise TimeoutError("Operation exhausted its time budget")
        try:
            return operation(remaining)
        except Exception as error:
            if not retryable(error) or attempt + 1 == attempts:
                raise
            hint = retry_hint(error.headers) if isinstance(error, urllib.error.HTTPError) else 0
            pause = max(delay * 2 ** attempt + jitter(), hint)
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            if pause >= deadline - clock():
                raise TimeoutError("Retry delay exceeds the remaining operation budget") from error
            print(f"Transient failure; attempt {attempt + 1}/{attempts}, retry in {pause:.1f}s.", file=sys.stderr, flush=True)
            sleep(pause)
    raise AssertionError("Unreachable retry state")


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Never forward credentials to a redirect host or downgrade HTTPS."""

    def redirect_request(self, request, response, code, message, headers, url):
        before, after = urllib.parse.urlsplit(request.full_url), urllib.parse.urlsplit(url)
        if after.scheme != "https" or after.username or after.password:
            raise ValueError("Unsafe download redirect")
        redirected = super().redirect_request(request, response, code, message, headers, url)
        if redirected is not None and before.netloc != after.netloc:
            redirected.remove_header("Authorization")
        return redirected


def fetch(url, headers=None, *, limit=64 * 1024 * 1024):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("An unambiguous HTTPS URL is required")
    def attempt(remaining):
        # curl owns connection and total-transfer timeouts, including slow bodies.
        # Headers live in a private file rather than the process argument list.
        with tempfile.TemporaryDirectory(prefix="rustfs-http-") as temporary:
            from pathlib import Path
            directory = Path(temporary)
            header_file = directory / "request-headers"
            values = {"User-Agent": "rustfs-docker", **(headers or {})}
            if any("\n" in key + value or "\r" in key + value for key, value in values.items()):
                raise ValueError("Invalid HTTP header")
            header_file.write_text("".join(f"{key}: {value}\n" for key, value in values.items()))
            header_file.chmod(0o600)
            result = subprocess.run([
                "curl", "--disable", "--silent", "--show-error", "--location", "--max-redirs", "3",
                "--proto", "=https", "--proto-redir", "=https", "--retry", "0",
                "--connect-timeout", "5", "--max-time", str(min(30, remaining)),
                "--header", "@" + str(header_file), "--dump-header", str(directory / "headers"),
                "--output", str(directory / "body"), "--write-out", "%{http_code}", url,
            ], capture_output=True, text=True, timeout=min(30, remaining) + 5, check=False)
            if result.returncode:
                if result.returncode in {5, 6, 7, 16, 18, 28, 35, 52, 55, 56, 92, 95, 96}:
                    raise TransientError("HTTP transport did not complete")
                raise ValueError(f"HTTP transport rejected the request (curl exit {result.returncode})")
            body_path = directory / "body"
            if body_path.stat().st_size > limit:
                raise ValueError("Download exceeds its allowed size")
            blocks = [block for block in re.split(rb"\r?\n\r?\n", (directory / "headers").read_bytes())
                      if block.startswith(b"HTTP/")]
            if not blocks:
                raise ValueError("HTTP response lacks status headers")
            response_headers = message_from_bytes(blocks[-1].split(b"\n", 1)[1])
            body = body_path.read_bytes()
            if result.stdout != "200":
                if not result.stdout.isdigit():
                    raise ValueError("Invalid HTTP status")
                raise urllib.error.HTTPError(url, int(result.stdout), "HTTP request failed", response_headers, io.BytesIO(body))
            return body, response_headers

    return retry(attempt)


def github_headers():
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        try:
            result = subprocess.run(["gh", "auth", "token", "--hostname", "github.com"],
                                    capture_output=True, text=True, timeout=15, check=False)
        except FileNotFoundError:
            result = None
        if result is not None and result.returncode == 0:
            token = result.stdout.strip()
    return {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {token}"} if token else {})}


def github_json(url):
    if urllib.parse.urlsplit(url).netloc != "api.github.com":
        raise ValueError("GitHub credentials may only be sent to api.github.com")
    body, headers = fetch(url, github_headers())
    return json.loads(body), headers


def pages(url):
    seen = set()
    while url:
        if url in seen or len(seen) >= 100:
            raise ValueError("Invalid or excessive GitHub pagination")
        seen.add(url)
        page, headers = github_json(url)
        if not isinstance(page, list):
            raise ValueError("Expected a GitHub result list")
        yield from page
        links = urllib.request.parse_http_list(headers.get("Link", ""))
        next_links = [link.split(">", 1)[0].removeprefix("<") for link in links if 'rel="next"' in link]
        if len(next_links) > 1:
            raise ValueError("Ambiguous GitHub pagination")
        url = next_links[0] if next_links else ""
