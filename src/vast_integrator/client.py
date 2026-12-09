"""HTTP client for the Vast REST API (page section 9).

Raw REST over the standard library, not the ``vastai`` CLI or SDK: the CLI exits 0 on most
failures (user report), and an open SDK version range broke SkyPilot's launches. One small
client with no dependencies is easier to keep right and to copy.
"""

from __future__ import annotations

import json as jsonlib
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from vast_integrator.errors import OutcomeUnknown, RateLimited, TwoFactorRequired, VastError

BASE_URL = "https://console.vast.ai"
VERSION = "0.1.0"


class TransportError(Exception):
    """The request got no HTTP response. ``sent`` is False only when the request
    certainly never reached the server (connection refused, DNS failure)."""

    def __init__(self, message: str, *, sent: bool) -> None:
        super().__init__(message)
        self.sent = sent


# (method, url, headers, body, timeout) -> (status, body text). Tests swap in a fake API.
Transport = Callable[[str, str, dict[str, str], bytes | None, float], tuple[int, str]]


def urllib_transport(
    method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
) -> tuple[int, str]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except urllib.error.URLError as exc:
        never_sent = isinstance(exc.reason, (ConnectionRefusedError, socket.gaierror))
        raise TransportError(f"{method} {url}: {exc.reason}", sent=not never_sent) from exc
    except (TimeoutError, OSError) as exc:
        raise TransportError(f"{method} {url}: {exc!r}", sent=True) from exc


def _is_two_factor(status: int, data: dict) -> bool:
    text = jsonlib.dumps(data).lower()
    return status == 401 and ("two factor" in text or "2fa" in text)


def _message(data: dict) -> str:
    return str(data.get("msg") or data.get("error") or data.get("detail") or data.get("raw") or data)[:300]


class VastClient:
    """Authenticated calls to ``console.vast.ai`` with backoff.

    Args:
        api_key: The user's key. Ask for a key scoped to what the tool does. Never send
            it to an instance; instances have their own ``CONTAINER_API_KEY``.
        tool_name: Sent in the User-Agent and as ``__SOURCE`` in each instance's env, so
            the rentals can be told apart (for example ``"mytool/1.2"``).
        base_url: Overridable for tests.
        timeout: Seconds per request.
        max_retries: Retries on 429, 5xx and network errors, backing off 1, 2, 4, ... s.
        transport: Sends one request. Defaults to ``urllib``; tests pass a fake API.
        sleep, monotonic: Swappable so tests run without waiting.
    """

    def __init__(
        self,
        api_key: str,
        *,
        tool_name: str,
        base_url: str = BASE_URL,
        timeout: float = 30.0,
        max_retries: int = 4,
        transport: Transport = urllib_transport,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not api_key:
            raise ValueError("api_key is empty")
        self._api_key = api_key
        self.tool_name = tool_name
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self.transport = transport
        self.sleep = sleep
        self.monotonic = monotonic

    def __repr__(self) -> str:
        return f"VastClient(tool_name={self.tool_name!r}, base_url={self.base_url!r})"

    def send(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        idempotent: bool = True,
    ) -> tuple[int, dict]:
        """Send one request and return ``(status, parsed body)`` without judging the status.

        Retries 429 (always safe: the call was refused). Retries 5xx and network errors only
        when ``idempotent``; for a create, those raise ``OutcomeUnknown``, because sending a
        create twice can rent two machines. Raises ``RateLimited`` when 429s outlast the
        retries and ``TwoFactorRequired`` on a 401 that asks for 2FA.
        """
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode(
                {k: v if isinstance(v, str) else jsonlib.dumps(v) for k, v in params.items()}
            )
        body = None if json is None else jsonlib.dumps(json).encode()
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
            "User-Agent": f"{self.tool_name} vast-integrator/{VERSION}",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"

        last = ""
        for attempt in range(self.max_retries + 1):
            backoff = float(2**attempt)
            try:
                status, text = self.transport(method, url, headers, body, self.timeout)
            except TransportError as exc:
                if not idempotent and exc.sent:
                    raise OutcomeUnknown(f"{method} {path}: no answer ({exc})") from exc
                last = str(exc)
                if attempt < self.max_retries:
                    self.sleep(backoff)
                continue
            try:
                data = jsonlib.loads(text) if text else {}
            except ValueError:
                data = {"raw": text[:500]}
            if not isinstance(data, dict):
                data = {"value": data}
            if status == 429:
                last = "HTTP 429"
                if attempt < self.max_retries:
                    self.sleep(backoff)
                continue
            if status >= 500:
                if not idempotent:
                    raise OutcomeUnknown(f"{method} {path}: HTTP {status}, outcome unknown", status=status, body=data)
                last = f"HTTP {status} {_message(data)}"
                if attempt < self.max_retries:
                    self.sleep(backoff)
                continue
            if _is_two_factor(status, data):
                raise TwoFactorRequired(f"{method} {path}: {_message(data)}", status=status, body=data)
            return status, data
        if last == "HTTP 429":
            raise RateLimited(f"{method} {path}: still rate limited after {self.max_retries} retries", status=429)
        raise VastError(f"{method} {path}: gave up after {self.max_retries} retries ({last})")

    def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
    ) -> dict:
        """Like ``send``, but raises ``VastError`` on any non-2xx status or on
        ``"success": false``, with the parsed body attached."""
        status, data = self.send(method, path, json=json, params=params)
        if status >= 400 or data.get("success") is False:
            raise VastError(f"{method} {path}: HTTP {status} {_message(data)}", status=status, body=data)
        return data
