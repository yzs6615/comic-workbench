import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QTableWidgetItem

from storage import Project
from translation_notes_dialog import ChapterNotesDialog, edit_chapter_notes, language_combo, language_value


class ChapterNotesDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Project.create(Path(temp.name) / "chapter.comicproj")
        self.addCleanup(self.project.close)

    def test_language_picker_codes_names_and_custom(self):
        for incoming, shown, value in [
            ("EN", "英语", "en"), ("日语", "日语", "ja"), ("zh-Hans", "简体中文", "zh-Hans"),
            ("pt-BR", "pt-BR", "pt-BR"), ("", "", ""),
        ]:
            combo = language_combo(incoming)
            self.assertEqual(combo.currentText(), shown)
            self.assertEqual(language_value(combo), value)
            combo.setEditText("粤语（口语）")
            self.assertEqual(language_value(combo), "粤语（口语）")

    def test_save_and_reopen_directional_notes(self):
        def write_notes():
            dialog = self.app.activeModalWidget()
            dialog.synopsis.setPlainText(" A 与 B 是同事。")
            dialog.chapter_summary.setPlainText("B 在宴会后升职。")
            dialog.language.setEditText("zh-Hans")
            table = dialog.tables["relationships"]
            table.append_row({"speaker": "A", "listener": "B", "relationship": "前同级、现上司", "address": "老板"})
            table.append_row({"speaker": "B", "listener": "A", "relationship": "旧同事", "address": "老友"})
            dialog.tables["characters"].append_row({"name": "A", "voice": "口吻随意"})
            dialog.tables["glossary"].append_row({"source": "Harbor", "target": "海港城"})
            dialog.accept()
        QTimer.singleShot(0, write_notes)
        self.assertTrue(edit_chapter_notes(None, self.project))
        dialog = ChapterNotesDialog(None, self.project)
        self.assertEqual(dialog.synopsis.toPlainText(), "A 与 B 是同事。")
        self.assertEqual(dialog.chapter_summary.toPlainText(), "B 在宴会后升职。")
        self.assertEqual(dialog.language.currentText(), "简体中文")
        relations = dialog.tables["relationships"].values()
        self.assertEqual([(r["speaker"], r["address"]) for r in relations], [("A", "老板"), ("B", "老友")])

    def test_validation_and_cancel_do_not_write_partial_edit(self):
        before = self.project.translation_metadata()
        dialog = ChapterNotesDialog(None, self.project)
        dialog.show()
        self.app.processEvents()
        dialog.synopsis.setPlainText("暂存编辑")
        glossary = dialog.tables["glossary"]
        glossary.append_row({"source": "Gate"})
        dialog.accept()
        self.assertTrue(dialog.isVisible())
        self.assertIn("约定译法", dialog.error.text())
        glossary.table.setItem(0, 1, QTableWidgetItem("城门"))
        parties = dialog.tables["relationships"]
        parties.append_row({"speaker": "A", "address": "部长"})
        dialog.accept()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(self.project.translation_metadata(), before)
        parties.table.selectRow(0)
        parties.delete_button.click()
        self.assertEqual(parties.table.rowCount(), 0)
        dialog.reject()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertEqual(self.project.translation_metadata(), before)
        QTimer.singleShot(0, lambda: self.app.activeModalWidget().reject())
        self.assertFalse(edit_chapter_notes(None, self.project))

    def test_two_windows_do_not_overwrite_other_changes(self):
        first = ChapterNotesDialog(None, self.project)
        second = ChapterNotesDialog(None, self.project)
        first.synopsis.setPlainText("较早修改")
        first.accept()
        second.synopsis.setPlainText("来自旧窗口")
        second.accept()
        self.assertIn("其他窗口", second.error.text())
        self.assertEqual(self.project.translation_metadata()["synopsis"], "较早修改")
