"""Dialogue ink of an even weight, whatever face the line is set in.

Faces differ a lot in how dark they set. Measured as stem width per em, Noto Serif CJK Regular draws 0.047
and Noto Sans CJK Regular 0.068, while the original Japanese lettering of real chapters runs near 0.10: set
as they are, translations look pale and thin beside the artwork, and people bolden nearly every line by
hand. So each glyph run is drawn as its outline and, when its face is lighter than the target for its
weight, stroked with the same ink until it reaches it. Heavy faces are drawn as they are.
"""

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QRawFont, QTransform

# Stem width per em. Regular dialogue sits a little under the measured original (Chinese has more strokes
# per character than kana and needs its counters open); bold sits where Noto Sans CJK Bold already is.
REGULAR_STEM = 0.088
BOLD_STEM = 0.118
# A thin face is only thickened so far: past this its corners round off and small counters fill in.
MOST_ADDED = 0.035

_EM = 64
_SAMPLE_CJK = "永国我的是不了人见再说"
_SAMPLE_LATIN = "nohamburgefstiv"


def _sample(raw: QRawFont) -> str:
    return _SAMPLE_CJK if all(raw.supportsCharacter(c) for c in _SAMPLE_CJK[:3]) else _SAMPLE_LATIN


def _glyph_path(raw: QRawFont, indexes, positions) -> QPainterPath:
    path = QPainterPath()
    for index, position in zip(indexes, positions):
        path.addPath(raw.pathForGlyph(index).translated(position))
    return path


_stems: dict[tuple, float] = {}


def _stem(raw: QRawFont) -> float:
    """Stem width per em of a face: twice its ink area over its outline length, on sample characters."""
    text = _sample(raw)
    indexes = raw.glyphIndexesForString(text)
    advances = raw.advancesForGlyphIndexes(indexes)
    x, positions = 0.0, []
    for advance in advances:
        positions.append(QPointF(x, 0))
        x += advance.x()
    scale = _EM / max(1e-6, raw.pixelSize())
    path = QTransform.fromScale(scale, scale).map(_glyph_path(raw, indexes, positions))
    box = path.boundingRect().toAlignedRect().adjusted(-2, -2, 2, 2)
    if box.isEmpty() or path.length() <= 0:
        return REGULAR_STEM
    image = QImage(box.size(), QImage.Format.Format_Alpha8)
    image.fill(0)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(-box.x(), -box.y())
        painter.fillPath(path, QColor(0, 0, 0))
    pixels = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
    area = float(pixels[:, :image.width()].sum()) / 255
    return 2 * area / path.length() / _EM


def added_stroke(raw: QRawFont) -> float:
    """The pen width, per em, that brings this face to the target weight for its own weight."""
    if not raw.isValid():
        return 0.0
    key = (raw.familyName(), raw.styleName(), int(raw.weight()), raw.style() != QFont.Style.StyleNormal)
    if key not in _stems:
        _stems[key] = _stem(raw)
    target = BOLD_STEM if raw.weight() >= 600 else REGULAR_STEM
    return min(MOST_ADDED, max(0.0, target - _stems[key]))


def _pieces(layouts, origin):
    """(face, outline) of every glyph run, in drawing coordinates."""
    if hasattr(layouts, "pieces"):                      # vertical_layout.VerticalText: already placed
        for raw, path in layouts.pieces:
            yield raw, path.translated(origin)
        return
    for layout in layouts:
        for run in layout.glyphRuns():
            raw = run.rawFont()
            yield raw, _glyph_path(raw, run.glyphIndexes(), run.positions()).translated(origin)


def draw_lettering(painter: QPainter, layouts, origin: QPointF, color=QColor("#151515")):
    """Draw laid-out dialogue at origin, every run brought to an even weight."""
    painter.save()
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor(color))
        for raw, path in _pieces(layouts, origin):
            width = added_stroke(raw) * raw.pixelSize()
            if width > 0.05:
                painter.setPen(QPen(QColor(color), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                    Qt.PenJoinStyle.RoundJoin))
            else:
                painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPath(path)
    finally:
        painter.restore()
