"""First-use workflows exercised with real widgets and isolated projects."""
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAccessible, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from app import Workbench
from export_dialog import ExportDialog
from quick_help import QuickHelp
from test_flow_tools import FakeSettings, chapter


class FirstUseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        for guard in (patch("app.remember_recent_project"), patch("app.load_recent_projects", return_value=[]),
                      patch("app.QSettings", FakeSettings), patch.object(FakeSettings, "store", {})):
            self.enterContext(guard)
        w = self.w = Workbench(library_path=self.root / "books.db", theme="day")
        self.addCleanup(lambda: isValid(w) and w.close())
        w.projects_dir = self.root
        w.resize(960, 650)
        w.show()
        w.activateWindow()
        self.app.processEvents()

    def key(self, key, mod=Qt.NoModifier):
        QTest.keyClick(self.app.focusWidget() or self.w, key, mod)
        self.app.processEvents()

    def test_keyboard_trial_to_export(self):
        w = self.w
        self.key(Qt.Key_F6)
        self.assertTrue(w.home.import_button.hasFocus())
        with patch("app.QFileDialog.getOpenFileNames", return_value=([], "")) as choose:
            self.key(Qt.Key_Return)
            choose.assert_called_once()
        for _ in range(12):
            if w.home.practice.hasFocus():
                break
            self.key(Qt.Key_Tab)
        self.assertTrue(w.home.practice.hasFocus())
        self.key(Qt.Key_Space)
        self.assertEqual(w.guide.action, "confirm")
        self.assertTrue(w.translation.hasFocus())
        self.assertEqual(len(w.regions), 2)
        self.key(Qt.Key_Return, Qt.ControlModifier)
        self.assertEqual(w.selected_id, w.regions[-1].id)
        self.key(Qt.Key_Return, Qt.ControlModifier)
        self.key(Qt.Key_F6)
        self.assertEqual(w.guide.action, "export")
        self.assertTrue(w.guide.main.hasFocus())
        selected = []
        def submit():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, ExportDialog):
                selected.append(dialog.extension)
                QTest.keyClick(dialog, Qt.Key_Return)
            elif dialog:
                dialog.close()
        QTimer.singleShot(0, submit)
        self.key(Qt.Key_Return)
        self.assertEqual(selected, [".png"])
        deadline = time.monotonic() + 8
        while w.job is not None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertIsNone(w.job)
        w.update_flow()
        self.assertEqual(w.guide.action, "open")
        written, = list(w.last_output.glob("*.png"))
        self.assertFalse(QImage(str(written)).isNull())
        before = w.project.path
        w.show_home()
        w.home.practice.click()
        self.assertNotEqual(w.project.path, before)
        self.assertTrue(before.exists())

    def test_page_keys_and_shortcut_scope(self):
        w = self.w
        p, pages, lines = chapter(self.root)
        w.use_project(p)
        self.key(Qt.Key_Right)
        self.assertEqual(w.page_id, pages[1])
        self.key(Qt.Key_Left)
        self.assertEqual(w.page_id, pages[0])
        w.pages_list.setFocus()
        self.key(Qt.Key_Right)
        self.assertEqual(w.page_id, pages[1])
        w.go_to_line(pages[0], lines[0], edit=True)
        pos = w.translation.textCursor().position()
        self.key(Qt.Key_Left)
        self.assertEqual(w.page_id, pages[0])
        self.assertEqual(w.translation.textCursor().position(), pos - 1)
        with patch.object(QuickHelp, "exec") as opened:
            QTest.keyClicks(w.translation, "ncdv?[]")
            opened.assert_not_called()
        self.assertIn("ncdv?[]", w.translation.toPlainText())
        self.assertEqual(w.mode, "normal")
        self.key(Qt.Key_Tab)
        self.assertFalse(w.translation.hasFocus())
        w.show_home()
        self.assertFalse(w.undo_action.isEnabled())
        self.assertFalse(w.formats_export.isEnabled())
        with patch.object(w, "delete_region") as delete:
            self.key(Qt.Key_Delete)
            delete.assert_not_called()

    def test_search_help_and_question_mark(self):
        w = self.w
        for key, mod in ((Qt.Key_F1, Qt.NoModifier), (Qt.Key_Slash, Qt.ShiftModifier)):
            with patch.object(QuickHelp, "exec") as opened:
                self.key(key, mod)
                opened.assert_called_once()
        h = QuickHelp(w)
        h.show()
        self.app.processEvents()
        h.search.setText("ctrl + v")
        self.assertGreaterEqual(sum(not r.isHidden() for r, _ in h.entries), 3)
        h.search.setText("查不到的快捷键")
        self.assertTrue(h.empty.isVisible())
        h.search.clear()
        self.assertTrue(h.rows.isVisible())
        h.close()

    def test_step_accessibility_keyboard_and_large_text(self):
        w = self.w
        w.home.practice.click()
        before = w.project.bubbles(w.page_id)
        self.key(Qt.Key_L, Qt.ControlModifier | Qt.ShiftModifier)
        self.assertTrue(w.readable_button.isChecked())
        self.assertEqual(w.translation.font().pixelSize(), 21)
        self.assertEqual(w.project.bubbles(w.page_id), before)
        self.assertIn("第 4 步", w.guide.title.text())
        self.assertIn("译文", w.translation.accessibleName())
        self.assertIn("简体中文", w.translation_label.text())
        role = Qt.ItemDataRole.AccessibleTextRole
        self.assertIn("第 1 页", w.pages_list.item(0).data(role))
        self.assertIn("行こうか", w.region_list.item(1).data(role))
        button = w.review_button
        self.assertEqual(QAccessible.queryAccessibleInterface(button).role(), QAccessible.Role.Button)
        self.assertIn("当前步骤", button.accessibleName())
        button.setFocus()
        with patch.object(button, "show_menu") as menu:
            self.key(Qt.Key_Down)
            menu.assert_called_once()
        w.apply_theme("night", persist=False)
        self.assertEqual(w.translation.font().pixelSize(), 21)
        w.readable_button.click()
        self.assertLess(w.translation.font().pixelSize(), 21)

    def test_missing_model_targets_the_next_unscanned_page(self):
        p, pages, _ = chapter(self.root)
        w = self.w
        with patch("workflow.missing_models", return_value=["missing"]), patch.object(w, "start_ocr") as ocr:
            w.use_project(p)
            self.assertEqual(w.guide.action, "windows")
            w.guide.main.click()
            self.assertEqual(w.page_id, pages[2])
            ocr.assert_called_once_with(False)
