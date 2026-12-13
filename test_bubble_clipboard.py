"""Exercise native Qt shortcuts on an offscreen clipboard, never the user's clipboard."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QMimeData, QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app import Workbench
from bubble_clipboard import BubbleClipboard, _MIME
from review_data import Rule, save_review, settings
from storage import Project
from test_flow_tools import FakeSettings
from test_region_tools import png


class ClipboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != "offscreen":
            raise unittest.SkipTest("请用 tests/run_isolated.py 运行，避免改动系统剪贴板")

    def setUp(self):
        self.clip = self.app.clipboard()
        self.addCleanup(self.clip.clear)
        self.enterContext(patch.object(BubbleClipboard, "_copied", None))
        self.enterContext(patch("app.QSettings", FakeSettings))
        self.enterContext(patch.object(FakeSettings, "store", {}))
        self.enterContext(patch("app.remember_recent_project"))
        self.enterContext(patch("app.load_recent_projects", return_value=[]))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        p = self.p = Project.create(root / "chapter.comicproj")
        self.one = p.add_page("one.png", png()).id
        self.two = p.add_page("two.png", png()).id
        self.version = p.add_version(self.two, png(90, 70))
        first = p.add_bubble(self.one, [(190, 190), (300, 190), (300, 300), (190, 300)])
        p.update_bubble(replace(first, source="先生", translation="老师", speaker="甲", listener="乙",
                                font_size=31, font_bold=True, font_source="manual", translation_state="manual",
                                emphasis=((0, 1),), emphasis_source="manual", translation_language="zh-Hans",
                                erase_points=[(180, 180), (290, 180), (180, 280)],
                                layout_points=[(191, 192), (291, 192), (191, 282)]),
                        preserve_translation_state=True)
        save_review(p, p.bubbles(self.one)[0], "老师", Rule("先生", "老师", True))
        self.source = p.bubbles(self.one)[0]
        self.w = Workbench(library_path=root / "shelf.db")
        self.addCleanup(self.w.close)
        self.errors = []
        self.w.error = self.errors.append
        self.w.use_project(p)
        self.w.show()
        self.w.activateWindow()
        self.w.select_region(first.id)
        self.w.canvas.setFocus()
        self.app.processEvents()

    def ctrl(self, key, widget=None):
        target = widget or self.w.canvas
        target.setFocus()
        self.app.processEvents()
        QTest.keyClick(target, key, Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()

    def test_duplicate_is_independent_and_undoable_without_changing_clipboard(self):
        self.clip.setText("原有剪贴板")
        before = settings(self.p)
        self.ctrl(Qt.Key.Key_D)
        self.assertEqual(self.errors, [])
        original, copied = self.p.bubbles(self.one)
        self.assertNotEqual(copied.id, original.id)
        self.assertNotEqual(copied.points, original.points)
        self.assertEqual(copied.points[0], (166, 166))
        self.assertEqual(copied.erase_points[0], (156, 156))
        self.assertEqual(copied.layout_points[0], (167, 168))
        for attr in ("source", "translation", "speaker", "listener", "font_size", "font_bold",
                     "font_source", "translation_language", "emphasis", "emphasis_source"):
            self.assertEqual(getattr(original, attr), getattr(copied, attr), attr)
        self.assertEqual(self.clip.text(), "原有剪贴板")
        self.assertEqual(self.w.selected_id, copied.id)
        self.assertEqual(settings(self.p), before)
        self.assertEqual(self.p.logical_bubble_id(copied.id), copied.id)
        self.assertEqual(copied.review_revision, 0)
        self.ctrl(Qt.Key.Key_Z)
        self.assertEqual(self.p.bubbles(self.one), [original])
        self.ctrl(Qt.Key.Key_Y)
        self.assertEqual(self.p.bubbles(self.one), [original, copied])
        self.assertEqual(settings(self.p), before)

    def test_snapshot_cross_page_and_version_fits_smaller_image(self):
        self.ctrl(Qt.Key.Key_C)
        self.assertEqual(self.clip.text(), "老师")
        self.w.translation.setPlainText("后来的修改")
        self.w.go_to_page(self.two)
        self.ctrl(Qt.Key.Key_V)
        self.assertEqual(self.errors, [])
        copy, = self.p.bubbles(self.two)
        self.assertEqual(copy.translation, "老师")
        self.assertEqual(copy.version_id, self.version)
        for polygon in [copy.points, copy.erase_points, copy.layout_points]:
            self.assertTrue(all(0 <= x <= 90 and 0 <= y <= 70 for x, y in polygon))
        self.assertLess(copy.font_size, 31)
        self.ctrl(Qt.Key.Key_Z)
        self.assertFalse(self.p.bubbles(self.two))
        self.assertEqual(self.p.bubbles(self.one)[0].translation, "后来的修改")
        self.ctrl(Qt.Key.Key_Y)
        self.assertEqual(self.p.bubbles(self.two), [copy])

    def test_inputs_keep_native_text_copy_paste_and_screenshot_import(self):
        self.ctrl(Qt.Key.Key_C)
        edit = self.w.source
        edit.selectAll()
        self.ctrl(Qt.Key.Key_V, edit)
        self.assertEqual(edit.toPlainText(), "老师")
        edit.selectAll()
        self.ctrl(Qt.Key.Key_C, edit)
        self.assertFalse(self.clip.mimeData().hasFormat(_MIME))
        self.ctrl(Qt.Key.Key_D, edit)
        self.assertEqual(len(self.p.bubbles(self.one)), 1)
        self.clip.setImage(QImage.fromData(png()))
        with patch.object(self.w, "bring_in") as load:
            self.ctrl(Qt.Key.Key_V)
            load.assert_called_once()

    def test_repeated_paste_does_not_stack_in_same_position(self):
        self.ctrl(Qt.Key.Key_C)
        self.ctrl(Qt.Key.Key_V)
        self.ctrl(Qt.Key.Key_V)
        self.assertEqual(len({tuple(b.points) for b in self.p.bubbles(self.one)}), 3)
        self.assertEqual(self.errors, [])

    def test_context_menu_paste_uses_original_click(self):
        self.ctrl(Qt.Key.Key_C)
        canvas = self.w.canvas
        origin = canvas.viewport().mapToGlobal(canvas.mapFromScene(QPointF(95, 105)))
        with patch.object(self.w, "_paste_origin", origin, create=True):
            self.w.paste_action.trigger()
        copied = self.p.bubbles(self.one)[-1]
        self.assertAlmostEqual(copied.points[0][0], 40, delta=1)
        self.assertAlmostEqual(copied.points[0][1], 50, delta=1)

    def test_home_does_not_paste_into_the_hidden_chapter(self):
        self.ctrl(Qt.Key.Key_C)
        self.w.show_home()
        with patch("bubble_clipboard.QMessageBox.information") as explain:
            self.ctrl(Qt.Key.Key_V, self.w)
            explain.assert_called_once()
        self.assertEqual(self.p.bubbles(self.one), [self.source])

    def test_stale_clipboard_data_and_write_failure_leave_page_intact(self):
        self.ctrl(Qt.Key.Key_C)
        stale = QMimeData()
        stale.setData(_MIME, b"stale")
        self.clip.setMimeData(stale)
        self.ctrl(Qt.Key.Key_V)
        self.assertEqual(self.p.bubbles(self.one), [self.source])
        with patch.object(self.p, "set_shape_manual", side_effect=ValueError("rollback")):
            self.ctrl(Qt.Key.Key_D)
        self.assertEqual(str(self.errors[0]), "rollback")
        self.assertEqual(self.p.bubbles(self.one), [self.source])
        self.assertFalse(self.w.undo_manager.can_undo)
