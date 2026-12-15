"""Keep the local API to this window only.

* Every ``/api`` request carries the per-launch token (``Authorization: Bearer`` header, or
  ``?t=`` for ``<img>`` loads that cannot set headers). Other local programs and web pages
  the user visits do not know it.
* The ``Host`` header must name the loopback address we bound, which defeats DNS rebinding.
* API responses are never cached and never sniffed.
"""
from __future__ import annotations

import secrets
from urllib.parse import parse_qs

import json
import re

from .core import EXPECTED_OPEN, MISSING_OPEN

# Writes that act on the chapter open now. The page must say which opening it made them for
# (X-Open-Id); one that does not is refused rather than applied to whatever chapter is open.
# Opening, creating and closing chapters, preferences, the shelf and the reader name no opening.
_CHAPTER_WRITES = ("/api/session/", "/api/review/", "/api/roles/", "/api/sizes", "/api/writing/",
                   "/api/prepare/", "/api/translate/plan", "/api/translate/start", "/api/translate/stop",
                   "/api/export/start", "/api/export/file", "/api/notes")
# Closing checks its opening itself (nothing to name when nothing is open: app.close_session).
_OPENING_FREE = ("/api/session/close",)
# 加入当前工程 puts the chapter open now on a shelf: it names that chapter's opening too.
_SHELF_CURRENT = re.compile(r"/api/shelf/books/\d+/current")


def needs_open(method: str, path: str) -> bool:
    if method in ("GET", "HEAD", "OPTIONS") or path in _OPENING_FREE:
        return False
    return path.startswith(_CHAPTER_WRITES) or bool(_SHELF_CURRENT.fullmatch(path))


def new_token() -> str:
    return secrets.token_urlsafe(32)


class GuardMiddleware:
    def __init__(self, app, *, token: str, allowed_hosts: set[str] | None = None):
        self.app = app
        self.token = token
        # None disables the Host check (in-process tests); a set is filled once the port is known.
        self.allowed_hosts = allowed_hosts

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        if self.allowed_hosts is not None and headers.get("host", "") not in self.allowed_hosts:
            return await _reject(send, 421, "Misdirected request")
        path = scope.get("path", "")
        is_api = path == "/api" or path.startswith("/api/")
        if is_api and scope.get("method") != "OPTIONS" and not self._authorized(scope, headers):
            return await _reject(send, 401, "Unauthorized")

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                extra = [(b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer")]
                if is_api:
                    extra.append((b"cache-control", b"no-store"))
                message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        # The chapter this request was made for; work it hands to the core thread is checked there.
        expected = headers.get("x-open-id", "").strip()[:40] if is_api else ""
        if is_api and not expected and needs_open(scope.get("method", ""), path):
            return await _reject_json(send, 409, {"detail": MISSING_OPEN, "stale": True})
        marker = EXPECTED_OPEN.set(expected or None)
        try:
            return await self.app(scope, receive, send_with_headers)
        finally:
            EXPECTED_OPEN.reset(marker)

    def _authorized(self, scope, headers) -> bool:
        supplied = ""
        auth = headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            supplied = auth[7:].strip()
        if not supplied:
            query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
            supplied = (query.get("t") or [""])[0]
        return bool(supplied) and secrets.compare_digest(supplied.encode(), self.token.encode())


async def _reject(send, status: int, text: str):
    body = text.encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                            (b"content-length", str(len(body)).encode()),
                            (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": body})


async def _reject_json(send, status: int, data: dict):
    body = json.dumps(data, ensure_ascii=False).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode()),
                            (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": body})
