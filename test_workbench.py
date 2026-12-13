import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from app import Workbench
from shiboken6 import isValid


class WindowWorkflowTest(unittest.TestCase):
    def wait_for_files(self, window):
        until = time.monotonic() + 10
        while window.job is not None and time.monotonic() < until:
            QTest.qWait(10)
        self.assertIsNone(window.job, "后台文件操作未结束")

    def close_and_wait(self, window):
        window.close()
        until = time.monotonic() + 30
        while isValid(window) and window.isVisible() and time.monotonic() < until:
            QApplication.processEvents()
            time.sleep(.01)
        self.assertTrue(not isValid(window) or not window.isVisible(), "识别停止后窗口应自动关闭")

    def test_manual_edit_reopen_and_export(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project_path = root / "第一章.comicproj"
            window = Workbench()
            self.addCleanup(lambda: isValid(window) and window.close())
            errors = []
            window.error = errors.append
            window.show()
            app.processEvents()
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(project_path), "")):
                window.new_project()
            self.assertTrue(project_path.is_file())
            picture = QImage(360, 240, QImage.Format.Format_RGB32)
            picture.fill(QColor("#dbdbdb"))
            paths = [root / "page10.png", root / "page2.png"]
            for path in paths:
                self.assertTrue(picture.save(str(path)))
            with patch.object(QFileDialog, "getOpenFileNames", return_value=(list(map(str, paths)), "")):
                window.import_images()
            self.wait_for_files(window)
            self.assertEqual([p.name for p in window.project.pages()], ["page2.png", "page10.png"])
            QTest.mouseClick(window.draw_button, Qt.MouseButton.LeftButton)
            canvas = window.canvas
            coords = [canvas.mapFromScene(QPointF(x, y)) for x, y in
                      [(25, 25), (220, 25), (220, 160), (25, 160)]]
            QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=coords[0])
            for point in coords[1:]:
                QTest.mouseMove(canvas.viewport(), point)
            QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=coords[0])
            self.assertIsNotNone(window.selected_id)
            window.translation.setPlainText("别过来！")
            window.source.setPlainText("Stay back!")
            QTest.keyClicks(window.speaker, "Lin")
            QTest.keyClicks(window.listener, "Kai")
            window.font_size.setValue(32)
            self.assertEqual(window.lettering_status.text(), "实际 32 px · 1 行")
            cursor = window.translation.textCursor()
            cursor.setPosition(1)
            cursor.setPosition(3, QTextCursor.MoveMode.KeepAnchor)
            window.translation.setTextCursor(cursor)
            menu = window.emphasis_menu
            menu.update_actions()
            self.assertTrue(menu.add_selection.isEnabled())
            menu.add_selection.trigger()
            self.assertEqual(menu.region.emphasis, ((1, 3),))
            cursor.setPosition(2)
            cursor.setPosition(3, QTextCursor.MoveMode.KeepAnchor)
            window.translation.setTextCursor(cursor)
            menu.update_actions()
            menu.remove_selection.trigger()
            self.assertEqual(menu.region.emphasis, ((1, 2),))
            window.pages_list.setCurrentRow(1)
            self.assertFalse(window.lettering_status.isVisible())
            window.pages_list.setCurrentRow(0)
            window.region_list.setCurrentIndex(1)
            self.assertEqual(window.translation.toPlainText(), "别过来！")
            self.close_and_wait(window)
            for path in paths:
                path.unlink()
            reopened = Workbench()
            self.addCleanup(lambda: isValid(reopened) and reopened.close())
            reopened.error = errors.append
            reopened.show()
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(project_path), "")):
                reopened.open_project()
            reopened.region_list.setCurrentIndex(1)
            self.assertEqual(reopened.listener.text(), "Kai")
            self.assertEqual(reopened.speaker.text(), "Lin")
            self.assertEqual(reopened.font_size.value(), 32)
            self.assertEqual(reopened.lettering_status.text(), "实际 32 px · 1 行")
            self.assertEqual(reopened.translation.toPlainText(), "别过来！")
            self.assertEqual(reopened.emphasis_menu.region.emphasis_source, "manual")
            marks = reopened.translation.extraSelections()
            self.assertEqual(marks[0].cursor.selectedText(), "过")
            output = root / "chapter.cbz"
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(output), "")):
                reopened.export_book()
            self.wait_for_files(reopened)
            with ZipFile(output) as archive:
                self.assertEqual(archive.namelist(), ["0001.png", "0002.png"])
                self.assertEqual(QImage.fromData(archive.read("0001.png")).pixelColor(30, 30), QColor("white"))
                self.assertEqual(QImage.fromData(archive.read("0002.png")).pixelColor(30, 30), QColor("#dbdbdb"))
            self.assertEqual(errors, [])
            self.close_and_wait(reopened)
