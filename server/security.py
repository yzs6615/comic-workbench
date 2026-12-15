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

from .core import EXPECTED_OPEN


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
