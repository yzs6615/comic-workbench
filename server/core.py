"""The one thread that owns Qt and the open chapter.

Qt image work and the open project's SQLite connection are both bound to the thread that
created them. Every call that needs either runs here, one at a time, in submission order.
"""
from __future__ import annotations

import asyncio
import contextvars
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable

# The chapter a request was made for (its X-Open-Id header), set by GuardMiddleware. Work a request
# hands to the core thread is checked against the chapter open *when it runs* there, so an edit made
# in one chapter never lands in another one opened in the meantime.
EXPECTED_OPEN: contextvars.ContextVar[str | None] = contextvars.ContextVar("expected_open", default=None)
MISSING_OPEN = "请求没有说明是对哪一次打开的工程做的，没有写入。请刷新页面后再试。"


class CoreWorker:
    """A single worker thread with an offscreen ``QGuiApplication`` and the workbench fonts."""

    def __init__(self, *, offscreen: bool = True):
        if offscreen:
            # Never create a real platform window: the backend only paints into QImages.
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cw-core")
        self._app = None
        self._owns_app = False
        self._thread_id: int | None = None
        self._closed = False
        self.font_families: frozenset[str] = frozenset()
        # Called in the core thread with a request's expected chapter before its work runs.
        self.guard: Callable[[str], None] | None = None
        self._pool.submit(self._boot).result()

    # -- lifecycle

    def _boot(self):
        from PySide6.QtGui import QFont, QGuiApplication

        from lettering_fonts import qt_family, register_fonts

        self._thread_id = threading.get_ident()
        app = QGuiApplication.instance()
        if app is None:
            app = QGuiApplication(["comic-workbench-web"])
            self._owns_app = True
        self._app = app
        # Pages drawn here (practice chapter, lettering) need the bundled faces, exactly as
        # the desktop workbench registers them at start-up.
        self.font_families = register_fonts()
        if self._owns_app:
            app.setFont(QFont(qt_family("Noto Sans CJK SC"), 10))

    def _shutdown_qt(self):
        app, self._app = self._app, None
        if app is not None and self._owns_app:
            # Qt must be torn down in the thread that created it, or the process exits non-zero.
            app.shutdown()
        del app

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self._pool.submit(self._shutdown_qt).result(timeout=30)
        finally:
            self._pool.shutdown(wait=True, cancel_futures=True)

    # -- running work

    @property
    def in_core(self) -> bool:
        return threading.get_ident() == self._thread_id

    def submit(self, fn, /, *args, **kwargs) -> Future:
        if self._closed:
            raise RuntimeError("工作台后台已关闭。")
        expected, guard = EXPECTED_OPEN.get(), self.guard
        if expected and guard is not None:
            work = fn

            def fn(*a, **k):
                guard(expected)
                return work(*a, **k)
        return self._pool.submit(fn, *args, **kwargs)

    def run(self, fn, /, *args, **kwargs):
        """Run fn in the core thread and wait for its result (directly if already there)."""
        if self.in_core:
            return fn(*args, **kwargs)
        return self.submit(fn, *args, **kwargs).result()

    async def call(self, fn, /, *args, **kwargs):
        if self.in_core:
            return fn(*args, **kwargs)
        return await asyncio.wrap_future(self.submit(fn, *args, **kwargs))
