"""The start page's two-page sample, produced by the real pipeline.

The left page is the practice chapter's original art; the right page is that same page after
``canvas.render_page_layers`` letters its two balloons, i.e. byte-for-byte what export writes.
"""
from __future__ import annotations

import tempfile
from contextlib import closing
from pathlib import Path
from threading import Lock

from PySide6.QtGui import QImage

from . import imaging

_lock = Lock()
_pages: dict[str, bytes] = {}


def _render() -> dict[str, bytes]:
    from canvas import render_page_layers
    from practice import practice_chapter

    with tempfile.TemporaryDirectory(prefix="cw-showcase-") as folder:
        with closing(practice_chapter(Path(folder))) as project:
            page = project.pages()[0]
            original = QImage.fromData(project.image_bytes(page.id))
            composite, _overlay = render_page_layers(original, project.bubbles(page.id))
            return {"original": imaging.encode(original), "lettered": imaging.encode(composite)}


def page(side: str) -> bytes:
    """PNG bytes of one side ('original' or 'lettered'); call from the core thread."""
    if side not in ("original", "lettered"):
        raise LookupError("未知样张。")
    with _lock:
        if not _pages:
            _pages.update(_render())
        return _pages[side]
