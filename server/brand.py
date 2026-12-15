"""The geometric seal mark: a vermilion frame cut into manga panels.

The title bar draws the same mark as inline SVG; this paints it for the window/taskbar icon.
Call from the core thread.
"""
from __future__ import annotations

import struct
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen

from . import imaging

VERMILION = "#C93B2B"


def seal_image(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    unit = size / 20.0
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor("#FAF8F4"))
        painter.setPen(QPen(QColor(VERMILION), 1.6 * unit))
        painter.drawRect(QRectF(1.6 * unit, 1.6 * unit, 16.8 * unit, 16.8 * unit))
        painter.setPen(QPen(QColor(VERMILION), 1.3 * unit))
        painter.drawLine(QPointF(1.6 * unit, 8.6 * unit), QPointF(18.4 * unit, 8.6 * unit))
        painter.drawLine(QPointF(9.6 * unit, 8.6 * unit), QPointF(9.6 * unit, 18.4 * unit))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(VERMILION))
        painter.drawRect(QRectF(11.4 * unit, 10.4 * unit, 5.2 * unit, 6.2 * unit))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(VERMILION), 1.2 * unit))
        painter.drawEllipse(QRectF(10.6 * unit, 3.4 * unit, 5.6 * unit, 3.6 * unit))
    return image


def write_icon(path: Path) -> Path:
    """A multi-size .ico with PNG-compressed entries (no Qt image plugin needed)."""
    sizes = (16, 24, 32, 48, 64, 128, 256)
    blobs = [imaging.encode(seal_image(s)) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = len(header) + 16 * len(sizes)
    entries = b""
    for size, blob in zip(sizes, blobs):
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + entries + b"".join(blobs))
    return path
