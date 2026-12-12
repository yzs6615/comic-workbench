import os
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QBuffer, QCoreApplication, QEvent, QIODevice, QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from library_store import LibraryStore
from reader_dialog import ReaderDialog
from storage import Project


class ReaderDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.library = LibraryStore(self.root / "shelf.sqlite")
        self.addCleanup(self.library.close)
        self.book = self.library.create_book("测试漫画")
        self.chapters = []
        image = QImage(300, 1200, QImage.Format.Format_RGB32)
        image.fill(QColor("#d3dddf"))
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        for n in (1, 2):
            path = self.root / f"{n}.comicproj"
            project = Project.create(path)
            try:
                for page_number in (1, 2):
                    page = project.add_page(f"{page_number}.png", bytes(buffer.data()))
                    bubble = project.add_bubble(page.id, [(30, 300), (270, 300), (270, 520), (30, 520)])
                    project.update_bubble(replace(bubble, source="Stay here.", translation="别走。"))
            finally:
                project.close()
            self.chapters.append(self.library.add_chapter(self.book.id, path))
        self.edited = []

    def open_reader(self):
        def edit(path, page_id, bubble_id, parent):
            self.edited.append((path, page_id, bubble_id))
            project = Project.open(path)
            try:
                b, = project.bubbles(page_id)
                project.update_bubble(replace(b, translation="在这儿等我。"), expected=b)
            finally:
                project.close()
        reader = ReaderDialog(self.library, self.book.id, edit)
        reader.show()
        self.app.processEvents()
        def dispose():
            reader.close()
            reader.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(dispose)
        return reader

    def test_two_chapters_click_edit_hold_bookmark_and_resume(self):
        # The legacy reader sees a private upgraded snapshot until the explicit edit is saved.
        with closing(sqlite3.connect(self.chapters[1].path)) as db:
            db.execute("DROP TABLE translation_variants")
            db.execute("PRAGMA user_version=9")
            db.commit()
        original_file = self.chapters[1].path.read_bytes()
        reader = self.open_reader()
        reader.next.click()
        reader.next.click()
        self.assertEqual(reader.chapter.id, self.chapters[1].id)
        area = reader.area
        reader.mode_box.setCurrentIndex(1)
        reader.mode_box.activated.emit(1)
        area.go_to(1, .25)
        self.app.processEvents()
        i, offset = area.position()
        self.assertEqual(i, 1)
        reader.resize(823, 633)
        self.app.processEvents()
        self.assertAlmostEqual(area.position()[1], offset, delta=.002)
        i, offset = area.position()
        box = area.rects[i]
        pt = QPoint(round(box.x() + box.width() / 2),
                    round(box.top() + box.height() * .32 - area.verticalScrollBar().value()))
        self.assertTrue(area.viewport().rect().contains(pt))
        layer_before = area._load(i).translated.copy()
        before = area.viewport().grab().toImage()
        QTest.mousePress(area.viewport(), Qt.MouseButton.LeftButton, pos=pt)
        QTest.qWait(420)
        self.assertNotEqual(area.viewport().grab().toImage(), before)
        QTest.mouseRelease(area.viewport(), Qt.MouseButton.LeftButton, pos=pt)
        self.assertFalse(self.edited)
        self.assertEqual(area.viewport().grab().toImage(), before)
        self.assertEqual(self.chapters[1].path.read_bytes(), original_file)
        QTest.mouseClick(area.viewport(), Qt.MouseButton.LeftButton, pos=pt)
        self.assertEqual(self.edited, [(self.chapters[1].path, area.pages[i].id, 2)])
        self.assertNotEqual(area._load(i).translated, layer_before)
        self.assertEqual(area.position(), (i, offset))
        reader.read_box.click()
        reader.bookmark.click()
        mark, = self.library.bookmarks(self.chapters[1].id)
        self.assertEqual((mark.page_id, mark.offset), (area.pages[i].id, offset))
        reader.return_button.click()
        again = self.open_reader()
        self.assertEqual(again.chapter.id, self.chapters[1].id)
        self.assertTrue(again.read_box.isChecked())
        self.assertEqual(again.area.mode, "continuous")
        self.assertEqual(again.area.page_index, i)
        self.assertAlmostEqual(again.area.position()[1], offset, delta=.002)
        again.area.go_to(0)
        def jump():
            menu = QApplication.activePopupWidget()
            menu.actions()[0].trigger()
            menu.close()
        QTimer.singleShot(0, jump)
        again.bookmarks.click()
        self.assertEqual(again.area.page_index, i)
        self.assertAlmostEqual(again.area.position()[1], mark.offset, delta=.002)
        def remove():
            menu = QApplication.activePopupWidget()
            menu.actions()[-1].menu().actions()[0].trigger()
            menu.close()
        QTimer.singleShot(0, remove)
        again.bookmarks.click()
        self.assertFalse(self.library.bookmarks(self.chapters[1].id))

    def test_missing_path_empty_chapter_and_other_chapters_still_open(self):
        self.chapters[0].path.rename(self.root / "moved.comicproj")
        path = self.root / "empty.comicproj"
        Project.create(path).close()
        self.library.add_chapter(self.book.id, path)
        reader = self.open_reader()
        self.assertIn("无法打开", reader.area.message)
        self.assertFalse(reader.back.isEnabled())
        self.assertFalse(self.chapters[0].path.exists())
        reader.chapter_box.setCurrentIndex(2)
        self.assertIn("没有页面", reader.area.message)
        self.assertFalse(reader.bookmark.isEnabled())
        reader.chapter_box.setCurrentIndex(1)
        self.assertEqual(len(reader.area.pages), 2)
