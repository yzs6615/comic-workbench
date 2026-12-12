from bisect import bisect_right
from dataclasses import dataclass
import sqlite3

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter
from PySide6.QtWidgets import (
    QAbstractScrollArea, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel,
    QMenu, QPushButton, QVBoxLayout,
)

from canvas import _outline, render_page
from exports import _page_effects, _source_image
from lettering_fonts import qt_family, register_fonts
from storage import Project


_READ_ERRORS = (ValueError, OSError, sqlite3.Error)


@dataclass
class _PageLayer:
    source: QImage
    translated: QImage
    regions: list
    error: str = ""


def _sizes(project, pages):
    sizes = []
    for page in pages:
        data = QBuffer()
        data.setData(project.image_bytes(page.id))
        data.open(QIODevice.OpenModeFlag.ReadOnly)
        size = QImageReader(data).size()
        sizes.append(size if size.isValid() else QSize(600, 800))
    return sizes


class ReadingArea(QAbstractScrollArea):
    moved = Signal()
    stepRequested = Signal(int)
    editRequested = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setAccessibleName("漫画阅读区")
        self.setToolTip("点气泡修改对白，按住页面查看原图")
        self.project = None
        self.pages = []
        self.sizes = []
        self.mode = "paged"
        self.layers = {}
        self.rects = {}
        self.indices = []
        self.tops = []
        self.page_index = 0
        self.original = False
        self.message = ""
        self._hold = QTimer(self, singleShot=True, interval=350)
        self._hold.timeout.connect(self._show_original)
        self._held = False
        self._press = None
        self.verticalScrollBar().valueChanged.connect(self._scrolled)

    def set_chapter(self, project, pages, sizes, mode, page_id, offset, message=""):
        self._cancel_hold()
        self.project, self.pages, self.sizes = project, pages, sizes
        self.mode, self.message = mode, message
        self.layers.clear()
        self.page_index = next((i for i, p in enumerate(pages) if p.id == page_id), 0)
        self._layout(self.page_index, offset)

    def position(self):
        if not self.indices:
            return 0, 0.0
        top = self.verticalScrollBar().value()
        index = self.indices[max(0, bisect_right(self.tops, top) - 1)]
        box = self.rects[index]
        return index, max(0., min(1., (top - box.top()) / box.height()))

    def _layout(self, index, offset):
        width = max(1, self.viewport().width())
        height = self.viewport().height()
        self.indices = (list(range(len(self.pages))) if self.mode == "continuous"
                        else [index] if self.pages else [])
        self.rects, self.tops = {}, []
        y = 0
        for i in self.indices:
            size = self.sizes[i]
            # A normal page fits on screen. Tall strips stay at reading width.
            w = width
            if self.mode == "paged" and size.height() <= 2 * size.width() and height > 0:
                w = min(w, max(1, round(height * size.width() / size.height())))
            h = max(1, round(w * size.height() / size.width()))
            self.rects[i] = QRectF((width - w) / 2, y, w, h)
            self.tops.append(y)
            y += h + 10
        bar = self.verticalScrollBar()
        blocked = bar.blockSignals(True)
        bar.setPageStep(max(1, height))
        bar.setSingleStep(48)
        bar.setRange(0, max(0, y - 10 - height, self.tops[-1] if self.tops else 0))
        if self.indices:
            rect = self.rects[index]
            bar.setValue(round(rect.top() + offset * rect.height()))
        else:
            bar.setValue(0)
        bar.blockSignals(blocked)
        self._scrolled()

    def go_to(self, index, offset=0.):
        if 0 <= index < len(self.pages):
            self._cancel_hold()
            self._layout(index, offset)

    def resizeEvent(self, event):
        index, offset = self.position()
        super().resizeEvent(event)
        self._layout(index, offset)

    def _scrolled(self):
        self.page_index = self.position()[0]
        self.viewport().update()
        self.moved.emit()

    def _load(self, index):
        if index not in self.layers:
            page_id = self.pages[index].id
            try:
                with self.project.transaction():
                    source = _source_image(self.project, page_id)
                    bubbles = self.project.bubbles(page_id)
                    translated = render_page(source, bubbles, _page_effects(self.project, page_id))
                self.layers[index] = _PageLayer(source, translated, [(b.id, _outline(b.points)) for b in bubbles])
            except _READ_ERRORS as exc:
                self.layers[index] = _PageLayer(QImage(), QImage(), [], str(exc))
        return self.layers[index]

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        try:
            painter.fillRect(self.viewport().rect(), QColor("#343638"))
            painter.setPen(QColor("white"))
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            if not self.indices:
                painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter,
                                 self.message or "这一章还没有页面。")
                return
            top = self.verticalScrollBar().value()
            first = max(0, bisect_right(self.tops, top) - 1)
            end = bisect_right(self.tops, top + self.viewport().height())
            visible = self.indices[first:end]
            for index in self.layers.keys() - set(visible):
                del self.layers[index]
            for index in visible:
                layer = self._load(index)
                rect = self.rects[index].translated(0, -top)
                if layer.error:
                    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, layer.error)
                else:
                    painter.drawImage(rect, layer.source if self.original or self._held else layer.translated)
        finally:
            painter.end()

    def _show_original(self):
        self._held = True
        self.viewport().update()

    def _cancel_hold(self):
        self._press = None
        self._held = False
        self._hold.stop()
        self.viewport().update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position()
            self._hold.start()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._press is None or event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        click = not self._held and (event.position() - self._press).manhattanLength() < 8
        self._cancel_hold()
        if not click or not self.indices:
            return
        pos = event.position() + QPointF(0, self.verticalScrollBar().value())
        index = self.indices[max(0, bisect_right(self.tops, pos.y()) - 1)]
        rect = self.rects[index]
        if not rect.contains(pos):
            return
        layer = self._load(index)
        point = QPointF((pos.x() - rect.x()) * layer.source.width() / rect.width(),
                        (pos.y() - rect.y()) * layer.source.height() / rect.height())
        for ident, path in reversed(layer.regions):
            if path.contains(point):
                self.editRequested.emit(self.pages[index].id, ident)
                break

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.stepRequested.emit(-1 if event.key() == Qt.Key.Key_Left else 1)
        else:
            super().keyPressEvent(event)


class ReaderDialog(QDialog):
    def __init__(self, library, book_id, edit_bubble, parent=None, *, chapter_id=None):
        super().__init__(parent)
        register_fonts()
        font = self.font()
        font.setFamilies(list(dict.fromkeys([qt_family("Noto Sans CJK SC"), *font.families()])))
        self.setFont(font)
        self.library, self.edit_bubble = library, edit_bubble
        self.chapters = library.chapters(book_id)
        self.chapter = self.project = None
        self._saved = None
        self._initial_position = None
        self.resize(1024, 760)
        self.setWindowTitle("阅读 · " + next((b.title for b in library.books() if b.id == book_id), "作品"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        top_bar = QFrame()
        top_bar.setObjectName("readerTopBar")
        top = QHBoxLayout(top_bar)
        top.setContentsMargins(12, 7, 12, 7)
        top.setSpacing(10)
        self.chapter_box = QComboBox()
        self.chapter_box.setAccessibleName("章节目录")
        for chapter in self.chapters:
            self.chapter_box.addItem(chapter.title, chapter.id)
        self.mode_box = QComboBox()
        self.mode_box.addItem("单页翻阅", "paged")
        self.mode_box.addItem("连续滚动", "continuous")
        self.original = QCheckBox("看原图")
        self.read_box = QCheckBox("本章已读")
        for widget in (self.chapter_box, self.mode_box, self.original, self.read_box):
            top.addWidget(widget)
        top.addStretch()
        self.bookmark = QPushButton("加书签")
        self.bookmarks = QPushButton("本章书签")
        top.addWidget(self.bookmark)
        top.addWidget(self.bookmarks)
        layout.addWidget(top_bar)
        self.area = ReadingArea()
        layout.addWidget(self.area, 1)
        footer_bar = QFrame()
        footer_bar.setObjectName("readerFooterBar")
        footer = QHBoxLayout(footer_bar)
        footer.setContentsMargins(12, 7, 12, 7)
        footer.setSpacing(8)
        self.back = QPushButton("上一页")
        self.next = QPushButton("下一页")
        self.return_button = QPushButton("返回书架")
        self.page_box = QComboBox()
        self.page_box.setAccessibleName("跳到页")
        self.status = QLabel()
        footer.addWidget(self.back)
        footer.addWidget(self.page_box)
        footer.addWidget(self.next)
        footer.addStretch()
        footer.addWidget(self.status)
        footer.addWidget(self.return_button)
        layout.addWidget(footer_bar)
        self._save_timer = QTimer(self, singleShot=True, interval=220)
        self._save_timer.timeout.connect(self._save)
        self.chapter_box.currentIndexChanged.connect(self._chapter_changed)
        self.page_box.activated.connect(self.area.go_to)
        self.mode_box.activated.connect(self._switch_mode)
        self.original.toggled.connect(self._original)
        self.read_box.clicked.connect(self._mark_read)
        self.bookmark.clicked.connect(self._add_bookmark)
        self.bookmarks.clicked.connect(self._bookmark_menu)
        self.back.clicked.connect(lambda: self.step(-1))
        self.next.clicked.connect(lambda: self.step(1))
        self.return_button.clicked.connect(self.accept)
        self.area.stepRequested.connect(self.step)
        self.area.editRequested.connect(self._edit)
        self.area.moved.connect(self._position_changed)
        self.finished.connect(self._finish)
        progress = library.progress(book_id)
        start = chapter_id if chapter_id is not None else (progress.chapter_id if progress else None)
        idx = max(self.chapter_box.findData(start), 0) if self.chapters else -1
        self._set_index(self.chapter_box, idx)
        self._chapter_changed(idx)

    @staticmethod
    def _set_index(box, index):
        blocked = box.blockSignals(True)
        box.setCurrentIndex(index)
        box.blockSignals(blocked)

    def _chapter_changed(self, index, *, anchor=None):
        self._save()
        self._save_timer.stop()
        if self.project:
            self.project.close()
        self.project = None
        self._saved = None
        self.chapter = self.chapters[index] if index >= 0 else None
        pages, sizes, message = [], [], "这部作品尚未添加章节。"
        progress = None
        if self.chapter:
            progress = self.library.chapter_progress(self.chapter.id)
            self.read_box.setChecked(self.library.get_chapter(self.chapter.id).is_read)
            try:
                self.project = Project.open(self.chapter.path, readonly=True)
                pages = self.project.pages()
                sizes = _sizes(self.project, pages)
                message = "这一章还没有页面。"
            except _READ_ERRORS as exc:
                if self.project:
                    self.project.close()
                self.project, pages, sizes = None, [], []
                message = f"无法打开本章，请在书架核对工程路径。\n{exc}"
        if anchor is None:
            anchor = ((progress.page_id, progress.offset, progress.mode) if progress
                      else (None, 0., self.mode_box.currentData()))
        page_id, offset, mode = anchor
        self._set_index(self.mode_box, self.mode_box.findData(mode))
        self.page_box.clear()
        for number, page in enumerate(pages, 1):
            self.page_box.addItem(f"{number} / {len(pages)}", page.id)
        self.area.set_chapter(self.project, pages, sizes, mode, page_id, offset, message)
        if not self.isVisible() and pages:
            self._initial_position = (self.area.page_index, offset)
        self.read_box.setEnabled(self.chapter is not None)
        self.area.setFocus()

    def showEvent(self, event):
        super().showEvent(event)
        if self._initial_position is not None:
            self.area.go_to(*self._initial_position)
            self._initial_position = None

    def _position_changed(self):
        index, _ = self.area.position()
        has_pages = bool(self.area.pages)
        self._set_index(self.page_box, index if has_pages else -1)
        self.bookmark.setEnabled(has_pages)
        self.bookmarks.setEnabled(has_pages)
        self.back.setEnabled(has_pages and (index > 0 or self.chapter_box.currentIndex() > 0))
        self.next.setEnabled(has_pages and (index + 1 < len(self.area.pages)
                                             or self.chapter_box.currentIndex() + 1 < len(self.chapters)))
        self.status.setText("点气泡改对白 · 按住页面看原图" if has_pages else "")
        if has_pages:
            self._save_timer.start()

    def _save(self):
        if self.chapter and self.area.pages:
            i, offset = self.area.position()
            data = (self.chapter.id, self.area.pages[i].id, offset, self.area.mode)
            if data != self._saved:
                try:
                    self.library.save_progress(*data)
                    self._saved = data
                except _READ_ERRORS as exc:
                    self.status.setText(f"进度未保存：{exc}")

    def _switch_mode(self, _index):
        page, offset = self.area.position()
        self.area.mode = self.mode_box.currentData()
        self.area.go_to(page, offset)

    def _original(self, enabled):
        self.area.original = enabled
        self.area.viewport().update()

    def _mark_read(self, checked):
        if self.chapter:
            try:
                self.library.set_read(self.chapter.id, checked)
            except _READ_ERRORS as exc:
                self.read_box.setChecked(not checked)
                self.status.setText(str(exc))

    def step(self, delta):
        page = self.area.page_index + delta
        if 0 <= page < len(self.area.pages):
            self.area.go_to(page)
        else:
            chapter = self.chapter_box.currentIndex() + delta
            if 0 <= chapter < len(self.chapters):
                self.chapter_box.setCurrentIndex(chapter)
                self.area.go_to(0 if delta > 0 else len(self.area.pages) - 1)
        self.area.setFocus()

    def _add_bookmark(self):
        if not self.area.pages:
            return
        i, offset = self.area.position()
        try:
            self.library.add_bookmark(self.chapter.id, self.area.pages[i].id, offset)
            self.status.setText(f"已收藏第 {i + 1} 页的当前位置")
        except _READ_ERRORS as exc:
            self.status.setText(str(exc))

    def _bookmark_menu(self):
        menu = QMenu()
        menu.setFont(self.font())
        pages = {p.id: i for i, p in enumerate(self.area.pages)}
        marks = self.library.bookmarks(self.chapter.id)
        for mark in marks:
            if mark.page_id in pages:
                i = pages[mark.page_id]
                label = f"第 {i + 1} 页 · {mark.offset:.0%}"
                menu.addAction(label, lambda checked=False, i=i, y=mark.offset: self._go_bookmark(i, y))
        if marks:
            remove = menu.addMenu("移除书签")
            for mark in marks:
                i = pages.get(mark.page_id)
                title = f"第 {i + 1} 页" if i is not None else "已移除的页面"
                remove.addAction(f"{title} · {mark.offset:.0%}",
                                 lambda checked=False, ident=mark.id: self.library.remove_bookmark(ident))
        else:
            menu.addAction("本章还没有书签").setEnabled(False)
        menu.exec(self.bookmarks.mapToGlobal(self.bookmarks.rect().bottomLeft()))

    def _go_bookmark(self, index, offset):
        if offset > 0 and self.area.mode == "paged":
            self._set_index(self.mode_box, self.mode_box.findData("continuous"))
            self.area.mode = "continuous"
        self.area.go_to(index, offset)

    def _edit(self, page_id, bubble_id):
        self._save()
        index, offset = self.area.position()
        anchor = (self.area.pages[index].id, offset, self.area.mode)
        try:
            changed = self.edit_bubble(self.chapter.path, page_id, bubble_id, self)
        except _READ_ERRORS as exc:
            self.status.setText(str(exc))
            return
        if changed is not False:
            self._chapter_changed(self.chapter_box.currentIndex(), anchor=anchor)
        self.area.setFocus()

    def _finish(self):
        self._save_timer.stop()
        self._save()
        self.area.set_chapter(None, [], [], self.area.mode, None, 0.)
        if self.project:
            self.project.close()
            self.project = None
