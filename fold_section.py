"""A part of the side panel that folds away, showing a one-line summary of itself while folded."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

PALETTES = {
    "day": dict(ink="#2F241D", muted="#8A7A6D", faint="#A3958A", hover="#F6EFE6", warn="#E5484D", rule="#EFE6DB"),
    "night": dict(ink="#F7ECEF", muted="#A8949E", faint="#85737D", hover="#241A20", warn="#FF6B6B", rule="#2A2026"),
}


class FoldHeader(QWidget):
    clicked = Signal()
    HEIGHT = 34

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.title = title
        self.summary = ""
        self.warn = False
        self.expanded = False
        self.mode = "day"
        self.hovered = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def sizeHint(self):
        return QSize(200, self.HEIGHT)

    def minimumSizeHint(self):
        return QSize(80, self.HEIGHT)

    def enterEvent(self, event):
        self.hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hovered = False
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        pal = PALETTES[self.mode]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        painter.setPen(QPen(QColor(pal["rule"]), 1))
        painter.drawLine(QPointF(rect.left(), rect.top() + 0.5), QPointF(rect.right(), rect.top() + 0.5))
        body = rect.adjusted(-4, 4, 4, -1)
        if self.hovered or self.hasFocus():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal["hover"]))
            painter.drawRoundedRect(body, 6, 6)

        # A small chevron: pointing right while folded, down while open.
        cx, cy = rect.left() + 7, body.center().y()
        path = QPainterPath()
        if self.expanded:
            path.moveTo(cx - 3.5, cy - 1.8)
            path.lineTo(cx, cy + 1.8)
            path.lineTo(cx + 3.5, cy - 1.8)
        else:
            path.moveTo(cx - 1.8, cy - 3.5)
            path.lineTo(cx + 1.8, cy)
            path.lineTo(cx - 1.8, cy + 3.5)
        pen = QPen(QColor(pal["muted"]), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        title_font = QFont(self.font())
        title_font.setPixelSize(12)
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor(pal["muted"]))
        left = rect.left() + 18
        title_width = QFontMetrics(title_font).horizontalAdvance(self.title)
        painter.drawText(QRectF(left, body.top(), title_width + 2, body.height()),
                         Qt.AlignmentFlag.AlignVCenter, self.title)
        if self.summary and not self.expanded:
            summary_font = QFont(self.font())
            summary_font.setPixelSize(12)
            painter.setFont(summary_font)
            painter.setPen(QColor(pal["warn"] if self.warn else pal["faint"]))
            start = left + title_width + 14
            width = rect.right() - 6 - start
            if width > 20:
                text = QFontMetrics(summary_font).elidedText(" ".join(self.summary.split()),
                                                             Qt.TextElideMode.ElideRight, int(width))
                painter.drawText(QRectF(start, body.top(), width, body.height()),
                                 Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, text)
        painter.end()


class FoldSection(QWidget):
    """A titled header that opens and closes the body under it."""
    toggled = Signal(bool)

    def __init__(self, title: str, body: QWidget, *, expanded: bool = False, parent=None):
        super().__init__(parent)
        self.header = FoldHeader(title, self)
        self.body = body
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.header)
        layout.addWidget(body)
        self.header.clicked.connect(lambda: self.set_expanded(not self.header.expanded, emit=True))
        self.set_expanded(expanded)

    def is_expanded(self) -> bool:
        return self.header.expanded

    def set_expanded(self, expanded: bool, *, emit: bool = False):
        expanded = bool(expanded)
        changed = expanded != self.header.expanded
        self.header.expanded = expanded
        self.body.setVisible(expanded)
        self.header.setToolTip("点按收起" if expanded else "点按展开")
        self.header.update()
        if changed and emit:
            self.toggled.emit(expanded)

    def set_summary(self, text: str, *, warn: bool = False):
        self.header.summary = text or ""
        self.header.warn = warn
        self.header.update()

    def summary(self) -> str:
        return self.header.summary

    def set_theme(self, mode: str):
        self.header.mode = "night" if mode == "night" else "day"
        self.header.update()
