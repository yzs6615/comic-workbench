from bisect import bisect_right
from dataclasses import dataclass
import sqlite3

from PySide6.QtCore import QBuffer, QElapsedTimer, QIODevice, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter
from PySide6.QtWidgets import (
    QAbstractScrollArea, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QMenu, QPushButton, QVBoxLayout,
)

from canvas import ComicCanvas, _outline, render_page
from exports import _page_effects, _source_image
from lettering_fonts import qt_family, register_fonts
from storage import Project


_READ_ERRORS = (ValueError, OSError, sqlite3.Error)
_ZOOM = (50, 75, 100, 125, 150, 175, 200, 250, 300)
_CONTROLS = ("左右方向键翻页，Ctrl 加左右方向键切章。滚轮滚动或翻页，Ctrl 加滚轮缩放，"
             "放大后按 Shift 加左右方向键横移。Ctrl+0 恢复适合窗口。按住空格或鼠标查看原图，松开恢复。"
             "按回车选择本页对白。")
_HINT = "左右键翻页 · 滚轮滚动或翻页\n点气泡改对白 · 按住空格看原图"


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
    chapterRequested = Signal(int)
    linesRequested = Signal()
    zoomChanged = Signal(int)
    editRequested = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setStyleSheet("ReadingArea {border: 2px solid #343638;} ReadingArea:focus {border-color: #DD642E;}")
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setAccessibleName("漫画阅读区")
        self.setToolTip("点气泡改对白。" + _CONTROLS)
        self.setAccessibleDescription(_CONTROLS)
        self.zoom = 100
        self._turned = QElapsedTimer()
        self._turn_push = 0
        self._space = False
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
        fit_height = self.maximumViewportSize().height()
        content = width
        self.indices = (list(range(len(self.pages))) if self.mode == "continuous"
                        else [index] if self.pages else [])
        self.rects, self.tops = {}, []
        y = 0
        for i in self.indices:
            size = self.sizes[i]
            # A normal page fits on screen. Tall strips stay at reading width.
            w = width
            if self.mode == "paged" and size.height() <= 2 * size.width() and fit_height > 0:
                # Rounding up here can create a one-pixel scrollbar that eats the first page turn.
                w = min(w, max(1, int(fit_height * size.width() / size.height())))
            w = max(1, round(w * self.zoom / 100))
            content = max(content, w)
            h = max(1, round(w * size.height() / size.width()))
            self.rects[i] = QRectF(max(0, (width - w) / 2), y, w, h)
            self.tops.append(y)
            y += h + 10
        horizontal = self.horizontalScrollBar()
        horizontal.setPageStep(width)
        horizontal.setRange(0, content - width)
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

    def set_zoom(self, zoom, anchor=None):
        if not self.indices or zoom == self.zoom:
            return
        anchor = anchor if anchor is not None else self.viewport().rect().center()
        xbar, ybar = self.horizontalScrollBar(), self.verticalScrollBar()
        y = anchor.y() + ybar.value()
        index = self.indices[max(0, bisect_right(self.tops, y) - 1)]
        box = self.rects[index]
        x_ratio = (anchor.x() + xbar.value() - box.x()) / box.width()
        y_ratio = (y - box.y()) / box.height()
        self.zoom = zoom
        self._layout(*self.position())
        box = self.rects[index]
        xbar.setValue(round(box.x() + x_ratio * box.width() - anchor.x()))
        ybar.setValue(round(box.y() + y_ratio * box.height() - anchor.y()))
        self.zoomChanged.emit(zoom)

    def _zoom_step(self, delta, anchor=None):
        self.set_zoom(_ZOOM[max(0, min(len(_ZOOM) - 1, _ZOOM.index(self.zoom) + delta))], anchor)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if not self.indices or not delta:
            return super().wheelEvent(event)
        if event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            self._turn_push = 0
            self._zoom_step(1 if delta > 0 else -1, event.position())
            event.accept()
            return
        bar = self.verticalScrollBar()
        edge = bar.minimum() if delta > 0 else bar.maximum()
        if event.modifiers() or bar.value() != edge:
            self._turn_push = 0
            return super().wheelEvent(event)
        event.accept()
        if self._turned.isValid() and self._turned.elapsed() < ComicCanvas.TURN_PAUSE_MS:
            return
        if self._turn_push * delta < 0:
            self._turn_push = 0
        self._turn_push += delta
        threshold = ComicCanvas.TURN_PAST_END if bar.maximum() else ComicCanvas.TURN_NOTCH
        if abs(self._turn_push) >= threshold:
            self._turn_push = 0
            self._turned.start()
            self.stepRequested.emit(1 if delta < 0 else -1)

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
                rect = self.rects[index].translated(-self.horizontalScrollBar().value(), -top)
                if layer.error:
                    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, layer.error)
                else:
                    painter.drawImage(rect, layer.source if self.original or self._held or self._space else layer.translated)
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
        pos = event.position() + QPointF(self.horizontalScrollBar().value(), self.verticalScrollBar().value())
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
        key = event.key()
        mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if mods == Qt.KeyboardModifier.ShiftModifier and key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() + (80 if key == Qt.Key.Key_Right else -80))
        elif mods == Qt.KeyboardModifier.ControlModifier or (
                mods == (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
                and key == Qt.Key.Key_Plus):
            if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                self.chapterRequested.emit(-1 if key == Qt.Key.Key_Left else 1)
            elif key == Qt.Key.Key_0:
                self.set_zoom(100)
            elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus):
                self._zoom_step(-1 if key == Qt.Key.Key_Minus else 1)
            else:
                return super().keyPressEvent(event)
        elif not mods and key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            self.stepRequested.emit(-1 if key in (Qt.Key.Key_Left, Qt.Key.Key_PageUp) else 1)
        elif not mods and key == Qt.Key.Key_Space:
            self._space = True
            self.viewport().update()
        elif not mods and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.linesRequested.emit()
        else:
            return super().keyPressEvent(event)
        event.accept()

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space = False
            self.viewport().update()
            event.accept()
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self._space = False
        self._cancel_hold()
        super().focusOutEvent(event)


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
        self.chapter_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.chapter_box.setMinimumContentsLength(6)
        for chapter in self.chapters:
            self.chapter_box.addItem(chapter.title, chapter.id)
        self.mode_box = QComboBox()
        self.mode_box.setAccessibleName("阅读方式")
        self.mode_box.setToolTip("单页翻阅适合普通漫画，连续滚动适合长条漫画。")
        self.mode_box.addItem("单页翻阅", "paged")
        self.mode_box.addItem("连续滚动", "continuous")
        self.original = QCheckBox("看原图")
        self.original.setToolTip("勾选后一直看原图。只想临时对照，可在阅读区按住空格。")
        self.read_box = QCheckBox("本章已读")
        top.addWidget(self.chapter_box, 1)
        for widget in (self.mode_box, self.original, self.read_box):
            top.addWidget(widget)
        self.bookmark = QPushButton("加书签")
        self.bookmarks = QPushButton("本章书签")
        top.addWidget(self.bookmark)
        top.addWidget(self.bookmarks)
        layout.addWidget(top_bar)
        self.area = ReadingArea()
        layout.addWidget(self.area, 1)
        footer_bar = QFrame()
        footer_bar.setObjectName("readerFooterBar")
        for bar in (top_bar, footer_bar):
            bar.setStyleSheet("QPushButton:focus, QCheckBox:focus {border: 2px solid #D85621;}")
        self._footer = footer = QGridLayout(footer_bar)
        footer.setContentsMargins(12, 7, 12, 7)
        footer.setSpacing(8)
        self.back = QPushButton("上一页")
        self.next = QPushButton("下一页")
        self.return_button = QPushButton("返回书架")
        self.page_box = QComboBox()
        self.page_box.setAccessibleName("跳到页")
        self.zoom_box = QComboBox()
        self.zoom_box.setAccessibleName("阅读缩放")
        self.zoom_box.setToolTip("在阅读区按 Ctrl 加滚轮缩放，Ctrl+0 恢复适合窗口。")
        for zoom in _ZOOM:
            self.zoom_box.addItem("适合窗口" if zoom == 100 else f"{zoom}%", zoom)
        self.zoom_box.setCurrentIndex(self.zoom_box.findData(100))
        self.lines = QPushButton("本页对白")
        self.lines.setToolTip("在阅读区按回车，选择要查看或修改的对白。")
        self.status = QLabel()
        self.status.setToolTip(_CONTROLS)
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        for i, widget in enumerate((self.back, self.page_box, self.next, self.zoom_box, self.lines)):
            footer.addWidget(widget, 0, i)
        footer.setColumnStretch(5, 1)
        footer.addWidget(self.status, 0, 5)
        footer.addWidget(self.return_button, 0, 6)
        self._compact = False
        layout.addWidget(footer_bar)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self._save_timer = QTimer(self, singleShot=True, interval=220)
        self._save_timer.timeout.connect(self._save)
        self.chapter_box.currentIndexChanged.connect(self._chapter_changed)
        self.page_box.activated.connect(self._choose_page)
        self.zoom_box.activated.connect(self._choose_zoom)
        self.area.zoomChanged.connect(lambda zoom: self.zoom_box.setCurrentIndex(self.zoom_box.findData(zoom)))
        self.area.chapterRequested.connect(self.change_chapter)
        self.area.linesRequested.connect(self._lines_menu)
        self.lines.clicked.connect(self._lines_menu)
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
        self.chapter_box.setToolTip(f"{self.chapter_box.currentText()}\n自动记住阅读位置。在阅读区按 Ctrl + 左右方向键切换章节。")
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

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = event.size().width() < 805
        if self._compact != compact:
            self._compact = compact
            self._footer.removeWidget(self.status)
            if compact:
                self._footer.addWidget(self.status, 1, 0, 1, 7)
            else:
                self._footer.addWidget(self.status, 0, 5)
            if self.status.text() in (_HINT, _HINT.replace("\n", " · ")):
                self.status.setText(_HINT.replace("\n", " · ") if compact else _HINT)

    def _position_changed(self):
        index, _ = self.area.position()
        has_pages = bool(self.area.pages)
        self._set_index(self.page_box, index if has_pages else -1)
        self.bookmark.setEnabled(has_pages)
        self.bookmarks.setEnabled(has_pages)
        for widget in (self.page_box, self.zoom_box, self.original, self.mode_box, self.lines):
            widget.setEnabled(has_pages)
        chapter = self.chapter_box.currentIndex()
        prev_chapter = index == 0 and chapter > 0
        next_chapter = index + 1 >= len(self.area.pages) and chapter + 1 < len(self.chapters)
        self.back.setEnabled(index > 0 or prev_chapter)
        self.next.setEnabled(index + 1 < len(self.area.pages) or next_chapter)
        self.back.setText("上一章" if prev_chapter else "上一页")
        self.next.setText("下一章" if next_chapter else "下一页")
        self.back.setToolTip("前往上一章末页" if prev_chapter else "阅读区按左方向键或 Page Up")
        self.next.setToolTip("前往下一章首页" if next_chapter else "阅读区按右方向键或 Page Down")
        self.area.setAccessibleName(f"漫画阅读区，第 {index + 1} 页，共 {len(self.area.pages)} 页"
                                    if has_pages else self.area.message)
        hint = _HINT.replace("\n", " · ") if self._compact else _HINT
        self.status.setText(hint if has_pages else "请切换章节或返回书架。")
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
        self.area.setFocus()

    def _choose_page(self, index):
        self.area.go_to(index)
        self.area.setFocus()

    def _choose_zoom(self, index):
        self.area.set_zoom(self.zoom_box.itemData(index))
        self.area.setFocus()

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

    def change_chapter(self, delta):
        chapter = self.chapter_box.currentIndex() + delta
        if 0 <= chapter < len(self.chapters):
            self.chapter_box.setCurrentIndex(chapter)
            self.area.go_to(0 if delta > 0 else len(self.area.pages) - 1)
        else:
            self.status.setText("已经是第一章。" if delta < 0 else "已经是最后一章。")

    def step(self, delta):
        page = self.area.page_index + delta
        if 0 <= page < len(self.area.pages):
            self.area.go_to(page)
        else:
            self.change_chapter(delta)
        self.area.setFocus()

    def _lines_menu(self):
        if not self.area.pages:
            return
        page_id = self.area.pages[self.area.page_index].id
        try:
            bubbles = self.project.bubbles(page_id)
        except _READ_ERRORS as exc:
            self.status.setText(f"无法读取本页对白，请重新打开章节。{exc}")
            return
        if not bubbles:
            self.status.setText("本页没有对白，请先在编辑器中找对白。")
            return
        menu = QMenu()
        menu.setFont(self.font())
        menu.setAccessibleName("按阅读顺序选择对白")
        for number, bubble in enumerate(bubbles, 1):
            text = bubble.source if self.original.isChecked() else bubble.translation
            text = " ".join((text or bubble.source or bubble.translation or "空白对白").split())
            label = self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, self.width() // 2)
            action = menu.addAction(f"{number}   {label.replace('&', '&&')}")
            action.setData(bubble.id)
        menu.setActiveAction(menu.actions()[0])
        action = menu.exec(self.lines.mapToGlobal(self.lines.rect().topLeft()))
        if action:
            self._edit(page_id, action.data())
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
        if self.edit_bubble is None:
            self.status.setText("当前为只读模式，请用编辑器打开这一章修改对白。")
            return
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
