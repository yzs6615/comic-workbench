import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QMessageBox

from app import Workbench
from canvas import _area, region_status, reshape_points
from storage import Bubble, Project

SQUARE = [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)]


def png(width=300, height=300):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#eeeeee"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


class ShapeAndStatusTests(unittest.TestCase):
    def test_cut_keeps_the_rest_and_add_joins_on(self):
        cut = reshape_points(SQUARE, [(60, -10), (120, -10), (120, 110), (60, 110)], "cut")
        self.assertAlmostEqual(_area(cut), 6000, delta=60)
        self.assertLessEqual(max(x for x, _ in cut), 60.5)
        added = reshape_points(SQUARE, [(90, 40), (160, 40), (160, 60), (90, 60)], "add")
        self.assertAlmostEqual(_area(added), 10000 + 60 * 20, delta=60)

    def test_a_cut_through_keeps_the_larger_piece_and_a_miss_changes_nothing(self):
        strip = [(30, -10), (40, -10), (40, 110), (30, 110)]
        kept = reshape_points(SQUARE, strip, "cut")
        self.assertGreaterEqual(min(x for x, _ in kept), 39.5)
        self.assertIsNone(reshape_points(SQUARE, [(200, 200), (220, 200), (220, 220)], "cut"))
        self.assertIsNone(reshape_points(SQUARE, [(10, 10), (90, 10), (90, 90), (10, 90)], "add"))

    def test_states_from_most_urgent(self):
        base = Bubble(1, 1, SQUARE, source="あ", source_origin="ocr")
        self.assertEqual(region_status(base), "check")
        self.assertEqual(region_status(base, doubt=True), "doubt")
        self.assertEqual(region_status(replace(base, source_origin="manual")), "todo")
        machine = replace(base, translation="啊", translation_state="machine")
        self.assertEqual(region_status(machine), "machine")
        self.assertEqual(region_status(replace(machine, translation_state="confirmed")), "done")
        self.assertEqual(region_status(machine, fit=type("Fit", (), {"complete": False})()), "overflow")


class RegionToolsWindowTest(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        project = Project.create(Path(directory.name) / "章.comicproj")
        self.page = project.add_page("1.png", png()).id
        first = project.add_bubble(self.page, [(20, 20), (120, 20), (120, 120), (20, 120)])
        project.update_bubble(replace(first, source="大丈夫", source_origin="ocr"))
        second = project.add_bubble(self.page, [(150, 150), (250, 150), (250, 250), (150, 250)])
        project.update_bubble(replace(second, source="はい"))
        self.ids = [first.id, second.id]
        self.window = Workbench()
        self.addCleanup(self.window.close)
        self.errors = []
        self.window.error = self.errors.append
        self.window.use_project(project)
        self.window.show()
        self.app.processEvents()

    def bubbles(self):
        return {b.id: b for b in self.window.project.bubbles(self.page)}

    def test_legend_counts_states_and_jumps_through_them(self):
        w = self.window
        self.assertTrue(w.status_chips["check"].isVisible())
        self.assertEqual(w.status_chips["check"].text(), "原文待核对 1")
        self.assertEqual(w.status_chips["todo"].text(), "待翻译 1")
        self.assertFalse(w.status_chips["done"].isVisible())
        w.jump_to_status("todo")
        self.assertEqual(w.selected_id, self.ids[1])
        w.translation.setPlainText("好的")
        self.assertEqual(w.status_chips["done"].text(), "已定稿 1")
        self.assertFalse(w.status_chips["todo"].isVisible())
        w.tint_button.setChecked(False)
        self.assertFalse(w.canvas._tint)
        w.tint_button.setChecked(True)

    def test_cut_add_delete_and_new_region_can_be_undone(self):
        w = self.window
        w.select_region(self.ids[0])
        before = self.bubbles()[self.ids[0]].points
        w.draw_shape("cut")
        w.create_region([(80, 0), (140, 0), (140, 140), (80, 140)])
        cut = self.bubbles()[self.ids[0]].points
        self.assertLessEqual(max(x for x, _ in cut), 80.5)
        w.draw_shape("add")
        w.create_region([(70, 60), (200, 60), (200, 80), (70, 80)])
        self.assertGreater(max(x for x, _ in self.bubbles()[self.ids[0]].points), 199)
        w.undo_region_edit()
        self.assertEqual(self.bubbles()[self.ids[0]].points, cut)
        w.undo_region_edit()
        self.assertEqual(self.bubbles()[self.ids[0]].points, before)

        w.select_region(self.ids[1])
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            w.delete_region()
        self.assertEqual(list(self.bubbles()), [self.ids[0]])
        w.undo_region_edit()
        restored = w.project.bubbles(self.page)
        self.assertEqual([b.source for b in restored], ["大丈夫", "はい"])
        self.assertEqual(w.selected_id, restored[1].id)

        w.create_region([(10, 200), (60, 200), (60, 260), (10, 260)])
        self.assertEqual(len(self.bubbles()), 3)
        w.undo_region_edit()
        self.assertEqual(len(self.bubbles()), 2)
        w.undo_region_edit()
        self.assertIn("没有可撤销", w.statusBar().currentMessage())
        self.assertEqual(self.errors, [])

    def test_delete_undo_restores_manual_candidate_and_related_records(self):
        w = self.window
        project = w.project
        target = self.ids[1]
        w.select_region(target)
        w.translation.setPlainText("知道了。")
        original = self.bubbles()[target]
        pair = project.save_short_variant(original, "好。", manual=True,
                                          expected=project.translation_variants(original))
        doubt = {"quote": "はい", "fix": "はい！", "reason": "标点"}
        project.set_source_check(original, doubt)
        w.delete_region(confirm=False)
        self.assertNotIn(target, self.bubbles())
        w.undo_region_edit()
        self.assertEqual(w.selected_id, target)
        self.assertEqual(self.bubbles()[target], original)
        self.assertEqual(project.translation_variants(original), pair)
        self.assertEqual(project.source_check(original), doubt)
        self.assertEqual(self.errors, [])

    def test_delete_undo_returns_to_original_version_and_preserves_processed_page(self):
        w = self.window
        project = w.project
        original = project.bubbles(self.page)
        w.select_region(self.ids[0])
        w.delete_region(confirm=False)
        version = project.add_version(self.page, png(600, 600))
        project.add_bubble(self.page, SQUARE)
        w.switch_version(version)
        processed = project.bubbles(self.page)
        w.undo_region_edit()
        self.assertEqual(project.active_version(self.page), 0)
        self.assertEqual(w.regions, original)
        self.assertEqual(w.selected_id, self.ids[0])
        w.switch_version(version)
        self.assertEqual(w.regions, processed)
        self.assertEqual(self.errors, [])

    def test_refind_replaces_only_untouched_automatic_regions(self):
        from auto_dialogue import FoundDialogue
        w = self.window
        project = w.project
        third = project.add_bubble(self.page, [(20, 150), (120, 150), (120, 250), (20, 250)])
        project.update_bubble(replace(third, source="翻訳済み", source_origin="ocr"))
        project.set_translation(project.bubbles(self.page)[2], "已译", "machine", "zh-Hans")
        w.show_page(w.pages_list.currentItem())
        started = []

        def fake_start(self_job):
            started.append(self_job)

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                patch("app.missing_models", return_value=[]), \
                patch("app.AutoDialogueJob.start", fake_start):
            w.refind_dialogue([self.page])
        # Before OCR delivers a replacement, the untouched OCR bubble must NOT be deleted.
        self.assertEqual([b.source for b in project.bubbles(self.page)], ["大丈夫", "はい", "翻訳済み"])
        self.assertEqual(len(started), 1)
        job = started[0]
        # Deliver new OCR result for the page: replaces ONLY untouched "大丈夫", preserving manual & translated.
        new_found = [FoundDialogue([(22, 22), (118, 22), (118, 118), (22, 118)], "新识别", True, 0.95, True)]
        job.completed_page_ids.append(self.page)
        w.store_found_dialogue(job.token, self.page, 0, new_found)
        w.finish_auto_dialogue(job.token)
        self.assertEqual([b.source for b in project.bubbles(self.page)], ["はい", "翻訳済み", "新识别"])
        # Single atomic undo restores "大丈夫" and removes "新识别".
        w.undo_region_edit()
        self.assertEqual([b.source for b in project.bubbles(self.page)], ["大丈夫", "はい", "翻訳済み"])
        # Redo reapplies the replacement cleanly.
        w.redo_region_edit()
        self.assertEqual([b.source for b in project.bubbles(self.page)], ["はい", "翻訳済み", "新识别"])
        self.assertEqual(self.errors, [])

    def test_cut_mode_keeps_cutting_and_delete_mode_removes_what_is_clicked(self):
        w = self.window
        w.mode_buttons["cut"].click()
        self.assertEqual((w.mode, w.canvas.mode), ("cut", "cut"))
        self.assertTrue(w.canvas._drawing)
        # Circle a strip off the right of the first region, then a strip off the second.
        w.create_region([(90, 0), (140, 0), (140, 140), (90, 140)])
        w.create_region([(150, 220), (260, 220), (260, 270), (150, 270)])
        got = self.bubbles()
        self.assertLessEqual(max(x for x, _ in got[self.ids[0]].points), 90.5)
        self.assertLessEqual(max(y for _, y in got[self.ids[1]].points), 220.5)
        self.assertEqual(w.mode, "cut")
        self.assertTrue(w.canvas._drawing)
        w.create_region([(280, 280), (290, 280), (290, 290)])
        self.assertIn("没有切到", w.statusBar().currentMessage())
        w.canvas.modeExitRequested.emit()
        self.assertEqual(w.mode, "normal")
        self.assertFalse(w.canvas._drawing)

        w.shortcut_actions["remove"].trigger()
        self.assertEqual(w.mode, "delete")
        self.assertTrue(w.mode_buttons["delete"].isChecked())
        w.canvas_picked(self.ids[1])
        self.assertEqual(list(self.bubbles()), [self.ids[0]])
        self.assertEqual(w.mode, "delete")
        w.undo_region_edit()
        self.assertEqual(len(self.bubbles()), 2)
        w.shortcut_actions["normal"].trigger()
        self.assertEqual(w.mode, "normal")
        w.undo_region_edit()
        w.undo_region_edit()
        self.assertEqual([b.points for b in w.project.bubbles(self.page)][0],
                         [(20.0, 20.0), (120.0, 20.0), (120.0, 120.0), (20.0, 120.0)])
        self.assertEqual(self.errors, [])

    def test_keys_delete_step_and_the_right_click_menu(self):
        w = self.window
        w.shortcut_actions["next"].trigger()
        self.assertEqual(w.selected_id, self.ids[0])
        w.shortcut_actions["next"].trigger()
        self.assertEqual(w.selected_id, self.ids[1])
        w.shortcut_actions["previous"].trigger()
        self.assertEqual(w.selected_id, self.ids[0])
        shown = [[a.text() for a in w.canvas_menu(region).actions()] for region in (self.ids[1], None)]
        self.assertEqual(w.selected_id, self.ids[1])
        self.assertIn("切掉多余部分（圈出要去掉的）", shown[0])
        self.assertIn("删除这处对白", shown[0])
        self.assertIn("圈选新对白", shown[1])
        self.assertNotIn("删除这处对白", shown[1])
        w.shortcut_actions["delete"].trigger()
        self.assertEqual(list(self.bubbles()), [self.ids[0]])
        self.assertIn("Ctrl+Z", w.statusBar().currentMessage())
        self.assertEqual(self.errors, [])

    def test_space_shows_the_page_without_previews(self):
        canvas = self.window.canvas
        canvas.peek(True)
        self.assertTrue(canvas._peeking)
        canvas.peek(False)
        self.assertFalse(canvas._peeking)


if __name__ == "__main__":
    unittest.main()
