"""Test clients that speak to the service as the page does."""
from __future__ import annotations

from fastapi.testclient import TestClient


class PageClient(TestClient):
    """Like the page, says which chapter opening each request is for (X-Open-Id): the one open when
    the request is sent. A request that names its own (or an empty one) is sent as it is, so tests of
    refused, stale or missing openings still can."""

    def __init__(self, app, ctx, **kwargs):
        super().__init__(app, **kwargs)
        self._ctx = ctx

    def request(self, method, url, *args, headers=None, **kwargs):
        headers = dict(headers or {})
        if not any(name.lower() == "x-open-id" for name in headers):
            opened = self._ctx.host.open_id
            if opened:
                headers["X-Open-Id"] = opened
        return super().request(method, url, *args, headers=headers, **kwargs)
