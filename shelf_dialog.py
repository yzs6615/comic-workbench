"""Organize chapter projects and choose where to enter the reader."""

from functools import cmp_to_key, wraps
from pathlib import Path
import sqlite3

from PySide6.QtCore import QCollator, QLocale, Qt, Slot
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QListWidget,
    QListWidgetItem, QMenu, QMessageBox, QPushButton, QSplitter, QToolButton,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)


PROJECT_FILTER = "漫画章节工程 (*.comicproj)"
ID_ROLE = Qt.ItemDataRole.UserRole


def shelf_action(method):
    """Connect a bound Qt slot so the signal does not keep its dialog alive."""
    @Slot()
    @wraps(method)
    def execute(self):
        try:
            method(self)
        except (OSError, ValueError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "作品书架", str(exc))
    return execute


class ShelfDialog(QDialog):
    def __init__(self, library, parent=None, *, current_project=None):
        super().__init__(parent)
        self.library = library
        self.current_project = Path(current_project) if current_project else None
        self.selection = None
        self.setWindowTitle("作品书架")
        self.resize(800, 490)
        self.chapters = {}
        self.progress = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        split = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(split, 1)
        left, right = QWidget(), QWidget()
        split.addWidget(left)
        split.addWidget(right)
        split.setChildrenCollapsible(False)
        split.setStretchFactor(1, 2)
        works = QVBoxLayout(left)
        works.setContentsMargins(0, 0, 6, 0)
        works.setSpacing(8)
        books_lbl = QLabel("作品")
        books_lbl.setObjectName("paneTitle")
        works.addWidget(books_lbl)
        self.books_list = QListWidget()
        self.books_list.setAccessibleName("作品列表")
        works.addWidget(self.books_list, 1)
        book_buttons = QHBoxLayout()
        book_buttons.setSpacing(8)
        works.addLayout(book_buttons)
        self.new_book = self.button("新建作品…", self.create_book, book_buttons)
        self.remove_book_button = self.button("移出作品…", self.remove_book, book_buttons)
        self.remove_book_button.setProperty("danger", True)

        contents = QVBoxLayout(right)
        contents.setContentsMargins(6, 0, 0, 0)
        contents.setSpacing(8)
        self.chapter_title = QLabel("章节")
        self.chapter_title.setObjectName("paneTitle")
        self.chapter_title.setTextFormat(Qt.TextFormat.PlainText)
        contents.addWidget(self.chapter_title)
        self.chapter_list = QTreeWidget()
        self.chapter_list.setAccessibleName("章节目录")
        self.chapter_list.setHeaderLabels(["章节", "阅读标记"])
        self.chapter_list.setRootIsDecorated(False)
        self.chapter_list.setAlternatingRowColors(True)
        self.chapter_list.header().setStretchLastSection(False)
        self.chapter_list.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.chapter_list.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        contents.addWidget(self.chapter_list, 1)
        chapter_buttons = QHBoxLayout()
        contents.addLayout(chapter_buttons)
        self.add_button = self.button("加入章节…", self.browse_chapters, chapter_buttons)
        self.current_button = self.button("加入当前工程", self.add_current, chapter_buttons)
        self.current_button.setVisible(self.current_project is not None)
        self.manage = QToolButton()
        self.manage.setText("管理章节")
        self.manage.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.manage)
        self.move_up = self.action(menu, "上移一章", self.move_chapter_up)
        self.move_down = self.action(menu, "下移一章", self.move_chapter_down)
        self.mark = self.action(menu, "标记为已读", self.toggle_read)
        menu.addSeparator()
        self.action(menu, "重新定位工程…", self.relink)
        self.action(menu, "移出本章…", self.remove_chapter)
        self.manage.setMenu(menu)
        chapter_buttons.addWidget(self.manage)
        chapter_buttons.addStretch()

        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        footer = QHBoxLayout()
        layout.addLayout(footer)
        footer.addStretch()
        self.button("关闭", self.reject, footer)
        self.read_selected = self.button("阅读所选章", self.read_chapter, footer)
        self.resume = self.button("继续阅读", self.resume_book, footer)
        self.resume.setProperty("primary", True)
        self.books_list.currentItemChanged.connect(self.book_changed)
        self.chapter_list.currentItemChanged.connect(self.sync_controls)
        self.chapter_list.itemActivated.connect(self.read_chapter)
        self.refresh_books()

    def button(self, label, callback, layout):
        button = QPushButton(label)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def action(self, menu, label, callback):
        action = menu.addAction(label)
        action.triggered.connect(callback)
        return action

    @shelf_action
    def book_changed(self):
        self.refresh_chapters()

    @shelf_action
    def read_chapter(self):
        self.open_reader(False)

    @shelf_action
    def resume_book(self):
        self.open_reader(True)

    def book_id(self):
        item = self.books_list.currentItem()
        return item.data(ID_ROLE) if item else None

    def current_chapter(self):
        item = self.chapter_list.currentItem()
        return self.chapters.get(item.data(0, ID_ROLE)) if item else None

    def refresh(self):
        self.selection = None
        self.refresh_books(self.book_id())

    def refresh_books(self, select=None):
        books = self.library.books()
        self.books_list.blockSignals(True)
        self.books_list.clear()
        row = 0
        for index, book in enumerate(books):
            item = QListWidgetItem(book.title, self.books_list)
            item.setData(ID_ROLE, book.id)
            if book.id == select:
                row = index
        self.books_list.setCurrentRow(row if books else -1)
        self.books_list.blockSignals(False)
        self.refresh_chapters()

    def refresh_chapters(self, select=None):
        book_id = self.book_id()
        self.progress = self.library.progress(book_id) if book_id is not None else None
        chapters = self.library.chapters(book_id) if book_id is not None else []
        self.chapters = {chapter.id: chapter for chapter in chapters}
        if select is None and self.progress:
            select = self.progress.chapter_id
        self.chapter_list.blockSignals(True)
        self.chapter_list.clear()
        chosen = None
        for chapter in chapters:
            state = "已读" if chapter.is_read else "未读"
            item = QTreeWidgetItem([chapter.title, state if chapter.path.is_file() else "文件待定位"])
            item.setData(0, ID_ROLE, chapter.id)
            item.setToolTip(0, str(chapter.path))
            self.chapter_list.addTopLevelItem(item)
            if chapter.id == select:
                chosen = item
        self.chapter_list.setCurrentItem(chosen or self.chapter_list.topLevelItem(0))
        self.chapter_list.blockSignals(False)
        name = self.books_list.currentItem()
        self.chapter_title.setText(f"{name.text()} · {len(chapters)} 章" if name else "章节")
        self.sync_controls()

    def sync_controls(self):
        book = self.book_id()
        chapter = self.current_chapter()
        row = self.chapter_list.indexOfTopLevelItem(self.chapter_list.currentItem())
        self.remove_book_button.setEnabled(book is not None)
        self.add_button.setEnabled(book is not None)
        self.current_button.setEnabled(book is not None)
        self.manage.setEnabled(chapter is not None)
        self.read_selected.setEnabled(chapter is not None)
        self.resume.setEnabled(bool(self.chapters))
        self.move_up.setEnabled(row > 0)
        self.move_down.setEnabled(0 <= row < len(self.chapters) - 1)
        self.mark.setText("标记为未读" if chapter and chapter.is_read else "标记为已读")
        self.resume.setText("继续阅读" if self.progress else "从第一章阅读")
        if chapter and not chapter.path.is_file():
            message = f"找不到工程：{chapter.path}。可在「管理章节」重新定位。"
        elif self.progress and self.progress.chapter_id in self.chapters:
            message = f"上次读到《{self.chapters[self.progress.chapter_id].title}》"
        elif not self.chapters:
            message = "加入已有的章节工程，即可开始阅读。" if book else "新建作品后，可把已有的章节工程加入书架。"
        else:
            message = ""
        self.status.setText(message)

    @shelf_action
    def create_book(self):
        title, ok = QInputDialog.getText(self, "新建作品", "作品名称")
        if ok:
            self.refresh_books(self.library.create_book(title).id)

    @shelf_action
    def remove_book(self):
        title = self.books_list.currentItem().text()
        if QMessageBox.question(self, "移出作品", f"从书架移出《{title}》及其进度和书签？磁盘中的章节工程将保留。",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.library.remove_book(self.book_id())
            self.refresh_books()

    @shelf_action
    def browse_chapters(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "加入章节工程", "", PROJECT_FILTER)
        if paths:
            collator = QCollator(QLocale("zh_CN"))
            collator.setNumericMode(True)
            paths = sorted(paths, key=cmp_to_key(lambda a, b: collator.compare(Path(a).name, Path(b).name)))
            joined = self.library.add_chapters(self.book_id(), paths)
            self.refresh_chapters(joined[0].id)

    @shelf_action
    def add_current(self):
        chapter = self.library.add_chapter(self.book_id(), self.current_project)
        self.refresh_chapters(chapter.id)

    @shelf_action
    def move_chapter_up(self):
        self.reorder(-1)

    @shelf_action
    def move_chapter_down(self):
        self.reorder(1)

    def reorder(self, offset):
        chapter = self.current_chapter()
        self.library.move_chapter(chapter.id, offset)
        self.refresh_chapters(chapter.id)

    @shelf_action
    def toggle_read(self):
        chapter = self.current_chapter()
        self.library.set_read(chapter.id, not chapter.is_read)
        self.refresh_chapters(chapter.id)

    @shelf_action
    def remove_chapter(self):
        chapter = self.current_chapter()
        if QMessageBox.question(self, "移出章节", f"从书架移出《{chapter.title}》及本章进度和书签？磁盘中的工程将保留。",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.library.remove_chapter(chapter.id)
            self.refresh_chapters()

    @shelf_action
    def relink(self):
        chapter = self.current_chapter()
        path, _ = QFileDialog.getOpenFileName(self, f"重新定位《{chapter.title}》", "", PROJECT_FILTER)
        if path:
            self.library.relink_chapter(chapter.id, path)
            self.refresh_chapters(chapter.id)

    def open_reader(self, resume):
        if not self.chapters:
            return
        if resume:
            chapter = self.chapters.get(self.progress.chapter_id) if self.progress else None
            chapter = chapter or next(iter(self.chapters.values()))
        else:
            chapter = self.current_chapter()
        if chapter is None:
            return
        if not chapter.path.is_file():
            self.refresh_chapters(chapter.id)
            self.relink()
            if not self.chapters[chapter.id].path.is_file():
                return
        self.selection = (self.book_id(), None if resume else chapter.id)
        self.accept()
