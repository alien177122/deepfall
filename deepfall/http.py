"""HTTP helpers: JSON and server-sent events, stdlib only, no vendor SDKs."""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from typing import Iterator


class HttpError(RuntimeError):
    def __init__(self, status: int, body: str, url: str) -> None:
        self.status = status
        self.body = body
        self.url = url
        super().__init__(f"HTTP {status} from {url}: {_scrub(body)[:400]}")


def _scrub(text: str) -> str:
    """Never let a key reach a log line."""
    for marker in ("sk-", "Bearer "):
        if marker in text:
            head, _, _ = text.partition(marker)
            return head + marker + "***"
    return text


def get_json(url: str, headers: dict, timeout: float = 30.0) -> dict:
    request = urllib.request.Request(url, method="GET")
    for key, value in headers.items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:  # pragma: no cover - network
        raise HttpError(exc.code, exc.read().decode("utf-8", "replace"), url) from None
    except (urllib.error.URLError, socket.timeout) as exc:  # pragma: no cover
        raise HttpError(0, str(exc), url) from None


def post_json(url: str, payload: dict, headers: dict, timeout: float = 60.0) -> dict:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    for key, value in headers.items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:  # pragma: no cover - network
        raise HttpError(exc.code, exc.read().decode("utf-8", "replace"), url) from None
    except (urllib.error.URLError, socket.timeout) as exc:  # pragma: no cover
        raise HttpError(0, str(exc), url) from None


def post_sse(url: str, payload: dict, headers: dict, timeout: float = 90.0) -> Iterator[dict]:
    """Yield each ``data:`` object from a streamed response."""
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("Accept", "text/event-stream")
    for key, value in headers.items():
        request.add_header(key, value)
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as exc:  # pragma: no cover - network
        raise HttpError(exc.code, exc.read().decode("utf-8", "replace"), url) from None
    except (urllib.error.URLError, socket.timeout) as exc:  # pragma: no cover
        raise HttpError(0, str(exc), url) from None
    with response:
        for raw in response:
            line = raw.decode("utf-8", "replace").strip()
            if not line or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                return
            try:
                yield json.loads(data)
            except json.JSONDecodeError:
                continue
