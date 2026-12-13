"""The page's dialogue as a list beside the canvas: each row its state, number, source and translation.

It answers to the few QComboBox calls the window used before (row 0 is a hidden "none chosen" row),
so choosing a row and choosing on the canvas stay one and the same.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate

ID_ROLE = Qt.ItemDataRole.UserRole
COLOR_ROLE = Qt.ItemDataRole.UserRole + 1
SOURCE_ROLE = Qt.ItemDataRole.UserRole + 2
TRANSLATION_ROLE = Qt.ItemDataRole.UserRole + 3
MARK_ROLE = Qt.ItemDataRole.UserRole + 4
ROW_HEIGHT = 64

PALETTES = {
    "day": dict(ink="#2F241D", muted="#685548", faint="#725F50", selected="#FBE9DE", hover="#F6EFE6",
                accent="#B0360E", doubt="#AE232A", rule="#EFE6DB"),
    "night": dict(ink="#F7ECEF", muted="#CEB9C4", faint="#BDA5B3", selected="#3A1530", hover="#241A20",
                  accent="#FF8ACA", doubt="#FF6B6B", rule="#2A2026"),
}


class RegionDelegate(QStyledItemDelegate):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), ROW_HEIGHT if index.data(ID_ROLE) is not None else 0)

    def paint(self, painter: QPainter, option, index):
        if index.data(ID_ROLE) is None:
            return
        pal = PALETTES[self.owner.mode]
        rect = QRectF(option.rect)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        card = rect.adjusted(2, 2, -2, -2)
        if selected or hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal["selected"] if selected else pal["hover"]))
            painter.drawRoundedRect(card, 8, 8)
        if selected:
            painter.setBrush(QColor(pal["accent"]))
            painter.drawRoundedRect(QRectF(card.left(), card.top() + 10, 3, card.height() - 20), 1.5, 1.5)
        color = index.data(COLOR_ROLE)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color) if color else QColor(pal["faint"]))
        painter.drawEllipse(QRectF(card.left() + 12, card.top() + 12, 9, 9))

        left = card.left() + 30
        width = card.right() - 10 - left
        base = QFont(option.font)
        title_font = QFont(base)
        title_font.setPixelSize(12)
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor(pal["muted"]))
        title = index.data(Qt.ItemDataRole.DisplayRole) or ""
        number = title.split(" · ")[0]
        painter.drawText(QRectF(left, card.top() + 6, width, 18), Qt.AlignmentFlag.AlignVCenter, number)
        mark = index.data(MARK_ROLE) or ""
        if mark:
            offset = QFontMetrics(title_font).horizontalAdvance(number) + 8
            painter.setPen(QColor(pal["doubt"] if mark == "原文疑点" else pal["faint"]))
            painter.drawText(QRectF(left + offset, card.top() + 6, width - offset, 18),
                             Qt.AlignmentFlag.AlignVCenter, mark)

        text_font = QFont(base)
        text_font.setPixelSize(13)
        metrics = QFontMetrics(text_font)
        painter.setFont(text_font)
        source = " ".join((index.data(SOURCE_ROLE) or "").split())
        painter.setPen(QColor(pal["ink"] if source else pal["faint"]))
        painter.drawText(QRectF(left, card.top() + 23, width, 18), Qt.AlignmentFlag.AlignVCenter,
                         metrics.elidedText(source or "（还没有原文）", Qt.TextElideMode.ElideRight, int(width)))
        translation = " ".join((index.data(TRANSLATION_ROLE) or "").split())
        painter.setPen(QColor(pal["muted"] if translation else pal["faint"]))
        painter.drawText(QRectF(left, card.top() + 41, width, 18), Qt.AlignmentFlag.AlignVCenter,
                         metrics.elidedText(translation or "未翻译", Qt.TextElideMode.ElideRight, int(width)))
        painter.restore()


class RegionList(QListWidget):
    currentIndexChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = "day"
        self.empty_text = "这一页还没有对白"
        self.setObjectName("regionList")
        self.setItemDelegate(RegionDelegate(self))
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.currentRowChanged.connect(self.currentIndexChanged)

    def set_theme(self, mode: str):
        self.mode = "night" if mode == "night" else "day"
        self.viewport().update()

    # -- filling

    def refill(self, placeholder: str):
        self.clear()
        item = QListWidgetItem(placeholder)
        item.setData(ID_ROLE, None)
        self.addItem(item)
        self.setRowHidden(0, True)

    def add_region(self, label: str, region_id: int, color: QColor | None, source: str, translation: str,
                   mark: str = ""):
        item = QListWidgetItem(label)
        item.setData(ID_ROLE, region_id)
        item.setData(COLOR_ROLE, QColor(color) if color is not None else None)
        item.setData(SOURCE_ROLE, source)
        item.setData(TRANSLATION_ROLE, translation)
        item.setData(MARK_ROLE, mark)
        self._describe(item)
        item.setToolTip(f"{source}\n{translation}".strip())
        self.addItem(item)

    @staticmethod
    def _describe(item):
        source = item.data(SOURCE_ROLE) or "未填写"
        translation = item.data(TRANSLATION_ROLE) or "未翻译"
        item.setData(Qt.ItemDataRole.AccessibleTextRole,
                     f"{item.text()}，原文 {source}，译文 {translation}")

    def update_region(self, region_id: int, *, source: str | None = None, translation: str | None = None,
                      color: QColor | None = None):
        row = self.findData(region_id)
        if row < 0:
            return
        item = self.item(row)
        if source is not None:
            item.setData(SOURCE_ROLE, source)
        if translation is not None:
            item.setData(TRANSLATION_ROLE, translation)
        if color is not None:
            item.setData(COLOR_ROLE, QColor(color))
        self._describe(item)
        item.setToolTip(f"{item.data(SOURCE_ROLE) or ''}\n{item.data(TRANSLATION_ROLE) or ''}".strip())

    # -- the QComboBox calls the window makes

    def itemText(self, index: int) -> str:
        item = self.item(index)
        return item.text() if item else ""

    def itemData(self, index: int):
        item = self.item(index)
        return item.data(ID_ROLE) if item else None

    def findData(self, data) -> int:
        for row in range(self.count()):
            if self.item(row).data(ID_ROLE) == data:
                return row
        return -1

    def currentIndex(self) -> int:
        return self.currentRow()

    def setCurrentIndex(self, index: int):
        self.setCurrentRow(index)
        if index > 0 and self.item(index):
            self.scrollToItem(self.item(index))

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.count() <= 1:
            painter = QPainter(self.viewport())
            painter.setPen(QColor(PALETTES[self.mode]["faint"]))
            painter.drawText(self.viewport().rect().adjusted(12, 12, -12, -12),
                             Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, self.empty_text)
