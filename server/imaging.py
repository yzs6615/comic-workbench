"""Image encoding for the web UI. Call these from the core thread only."""
from __future__ import annotations

from collections import OrderedDict
from threading import Lock

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QImage, QPainter


def encode(image: QImage, fmt: str = "PNG", quality: int = -1) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, fmt, quality):
        raise ValueError("图片编码失败。")
    return bytes(buffer.data())


def thumbnail(data: bytes, width: int) -> bytes:
    """A JPEG preview of a page, flattened onto white paper and never upscaled."""
    image = QImage.fromData(data)
    if image.isNull():
        raise ValueError("无法读取页面图片。")
    width = max(48, min(int(width), 960))
    if image.width() > width:
        image = image.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)
    flat = QImage(image.size(), QImage.Format.Format_RGB32)
    flat.fill(QColor("#FFFFFF"))
    with QPainter(flat) as painter:
        painter.drawImage(0, 0, image)
    return encode(flat, "JPEG", 86)


class BytesCache:
    """A small thread-safe LRU for encoded previews."""

    def __init__(self, limit: int = 256):
        self._items: OrderedDict = OrderedDict()
        self._limit = limit
        self._lock = Lock()

    def get(self, key):
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key]
        return None

    def put(self, key, value):
        with self._lock:
            self._items[key] = value
            self._items.move_to_end(key)
            while len(self._items) > self._limit:
                self._items.popitem(last=False)
        return value

    def clear(self):
        with self._lock:
            self._items.clear()
