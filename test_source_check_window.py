import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app import Workbench
from storage import Project


def png(width=300, height=200):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#eeeeee"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


class SourceCheckWindowTest(unittest.TestCase):
    """A model's doubt about machine-read text shows beside it and changes nothing until adopted."""

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        project = Project.create(Path(directory.name) / "章.comicproj")
        self.pages = [project.add_page(f"{i}.png", png()).id for i in (1, 2)]
        self.rows = []
        for page, source in ((self.pages[0], "大丈天ですか"), (self.pages[0], "はい"), (self.pages[1], "サイス")):
            row = project.add_bubble(page, [(10, 10), (120, 10), (120, 90), (10, 90)])
            row = replace(row, source=source, source_origin="ocr")
            project.update_bubble(row)
            self.rows.append(project.set_translation(row, f"译文{len(self.rows)}", "machine", "zh-Hans"))
        project.set_source_check(self.rows[0], {"quote": "大丈天", "fix": "大丈夫", "reason": "「大丈天」不成词。"})
        project.set_source_check(self.rows[2], {"quote": "サイス", "fix": "サイズ", "reason": "浊点漏判。"})
        self.window = Workbench()
        self.addCleanup(self.window.close)
        self.errors = []
        self.window.error = self.errors.append
        self.window.use_project(project)
        self.window.show()
        self.app.processEvents()

    def test_notice_list_mark_adopt_dismiss_and_next(self):
        w = self.window
        self.assertEqual([w.region_list.itemText(i) for i in range(1, w.region_list.count())],
                         ["对白 1 · 原文疑点", "对白 2"])
        w.select_region(self.rows[1].id)
        self.assertFalse(w.source_check_box.isVisible())
        w.select_region(self.rows[0].id)
        self.assertTrue(w.source_check_box.isVisible())
        self.assertEqual(w.source_check_text.text(), "疑似认错  「大丈天」→「大丈夫」")
        self.assertEqual(w.source_check_reason.text(), "「大丈天」不成词。")
        self.assertEqual(w.source.toPlainText(), "大丈天ですか")

        QTest.mouseClick(w.source_check_adopt, Qt.MouseButton.LeftButton)
        fixed = w.project.bubbles(self.pages[0])[0]
        self.assertEqual((fixed.source, fixed.source_origin), ("大丈夫ですか", "manual"))
        self.assertEqual((fixed.translation, fixed.translation_state), ("译文0", "machine"))
        self.assertEqual(w.source.toPlainText(), "大丈夫ですか")
        self.assertFalse(w.source_check_box.isVisible())
        self.assertEqual(w.region_list.itemText(1), "对白 1")

        w.next_source_check()
        self.assertEqual((w.page_id, w.selected_id), (self.pages[1], self.rows[2].id))
        self.assertTrue(w.source_check_box.isVisible())
        w.dismiss_source_check()
        self.assertEqual(w.project.bubbles(self.pages[1])[0].source, "サイス")
        self.assertFalse(w.source_check_box.isVisible())
        w.next_source_check()
        self.assertIn("没有待处理的原文疑点", w.statusBar().currentMessage())
        self.assertEqual(self.errors, [])

    def test_typing_in_the_source_retires_the_doubt(self):
        w = self.window
        w.select_region(self.rows[0].id)
        w.source.setPlainText("大丈夫ですか？")
        self.assertFalse(w.source_check_box.isVisible())
        self.assertEqual(w.region_list.itemText(1), "对白 1")
        self.assertEqual(w.project.source_check_places(), [(self.pages[1], self.rows[2].id)])
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
