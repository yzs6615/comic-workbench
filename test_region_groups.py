import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox

from canvas import ComicCanvas
from ocr_review import polygon_path
from region_groups import merge_dialog, merge_regions, split_dialog, split_region
from storage import Project


def rect(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


class DialogueGroupsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Project.create(Path(temp.name) / "test.comicproj")
        self.addCleanup(self.project.close)
        self.page = self.project.add_page("p", b"original").id
        self.first = replace(self.project.add_bubble(self.page, rect(0, 0, 90, 50)),
                             source="Hello", translation="你好", speaker="Ka", listener="Yu",
                             source_origin="ocr", erase_points=rect(0, 0, 8, 7))
        self.project.update_bubble(self.first)

    def test_split_keeps_primary_and_new_region_is_empty(self):
        parts = [rect(0, 0, 45, 48), rect(46, 0, 43, 48)]
        self.assertEqual(split_region(self.project, self.first, parts), self.first.id)
        a, b = self.project.bubbles(self.page)
        self.assertEqual((a.source, a.translation, a.speaker, a.listener, a.source_origin),
                         ("Hello", "你好", "Ka", "Yu", "ocr"))
        self.assertEqual((b.source, b.translation, b.speaker, b.listener), ("", "", "", ""))
        self.assertEqual((a.points, b.points), tuple(parts))
        self.assertIsNone(a.erase_points)

    def test_invalid_split_and_injected_partial_failure_preserve_original(self):
        for parts in ([rect(0, 0, 20, 50), rect(10, 0, 30, 50)],
                      [rect(0, 0, 20, 50), rect(400, 0, 20, 50)]):
            with self.assertRaises(ValueError):
                split_region(self.project, self.first, parts)
        with patch.object(self.project, "add_bubble", side_effect=RuntimeError("storage failed")):
            with self.assertRaises(RuntimeError):
                split_region(self.project, self.first, [rect(0, 0, 30, 50), rect(46, 0, 43, 48)])
        self.assertEqual(self.project.bubbles(self.page), [self.first])

    def test_split_inserts_second_before_existing_next_dialogue(self):
        following = self.project.add_bubble(self.page, rect(120, 0, 50, 50))
        split_region(self.project, self.first, [rect(0, 0, 45, 48), rect(46, 0, 43, 48)])
        earlier, inserted, later = self.project.bubbles(self.page)
        self.assertEqual((earlier.id, later.id), (self.first.id, following.id))
        self.assertEqual(inserted.points, rect(46, 0, 43, 48))

    def test_merge_adjacent_keeps_text_styles_and_concavity(self):
        other = replace(self.project.add_bubble(self.page, rect(90, 15, 70, 30)),
                        source="Again!", translation="又见面了！", font_size=42)
        self.project.update_bubble(other)
        self.assertEqual(merge_regions(self.project, self.first, other.id), self.first.id)
        merged, = self.project.bubbles(self.page)
        self.assertEqual((merged.source, merged.translation, merged.speaker, merged.listener),
                         ("Hello\nAgain!", "你好\n又见面了！", "Ka", "Yu"))
        self.assertEqual((merged.source_origin, merged.font_size), ("manual", self.first.font_size))
        self.assertTrue(polygon_path(merged.points).contains(QPointF(110, 25)))
        self.assertFalse(polygon_path(merged.points).contains(QPointF(110, 5)))

    def test_merge_blocks_role_conflict_gap_and_corner_only(self):
        other = self.project.add_bubble(self.page, rect(45, 0, 100, 50))
        for change in (dict(speaker="Bo"), dict(listener="Bo"),
                       dict(points=rect(130, 0, 30, 50)), dict(points=rect(90, 50, 30, 50))):
            fresh = replace(other, **change)
            self.project.update_bubble(fresh)
            with self.assertRaises(ValueError):
                merge_regions(self.project, self.first, other.id)
            self.assertEqual(self.project.bubbles(self.page), [self.first, fresh])

    def test_inactive_or_stale_targets_cannot_mutate_saved_version(self):
        other = self.project.add_bubble(self.page, rect(45, 0, 100, 50))
        self.project.add_version(self.page, b"other version")
        with self.assertRaises(ValueError):
            merge_regions(self.project, self.first, other.id)
        self.project.use_version(self.page, 0)
        self.project.update_bubble(replace(self.first, translation="updated"))
        with self.assertRaises(ValueError):
            merge_regions(self.project, self.first, other.id)
        self.assertEqual(self.project.bubbles(self.page)[0].translation, "updated")

    def test_dialogs_return_selected_shapes_or_cancel(self):
        image = QImage(200, 100, QImage.Format.Format_RGB32)
        image.fill(0xffffffff)
        parts = [rect(0, 0, 45, 48), rect(46, 0, 43, 48)]

        def complete_split():
            dialog = self.app.activeModalWidget()
            canvas = dialog.findChild(ComicCanvas)
            for part in parts:
                canvas.regionCreated.emit(part)
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()

        def complete_merge():
            dialog = self.app.activeModalWidget()
            dialog.findChild(QComboBox).setCurrentIndex(1)
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()

        def cancel():
            self.app.activeModalWidget().reject()

        QTimer.singleShot(0, complete_split)
        self.assertEqual(split_dialog(None, image, self.first), parts)
        other = self.project.add_bubble(self.page, rect(45, 0, 100, 50))
        QTimer.singleShot(0, complete_merge)
        self.assertEqual(merge_dialog(None, image, self.first, [other]), other.id)
        QTimer.singleShot(0, cancel)
        self.assertIsNone(split_dialog(None, image, self.first))
        self.assertEqual(self.project.bubbles(self.page), [self.first, other])


if __name__ == "__main__":
    unittest.main()
