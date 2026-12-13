"""The chapter's pages beside the canvas: a thumbnail, the number and name, and how far each page has come.

Thumbnails are decoded off the window's thread, only for rows that are painted, and kept for the session.
Each row keeps its text ("3   003.png") so the list reads the same to code and to screen readers.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QRectF, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QListWidget, QStyle, QStyledItemDelegate

PAGE_ROLE = Qt.ItemDataRole.UserRole
NAME_ROLE = Qt.ItemDataRole.UserRole + 1
STATE_ROLE = Qt.ItemDataRole.UserRole + 2
ROW_HEIGHT = 78
THUMB = QSize(46, 64)

PALETTES = {
    "day": dict(ink="#2F241D", muted="#685548", faint="#725F50", selected="#FBE9DE", hover="#F6EFE6",
                accent="#B0360E", done="#08753A", doubt="#AE232A", rule="#EFE6DB", paper="#FFFFFF",
                frame="#E4D8CB"),
    "night": dict(ink="#F7ECEF", muted="#CEB9C4", faint="#BDA5B3", selected="#3A1530", hover="#241A20",
                  accent="#FF8ACA", done="#3DD68C", doubt="#FF6B6B", rule="#2A2026", paper="#1E171B",
                  frame="#3A2E35"),
}


def page_caption(state: dict | None) -> tuple[str, str, float, float]:
    """(caption, colour key, translated share, final share) for a page's progress."""
    if not state:
        return "", "faint", 0.0, 0.0
    scan_status = state.get("scan_status", "done" if state["scanned"] else "unscanned")
    if scan_status == "failed":
        return "识别失败", "doubt", 0.0, 0.0
    if scan_status == "scanning":
        return "识别中…", "accent", 0.0, 0.0
    regions = state["regions"]
    if not regions:
        if scan_status == "needs_rescan":
            return "待重识", "accent", 0.0, 0.0
        if scan_status == "cancelled":
            return "已中止", "muted", 0.0, 0.0
        return ("无对白" if state["scanned"] else "未找对白"), "faint", 0.0, 0.0
    translated, final = state["translated"] / regions, state["final"] / regions
    if state.get("doubts"):
        return f"{state['doubts']} 处原文疑点", "doubt", translated, final
    if state["final"] >= regions:
        return "已定稿", "done", 1.0, 1.0
    if state["translated"] >= regions:
        return f"待校对 {state['final']}/{regions}", "accent", translated, final
    return f"已译 {state['translated']}/{regions}", "muted", translated, final


class _Carrier(QObject):
    done = Signal(object, QImage)


class _Decode(QRunnable):
    def __init__(self, key, data: bytes, size: QSize, carrier: _Carrier):
        super().__init__()
        self.key, self.data, self.size, self.carrier = key, data, size, carrier
        self.setAutoDelete(True)

    def run(self):
        image = QImage.fromData(self.data)
        if not image.isNull():
            image = image.scaled(self.size, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        try:
            self.carrier.done.emit(self.key, image)
        except RuntimeError:        # the list went away while this page was decoding
            pass


class ThumbnailCache(QObject):
    """Small pictures of the pages, made on demand; read() gives a page's image bytes on this thread."""
    ready = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.read = None
        self.generation = 0
        self.images: dict[tuple, QPixmap] = {}
        self.waiting: list[tuple] = []
        self.pending: set[tuple] = set()
        self._retries: dict[tuple, int] = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.carrier = _Carrier(self)
        self.carrier.done.connect(self.arrived)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(0)
        self.timer.timeout.connect(self.read_some)

    def reset(self, read=None):
        """Forget every picture, e.g. for another project."""
        self.generation += 1
        self.read = read
        self.images.clear()
        self.waiting.clear()
        self.pending.clear()
        self._retries.clear()

    def get(self, page_id: int, version: int) -> QPixmap | None:
        key = (self.generation, page_id, version)
        if key in self.images:
            return self.images[key]
        if self.read is not None and key not in self.pending:
            self.pending.add(key)
            self.waiting.append(key)
            self.timer.start()
        return None

    def read_some(self):
        for _ in range(3):
            if not self.waiting:
                return
            key = self.waiting.pop(0)
            try:
                data = self.read(key[1])
            except KeyError:
                continue                # page was deleted; keep pending so we do not loop
            except Exception:
                # Transient SQLite lock or IO error: retry a few times instead of abandoning blank forever.
                self.pending.discard(key)
                count = self._retries.get(key, 0) + 1
                if count <= 3 and key[0] == self.generation:
                    self._retries[key] = count
                    self.pending.add(key)
                    self.waiting.append(key)
                    QTimer.singleShot(250, self, self.read_some)
                continue
            self._retries.pop(key, None)
            self.pool.start(_Decode(key, data, THUMB * 2, self.carrier))
        if self.waiting:
            self.timer.start()

    @Slot(object, QImage)
    def arrived(self, key, image):
        self.pending.discard(key)
        if key[0] != self.generation:
            return
        if not image.isNull():
            self.images[key] = QPixmap.fromImage(image)
        self.ready.emit()

    def shutdown(self):
        self.timer.stop()
        self.waiting.clear()
        self.pending.clear()
        self._retries.clear()
        self.pool.clear()
        self.pool.waitForDone()


class PageDelegate(QStyledItemDelegate):
    def __init__(self, owner: "PageList"):
        super().__init__(owner)
        self.owner = owner

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), ROW_HEIGHT)

    def paint(self, painter: QPainter, option, index):
        pal = PALETTES[self.owner.mode]
        rect = QRectF(option.rect)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        card = rect.adjusted(2, 2, -2, -2)
        if selected or hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal["selected"] if selected else pal["hover"]))
            painter.drawRoundedRect(card, 8, 8)
        if selected:
            painter.setBrush(QColor(pal["accent"]))
            painter.drawRoundedRect(QRectF(card.left(), card.top() + 14, 3, card.height() - 28), 1.5, 1.5)

        base = QFont(option.font)
        number_font = QFont(base)
        number_font.setPixelSize(12)
        number_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(number_font)
        painter.setPen(QColor(pal["accent"] if selected else pal["muted"]))
        painter.drawText(QRectF(card.left() + 4, card.top(), 24, card.height()),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, str(index.row() + 1))

        state = index.data(STATE_ROLE)
        thumb = QRectF(card.left() + 34, card.top() + (card.height() - THUMB.height()) / 2,
                       THUMB.width(), THUMB.height())
        frame = QPainterPath()
        frame.addRoundedRect(thumb, 4, 4)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(pal["paper"]))
        painter.drawPath(frame)
        pixmap = (self.owner.thumbnails.get(index.data(PAGE_ROLE), state["version"])
                  if state and index.data(PAGE_ROLE) is not None else None)
        if pixmap is not None and not pixmap.isNull():
            size = pixmap.size().scaled(thumb.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
            target = QRectF(thumb.center().x() - size.width() / 2, thumb.center().y() - size.height() / 2,
                            size.width(), size.height())
            painter.save()
            painter.setClipPath(frame)
            painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))
            painter.restore()
        painter.setPen(QColor(pal["accent"] if selected else pal["frame"]))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(thumb.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)

        left = thumb.right() + 11
        width = card.right() - 10 - left
        name_font = QFont(base)
        name_font.setPixelSize(13)
        if selected:
            name_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(name_font)
        painter.setPen(QColor(pal["ink"]))
        name = index.data(NAME_ROLE) or index.data(Qt.ItemDataRole.DisplayRole) or ""
        painter.drawText(QRectF(left, card.top() + 13, width, 20), Qt.AlignmentFlag.AlignVCenter,
                         QFontMetrics(name_font).elidedText(name, Qt.TextElideMode.ElideMiddle, int(width)))

        caption, colour, translated, final = page_caption(state)
        if caption:
            caption_font = QFont(base)
            caption_font.setPixelSize(12)
            painter.setFont(caption_font)
            painter.setPen(QColor(pal[colour]))
            text = ("✓ " + caption) if colour == "done" else caption
            painter.drawText(QRectF(left, card.top() + 34, width, 16), Qt.AlignmentFlag.AlignVCenter,
                             QFontMetrics(caption_font).elidedText(text, Qt.TextElideMode.ElideRight, int(width)))
        if state and state["regions"]:
            bar = QRectF(left, card.top() + 55, max(0.0, width), 3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal["rule"]))
            painter.drawRoundedRect(bar, 1.5, 1.5)
            if translated > final:
                soft = QColor(pal["accent"])
                soft.setAlpha(90)
                painter.setBrush(soft)
                painter.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * translated, 3), 1.5, 1.5)
            if final:
                painter.setBrush(QColor(pal["done"]))
                painter.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * final, 3), 1.5, 1.5)
        painter.restore()


class PageList(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = "day"
        self.setObjectName("pagesList")
        self.thumbnails = ThumbnailCache(self)
        self.thumbnails.ready.connect(self.viewport().update)
        self.setItemDelegate(PageDelegate(self))
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setUniformItemSizes(True)

    def set_theme(self, mode: str):
        self.mode = "night" if mode == "night" else "day"
        self.viewport().update()

    def keyPressEvent(self, event):
        if (event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right)
                and event.modifiers() == Qt.KeyboardModifier.NoModifier):
            row = self.currentRow() + (1 if event.key() == Qt.Key.Key_Right else -1)
            if 0 <= row < self.count():
                self.setCurrentRow(row)
            event.accept()
            return
        super().keyPressEvent(event)

    def set_states(self, overview: dict[int, dict]):
        """Show each page's progress from Project.page_overview()."""
        for row in range(self.count()):
            item = self.item(row)
            state = overview.get(item.data(PAGE_ROLE))
            if item.data(STATE_ROLE) != state:
                item.setData(STATE_ROLE, state)
                caption = page_caption(state)[0]
                item.setData(Qt.ItemDataRole.AccessibleTextRole, f"第 {row + 1} 页，{item.data(NAME_ROLE)}，{caption}")
