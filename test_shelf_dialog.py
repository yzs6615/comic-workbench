import hashlib
import gc
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import weakref

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox

from library_store import LibraryStore
from shelf_dialog import ShelfDialog
from storage import Project


class ShelfWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = LibraryStore(self.root / "shelf.sqlite")
        self.addCleanup(self.store.close)
        self.paths = [self.root / f"第{n}章.comicproj" for n in (10, 2)]
        for path in self.paths:
            Project.create(path).close()
        self.dlg = ShelfDialog(self.store, current_project=self.paths[0])
        self.addCleanup(self.dispose_dialog)
        self.assertFalse(self.dlg.resume.isEnabled())
        with patch.object(QInputDialog, "getText", return_value=("排练场", True)):
            self.dlg.new_book.click()
        with patch.object(QFileDialog, "getOpenFileNames", return_value=(list(map(str, self.paths)), "")):
            self.dlg.add_button.click()
        self.dlg.current_button.click()
        self.book_id = self.dlg.book_id()
        self.two, self.ten = self.store.chapters(self.book_id)

    def dispose_dialog(self):
        self.dlg.close()
        self.dlg.deleteLater()
        QCoreApplication.sendPostedEvents(self.dlg, QEvent.Type.DeferredDelete)

    def test_closed_shelf_releases_signal_receivers(self):
        dialog = ShelfDialog(self.store)
        closed = weakref.ref(dialog)
        dialog.close()
        del dialog
        gc.collect()
        self.assertIsNone(closed())

    def test_sort_select_resume_and_refresh_marks(self):
        self.assertEqual([self.two.path, self.ten.path], self.paths[::-1])
        self.assertEqual(self.dlg.current_chapter().id, self.ten.id)
        self.dlg.move_up.trigger()
        self.assertEqual(self.store.chapters(self.book_id)[0].id, self.ten.id)
        self.dlg.mark.trigger()
        self.assertTrue(self.store.get_chapter(self.ten.id).is_read)
        self.dlg.read_selected.click()
        self.assertEqual(self.dlg.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(self.dlg.selection, (self.book_id, self.ten.id))
        self.store.save_progress(self.two.id, 7, .45, "continuous")
        self.dlg.refresh()
        self.assertEqual(self.dlg.current_chapter().id, self.two.id)
        self.assertIn("第2章", self.dlg.status.text())
        self.assertEqual(self.dlg.resume.text(), "继续阅读")
        self.dlg.resume.click()
        self.assertEqual(self.dlg.selection, (self.book_id, None))
        self.assertEqual(self.store.progress(self.book_id).offset, .45)

    def test_relink_missing_file_then_remove_only_from_shelf(self):
        project = self.ten.path
        initial_hash = hashlib.sha256(project.read_bytes()).hexdigest()
        moved = project.rename(self.root / "搬家后.comicproj")
        with patch.object(QFileDialog, "getOpenFileName", return_value=("", "")):
            self.dlg.read_selected.click()
        self.assertIsNone(self.dlg.selection)
        self.assertIn("找不到", self.dlg.status.text())
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(moved), "")):
            self.dlg.read_selected.click()
        self.assertEqual(self.dlg.selection, (self.book_id, self.ten.id))
        self.assertEqual(self.store.get_chapter(self.ten.id).path, moved)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            self.dlg.remove_chapter()
        self.assertEqual(len(self.store.chapters(self.book_id)), 2)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            self.dlg.remove_chapter()
            self.dlg.remove_book_button.click()
        self.assertEqual(self.store.books(), [])
        self.assertEqual(hashlib.sha256(moved.read_bytes()).hexdigest(), initial_hash)
        self.assertTrue(self.two.path.is_file())


if __name__ == "__main__":
    unittest.main()
