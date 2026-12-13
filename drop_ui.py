"""The look of bringing pages in: the empty canvas that asks for them, and the veil shown while dragging."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

PALETTES = {
    "day": dict(accent="#D94312", accent_soft="#FBE3D6", paper="#FFFDF8", sheet="#F3EADF", ink="#2F241D",
                muted="#7A6A5D", line="#D8C6B4", veil=(244, 236, 226, 200)),
    "night": dict(accent="#E0249F", accent_soft="#3A1530", paper="#251B21", sheet="#1D1519", ink="#F7ECEF",
                  muted="#A8949E", line="#4A3640", veil=(10, 7, 9, 210)),
}


def palette(mode: str) -> dict:
    return PALETTES["night" if mode == "night" else "day"]


def draw_pages_glyph(painter: QPainter, rect: QRectF, mode: str) -> None:
    """Two manga pages, the front one with a balloon, and a round arrow badge: "pages come in here"."""
    pal = palette(mode)
    size = min(rect.width(), rect.height())
    center = rect.center()
    page_w, page_h = size * 0.5, size * 0.66
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    for angle, dx, fill in ((-11, -size * 0.1, pal["sheet"]), (6, size * 0.06, pal["paper"])):
        painter.save()
        painter.translate(center + QPointF(dx, -size * 0.02))
        painter.rotate(angle)
        page = QRectF(-page_w / 2, -page_h / 2, page_w, page_h)
        painter.setPen(QPen(QColor(pal["line"]), max(1.0, size * 0.018)))
        painter.setBrush(QColor(fill))
        painter.drawRoundedRect(page, size * 0.04, size * 0.04)
        if angle > 0:   # panel rule and a speech balloon on the front page
            painter.setPen(QPen(QColor(pal["line"]), max(1.0, size * 0.014)))
            painter.drawLine(QPointF(page.left() + page_w * 0.12, page.top() + page_h * 0.56),
                             QPointF(page.right() - page_w * 0.12, page.top() + page_h * 0.56))
            balloon = QRectF(page.left() + page_w * 0.18, page.top() + page_h * 0.12, page_w * 0.56, page_h * 0.32)
            path = QPainterPath()
            path.addEllipse(balloon)
            tail = QPainterPath()
            tail.moveTo(balloon.center().x() - page_w * 0.04, balloon.bottom() - page_h * 0.02)
            tail.lineTo(balloon.center().x() - page_w * 0.16, balloon.bottom() + page_h * 0.1)
            tail.lineTo(balloon.center().x() + page_w * 0.06, balloon.bottom() - page_h * 0.03)
            tail.closeSubpath()
            painter.setPen(QPen(QColor(pal["ink"]), max(1.0, size * 0.016)))
            painter.setBrush(QColor(pal["paper"]))
            painter.drawPath(path.united(tail))
        painter.restore()
    radius = size * 0.17
    badge = QPointF(center.x() + size * 0.26, center.y() + size * 0.27)
    painter.setPen(QPen(QColor(pal["paper"]), max(2.0, size * 0.035)))
    painter.setBrush(QColor(pal["accent"]))
    painter.drawEllipse(badge, radius, radius)
    pen = QPen(QColor("#FFFFFF"), max(1.5, size * 0.03), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
               Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    arrow = radius * 0.5
    painter.drawLine(QPointF(badge.x(), badge.y() - arrow), QPointF(badge.x(), badge.y() + arrow))
    painter.drawPolyline([QPointF(badge.x() - arrow * 0.7, badge.y() + arrow * 0.25),
                          QPointF(badge.x(), badge.y() + arrow),
                          QPointF(badge.x() + arrow * 0.7, badge.y() + arrow * 0.25)])
    painter.restore()


class PagesGlyph(QWidget):
    def __init__(self, size: int = 96, parent=None):
        super().__init__(parent)
        self.mode = "day"
        self.setFixedSize(size, size)

    def set_theme(self, mode: str):
        self.mode = mode
        self.update()

    def paintEvent(self, _event):
        draw_pages_glyph(QPainter(self), QRectF(self.rect()), self.mode)


class EmptyCanvas(QWidget):
    """What the canvas shows before there is a page: where pages come from, and the buttons to fetch them."""
    pickImages = Signal()
    pickFolder = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("emptyCanvas")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        outer = QVBoxLayout(self)
        outer.addStretch(1)
        self.glyph = PagesGlyph(104)
        outer.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addSpacing(18)
        title = QLabel("把漫画拖进来")
        title.setObjectName("emptyCanvasTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(title)
        outer.addSpacing(6)
        detail = QLabel("单张图片、一批图片或整个文件夹都可以，截图按 Ctrl+V 粘贴。\n导入后看顶部提示，检查识别结果，再翻译。")
        detail.setObjectName("emptyCanvasDetail")
        detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(detail)
        outer.addSpacing(22)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)
        images = QPushButton("选择图片…")
        images.setProperty("primary", True)
        images.setCursor(Qt.CursorShape.PointingHandCursor)
        images.setToolTip("选择一张或多张漫画图片（Ctrl+I）")
        images.clicked.connect(self.pickImages)
        row.addWidget(images)
        folder = QPushButton("选择文件夹…")
        folder.setCursor(Qt.CursorShape.PointingHandCursor)
        folder.setToolTip("导入整个文件夹里的页面，按文件名顺序排好（Ctrl+Shift+I）")
        folder.clicked.connect(self.pickFolder)
        row.addWidget(folder)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(1)
        self.buttons = (images, folder)

    def set_theme(self, mode: str):
        self.glyph.set_theme(mode)


class DropOverlay(QWidget):
    """A veil over the window while files are dragged in, saying what letting go will do."""

    def __init__(self, parent):
        super().__init__(parent)
        self.mode = "day"
        self.title = ""
        self.detail = ""
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def set_theme(self, mode: str):
        self.mode = mode
        self.update()

    def show_message(self, title: str, detail: str = ""):
        self.title, self.detail = title, detail
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self.update()

    def paintEvent(self, _event):
        pal = palette(self.mode)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(*pal["veil"]))
        frame = QRectF(self.rect()).adjusted(18, 18, -18, -18)
        pen = QPen(QColor(pal["accent"]), 2.0, Qt.PenStyle.CustomDashLine)
        pen.setDashPattern([6, 5])
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(frame, 18, 18)
        center = frame.center()
        card = QRectF(0, 0, min(600.0, frame.width() - 40), 252)
        card.moveCenter(center)
        for spread, alpha in ((14, 10), (8, 16), (3, 22)):     # soft shadow under the card
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(card.adjusted(-spread / 2, -spread / 4, spread / 2, spread), 22, 22)
        painter.setPen(QPen(QColor(pal["line"]), 1.0))
        painter.setBrush(QColor(pal["paper"]))
        painter.drawRoundedRect(card, 20, 20)
        draw_pages_glyph(painter, QRectF(center.x() - 56, card.top() + 26, 112, 112), self.mode)
        title_font = QFont(self.font())
        title_font.setPixelSize(22)
        title_font.setWeight(QFont.Weight.Bold)
        painter.setFont(title_font)
        painter.setPen(QColor(pal["ink"]))
        painter.drawText(QRectF(card.left() + 24, card.top() + 152, card.width() - 48, 34),
                         Qt.AlignmentFlag.AlignCenter, self.title)
        if self.detail:
            detail_font = QFont(self.font())
            detail_font.setPixelSize(13)
            painter.setFont(detail_font)
            painter.setPen(QColor(pal["muted"]))
            painter.drawText(QRectF(card.left() + 32, card.top() + 194, card.width() - 64, 60),
                             Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                             self.detail)
