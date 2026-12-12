import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from shutil import copyfile
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from app import Workbench
from library_store import LibraryStore
from reader_dialog import ReaderDialog
from reader_edit import ReaderEditDialog
from shelf_dialog import ShelfDialog
from storage import Project


SAMPLES = Path(__file__).parent / "样例"
REHEARSAL = SAMPLES / "长短译文校对/排练场-长短译文.comicproj"


class ReaderWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_two_chapters_edit_at_reading_position_and_restart(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            first = copyfile(SAMPLES / "修锁铺的一天.comicproj", folder / "01.comicproj")
            second = copyfile(REHEARSAL, folder / "02.comicproj")
            initial_bytes = first.read_bytes()
            shelf_path = folder / "library.sqlite3"
            store = LibraryStore(shelf_path)
            book = store.create_book("两章试读")
            c1, c2 = store.add_chapters(book.id, [first, second])
            store.close()
            window = Workbench(library_path=shelf_path)
            window.open_path(second)
            region = window.project.bubbles(window.page_id)[0]
            candidate = window.project.translation_variants(region).short
            window.select_region(region.id)
            new_text = "灯光台的钟快十分钟。你说，信哪个？"
            errors, positions = [], []
            window.error = errors.append
            opened = []

            def shelf_choice(shelf):
                if shelf.selection or opened:
                    shelf.reject()
                else:
                    shelf.open_reader(True)
                return shelf.result()

            def edit(dialog):
                self.assertEqual(dialog.original.id, region.id)
                self.assertEqual(dialog.translation.toPlainText(), region.translation)
                dialog.translation.setPlainText(new_text)
                dialog.buttons.button(QDialogButtonBox.StandardButton.Save).click()
                self.assertEqual(dialog.result(), dialog.DialogCode.Accepted, dialog.status.text())
                return dialog.result()

            def read(dialog):
                opened.append(dialog.chapter.id)
                dialog.resize(800, 500)
                dialog.show()
                self.app.processEvents()
                self.assertEqual(dialog.chapter.id, c1.id)
                dialog.area.go_to(len(dialog.area.pages) - 1)
                dialog.next.click()
                self.assertEqual(dialog.chapter.id, c2.id)
                mode = dialog.mode_box.findData("continuous")
                dialog.mode_box.setCurrentIndex(mode)
                dialog.mode_box.activated.emit(mode)
                dialog.area.go_to(0, .1)
                positions.append(dialog.area.position()[1])
                self.assertGreater(positions[0], .05)
                box = dialog.area.rects[0]
                points = region.points
                x = sum(p[0] for p in points) / len(points)
                y = sum(p[1] for p in points) / len(points)
                size = dialog.area.sizes[0]
                click = QPointF(box.x() + x * box.width() / size.width(),
                                box.y() + y * box.height() / size.height() - dialog.area.verticalScrollBar().value())
                self.assertTrue(dialog.area.viewport().rect().contains(click.toPoint()))
                QTest.mouseClick(dialog.area.viewport(), Qt.MouseButton.LeftButton, pos=click.toPoint())
                self.assertEqual(dialog.project.bubbles(dialog.area.pages[0].id)[0].translation, new_text)
                self.assertAlmostEqual(dialog.area.position()[1], positions[0], places=2)
                dialog.read_box.click()
                dialog.bookmark.click()
                dialog.reject()
                return dialog.result()

            with patch.object(ShelfDialog, "exec", shelf_choice), patch.object(ReaderDialog, "exec", read), \
                    patch.object(ReaderEditDialog, "exec", edit):
                window.library_action.trigger()
            self.assertEqual(errors, [])
            self.assertEqual(opened, [c1.id])
            self.assertEqual(window.translation.toPlainText(), new_text)
            updated = window.project.bubbles(window.page_id)[0]
            self.assertEqual(window.project.translation_variants(updated).short, candidate)
            window.close()
            window.deleteLater()
            self.assertEqual(first.read_bytes(), initial_bytes)
            store = LibraryStore(shelf_path)
            try:
                reopened = ReaderDialog(store, book.id, None)
                reopened.resize(800, 500)
                reopened.show()
                self.app.processEvents()
                self.assertEqual(reopened.chapter.id, c2.id)
                self.assertTrue(reopened.read_box.isChecked())
                self.assertEqual(reopened.area.mode, "continuous")
                self.assertAlmostEqual(reopened.area.position()[1], positions[0], places=2)
                self.assertEqual(len(store.bookmarks(c2.id)), 1)
                reopened.reject()
                reopened.deleteLater()
            finally:
                store.close()

    def test_cancel_and_concurrent_edit_protect_existing_text(self):
        with tempfile.TemporaryDirectory() as temp:
            path = copyfile(REHEARSAL, Path(temp) / "chapter.comicproj")
            preview = Project.open(path, readonly=True)
            writer = Project.open(path)
            try:
                bubble = writer.bubbles(writer.pages()[0].id)[0]
                original = path.read_bytes()
                dialog = ReaderEditDialog(preview, bubble.page_id, bubble.id)
                dialog.translation.setPlainText("这只是预览")
                dialog.reject()
                dialog.deleteLater()
                self.assertEqual(path.read_bytes(), original)
                dialog = ReaderEditDialog(preview, bubble.page_id, bubble.id)
                dialog.translation.setPlainText("我在阅读器里改的")
                writer.update_bubble(replace(bubble, translation="另一个窗口的新稿"), expected=bubble)
                dialog.save()
                self.assertIn("变化", dialog.status.text())
                self.assertEqual(writer.bubbles(bubble.page_id)[0].translation, "另一个窗口的新稿")
                self.assertEqual(dialog.translation.toPlainText(), "我在阅读器里改的")
                dialog.reject()
                dialog.deleteLater()
            finally:
                writer.close()
                preview.close()
