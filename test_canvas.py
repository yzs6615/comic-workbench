import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from canvas import ComicCanvas, render_page
from storage import Bubble


class CanvasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.image = QImage(160, 120, QImage.Format.Format_ARGB32)
        self.original = QColor(20, 55, 90, 190)
        self.image.fill(self.original)
        self.bubble = Bubble(7, 2, [(10, 10), (130, 10), (130, 50), (75, 50),
                                   (75, 95), (10, 95)])

    def test_concave_mask_and_blank_translation(self):
        self.assertEqual(self.image, render_page(self.image, [self.bubble]))
        self.bubble.translation = "Hello\n你好"
        output = render_page(self.image, [self.bubble])
        self.assertEqual(output.size(), self.image.size())
        # Inside the bounding rectangle, but outside the concave contour.
        self.assertEqual(output.pixelColor(110, 75), self.original)
        self.assertEqual(self.image.pixelColor(20, 20), self.original)
        self.assertEqual(output.pixelColor(11, 11), QColor("white"))
        self.assertTrue(any(output.pixelColor(x, y) == QColor("#151515")
                            for y in range(12, 92) for x in range(12, 73)))

    def test_draw_select_and_cancel_in_original_coordinates(self):
        view = ComicCanvas()
        self.addCleanup(view.close)
        view.resize(500, 350)
        view.show()
        self.app.processEvents()
        view.set_page(self.image, [self.bubble])
        selected, drawings, cancelled = [], [], []
        view.regionSelected.connect(selected.append)
        view.regionCreated.connect(drawings.append)
        view.drawCancelled.connect(lambda: cancelled.append(True))
        pixels = [(30, 30), (120, 30), (125, 85), (35, 80)]
        points = [view.mapFromScene(QPointF(x, y)) for x, y in pixels]
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=points[0])
        self.assertEqual(selected, [self.bubble.id])
        view.set_draw_mode(True)
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=points[0])
        for pos in points[1:-1]:
            QTest.mouseMove(view.viewport(), pos)
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=points[-1])
        self.assertEqual(len(drawings), 1)
        self.assertEqual(len(drawings[0]), len(pixels))
        for actual, expected in zip(drawings[0], pixels):
            self.assertAlmostEqual(actual[0], expected[0], delta=1)
            self.assertAlmostEqual(actual[1], expected[1], delta=1)
        view.set_draw_mode(True)
        QTest.keyClick(view, Qt.Key.Key_Escape)
        self.assertEqual(cancelled, [True])
        self.assertEqual(len(drawings), 1)

    def test_drag_vertex_commits_once_and_escape_discards(self):
        view = ComicCanvas(allow_reshape=True)
        self.addCleanup(view.close)
        view.resize(510, 370)
        view.show()
        self.app.processEvents()
        view.set_page(self.image, [self.bubble])
        view.select_bubble(self.bubble.id)
        commits = []
        view.regionReshaped.connect(lambda region_id, points: commits.append((region_id, points)))
        first = view.mapFromScene(QPointF(10, 10))
        dest = view.mapFromScene(QPointF(25, 17))
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=first)
        QTest.mouseMove(view.viewport(), dest)
        self.assertEqual(commits, [])
        QTest.keyClick(view, Qt.Key.Key_Escape)
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=dest)
        self.assertEqual(commits, [])
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=first)
        self.assertEqual(commits, [])
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=first)
        QTest.mouseMove(view.viewport(), dest)
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=dest)
        self.assertEqual(len(commits), 1)
        region_id, points = commits[0]
        self.assertEqual(region_id, self.bubble.id)
        self.assertAlmostEqual(points[0][0], 25, delta=1)
        self.assertAlmostEqual(points[0][1], 17, delta=1)
        self.assertEqual(points[1:], self.bubble.points[1:])
        self.assertEqual(self.bubble.points[0], (10, 10))

    def test_masks_only_on_selected_preview(self):
        self.bubble.erase_points = [(20, 20), (58, 20), (58, 40), (20, 40)]
        self.bubble.layout_points = [(65, 20), (100, 20), (100, 40), (65, 40)]
        view = ComicCanvas(allow_reshape=True)
        self.addCleanup(view.close)
        view.resize(500, 350)
        view.show()
        self.app.processEvents()
        view.set_page(self.image, [self.bubble])
        def guide_colors():
            img = view.viewport().grab().toImage()
            found = set()
            for color, x1, x2 in (("#b45010", 22, 55), ("#3358a1", 67, 98)):
                first = view.mapFromScene(QPointF(x1, 20))
                last = view.mapFromScene(QPointF(x2, 20))
                if any(img.pixelColor(x, y).name() == color for x in range(first.x(), last.x())
                       for y in range(first.y() - 2, first.y() + 3)):
                    found.add(color)
            return found
        self.assertEqual(guide_colors(), set())
        view.select_bubble(self.bubble.id)
        self.assertEqual(guide_colors(), {"#b45010", "#3358a1"})
        self.assertEqual(self.image, render_page(self.image, [self.bubble]))
        self.bubble.translation = "Text"
        export = render_page(self.image, [self.bubble])
        self.assertEqual(export.pixelColor(35, 29), QColor("white"))
        self.assertTrue(all(export.pixelColor(x, y).name() not in {"#b45010", "#3358a1"} for x in
                            range(export.width()) for y in range(export.height())))


if __name__ == "__main__":
    unittest.main()
