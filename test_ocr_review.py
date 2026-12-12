import os
import unittest
from dataclasses import dataclass

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ocr_review import OcrReviewDialog, prepare_candidates, reading_order, review_lines
from storage import Bubble


def rectangle(x, y, width, height):
    return [(x, y), (x + width, y), (x + width, y + height), (x, y + height)]


@dataclass
class Line:
    text: str
    points: list


class OcrReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.image = QImage(250, 150, QImage.Format.Format_RGB32)
        self.image.fill(Qt.GlobalColor.white)
        self.lines = [Line("Below", rectangle(20, 80, 40, 20)),
                      Line("Right", rectangle(100, 12, 70, 19)),
                      Line("Left", rectangle(15, 10, 40, 20))]

    def test_concave_overlap_and_repeat(self):
        concave = Bubble(1, 1, [(0, 0), (100, 0), (100, 30), (30, 30), (30, 100), (0, 100)])
        lines = [Line("Inside", rectangle(12, 10, 40, 10)),
                 Line("In cutout", rectangle(50, 45, 30, 10)),
                 Line("Adjacent", rectangle(99, 10, 30, 10)),
                 Line(" ", rectangle(150, 90, 30, 10))]
        items = prepare_candidates(lines, [concave])
        self.assertEqual([(x.text, x.blocked) for x in items],
                         [("Inside", True), ("In cutout", False), ("Adjacent", False)])
        stored = [concave] + [Bubble(i + 2, 1, c.points) for i, c in enumerate(items) if c.checked]
        self.assertTrue(all(c.blocked for c in prepare_candidates(lines, stored)))

    def test_both_directions_keep_rows_together(self):
        candidates = prepare_candidates(self.lines, [])
        self.assertEqual([c.text for c in reading_order(candidates)], ["Left", "Right", "Below"])
        self.assertEqual([c.text for c in reading_order(candidates, True)], ["Right", "Left", "Below"])

    def test_preview_selection_text_checkboxes_and_reordering(self):
        dialog = OcrReviewDialog(None, self.image, self.lines, [])
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        mark = dialog.preview.mapFromScene(QPointF(115, 20))
        QTest.mouseClick(dialog.preview.viewport(), Qt.MouseButton.LeftButton, pos=mark)
        self.assertEqual(dialog.source.toPlainText(), "Right")
        dialog.source.setPlainText("Right corrected")
        dialog.list.item(2).setCheckState(Qt.CheckState.Unchecked)
        dialog.direction.setCurrentIndex(1)
        self.assertEqual(dialog.source.toPlainText(), "Right corrected")
        self.assertEqual([s for _, s in dialog.selected_lines()], ["Right corrected", "Left"])
        dialog.move_down.click()
        self.assertEqual([s for _, s in dialog.selected_lines()], ["Left", "Right corrected"])
        dialog.source.setPlainText("  ")
        self.assertEqual(dialog.selected_lines(), [(self.lines[2].points, "Left")])

    def test_modal_accept_and_cancel_and_skip_existing(self):
        existing = [Bubble(5, 1, self.lines[0].points, source="Manually corrected")]
        QTimer.singleShot(0, lambda: self.app.activeModalWidget().confirm.click())
        self.assertEqual(review_lines(None, self.image, self.lines, existing),
                         [(self.lines[2].points, "Left"), (self.lines[1].points, "Right")])
        QTimer.singleShot(0, lambda: self.app.activeModalWidget().reject())
        self.assertIsNone(review_lines(None, self.image, self.lines, existing))
        self.assertEqual(existing[0].source, "Manually corrected")
