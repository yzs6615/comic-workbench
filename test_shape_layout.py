import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QApplication

from canvas import ComicCanvas, _layout, _lettering_rect, _outline, render_page
from exports import export_chapter
from lettering_fonts import register_fonts
from shape_layout import fit_shape_text
from storage import Project


# Short lines fit the upper/lower tiers; the middle sentence needs the wider waist.
WAIST = [(85, 10), (209, 10), (209, 59), (281, 59), (281, 115),
         (209, 115), (209, 164), (85, 164), (85, 115), (13, 115),
         (13, 59), (85, 59)]
DIALOGUE = "别出声。\n后台那台旧收音机\n还开着。"


class ShapeLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        register_fonts()

    def setUp(self):
        self.font = QFont("Noto Sans CJK SC")

    def test_wide_middle_preserves_larger_type_and_complete_lines(self):
        path = _outline(WAIST)
        bounds = path.boundingRect()
        rect = _lettering_rect(path, bounds)
        rectangle_size = 0
        for size in range(1, 35):
            _, height, width = _layout(DIALOGUE, self.font, size, rect.width())
            if height <= rect.height() and width <= rect.width():
                rectangle_size = size
        result = fit_shape_text(DIALOGUE, self.font, 34, path, bounds, rectangle_size)
        self.assertIsNotNone(result)
        layouts, origin, chosen_size = result
        self.assertGreater(chosen_size, rectangle_size)
        self.assertEqual([layout.text() for layout in layouts], DIALOGUE.split("\n"))
        widths = []
        for layout in layouts:
            end = 0
            for i in range(layout.lineCount()):
                line = layout.lineAt(i)
                self.assertEqual(line.textStart(), end)
                end += line.textLength()
                occupied = line.naturalTextRect().translated(origin + layout.position())
                self.assertTrue(path.contains(occupied), occupied)
                widths.append(line.width())
            self.assertEqual(end, len(layout.text()))
        self.assertGreater(max(widths) - min(widths), 30)

    def test_mixed_scripts_explicit_break_and_split_islands(self):
        # A manual contour may split into islands when intersected with the bubble.
        # The gap is deliberate; clipping after drawing cannot recover missing glyphs.
        path = QPainterPath()
        path.addEllipse(QRectF(48, 18, 250, 168))
        path.addRect(QRectF(312, 30, 63, 130))
        content = "Jo，听见了吗？\n\nWait… 这是 GO 的信号。"
        result = fit_shape_text(content, self.font, 26, path, path.boundingRect())
        self.assertIsNotNone(result)
        layouts, origin, size = result
        self.assertGreater(size, 1)
        self.assertEqual([layout.text().strip() for layout in layouts], content.split("\n"))
        previous_bottom = None
        for layout in layouts:
            end = 0
            self.assertGreater(layout.lineCount(), 0)
            for i in range(layout.lineCount()):
                line = layout.lineAt(i)
                self.assertEqual(line.textStart(), end)
                end += line.textLength()
                box = line.rect().translated(layout.position() + origin)
                self.assertTrue(path.contains(box.adjusted(.1, .1, -.1, -.1)), box)
                self.assertLessEqual(box.right(), 298)
                if previous_bottom is not None:
                    self.assertGreaterEqual(box.top() + .1, previous_bottom)
                previous_bottom = box.bottom()
            self.assertEqual(end, len(layout.text()))

    def test_fit_uses_only_visible_page_for_partly_off_page_bubble(self):
        path = QPainterPath()
        path.addEllipse(QRectF(-130, -35, 370, 215))
        visible = path.boundingRect().intersected(QRectF(0, 0, 200, 165))
        result = fit_shape_text("出口在左边，跟紧我。", self.font, 28, path, visible)
        self.assertIsNotNone(result)
        layouts, origin, _ = result
        for layout in layouts:
            for i in range(layout.lineCount()):
                box = layout.lineAt(i).naturalTextRect().translated(layout.position() + origin)
                self.assertTrue(visible.contains(box), box)
                self.assertTrue(path.contains(box), box)

    def test_reopened_chapter_exports_same_pixels_as_preview(self):
        points = [(3, 3), (292, 3), (292, 173), (3, 173)]
        image_format = QImage.Format.Format_ARGB32
        view = ComicCanvas()
        self.addCleanup(view.close)
        with TemporaryDirectory() as directory:
            project_path = Path(directory) / "lettering.comicproj"
            project = Project.create(project_path)
            try:
                for speaker, color in (("Jo", "#fde2ae"), ("Mia", "#cadbe3")):
                    base = QImage(296, 176, image_format)
                    base.fill(QColor(color))
                    data = QBuffer()
                    data.open(QIODevice.OpenModeFlag.WriteOnly)
                    self.assertTrue(base.save(data, "PNG"))
                    page = project.add_page(f"{speaker}.png", bytes(data.data()))
                    bubble = project.add_bubble(page.id, points)
                    bubble.translation = DIALOGUE
                    bubble.speaker = speaker
                    bubble.font_size = 34
                    bubble.layout_points = WAIST
                    bubble.erase_points = [(4, 4), (11, 4), (11, 11), (4, 11)]
                    project.update_bubble(bubble)
            finally:
                project.close()
            project = Project.open(project_path)
            try:
                target = Path(directory) / "chapter.cbz"
                export_chapter(project, target)
                with ZipFile(target) as archive:
                    self.assertEqual(archive.namelist(), ["0001.png", "0002.png"])
                    for page, name in zip(project.pages(), archive.namelist()):
                        source = QImage.fromData(project.image_bytes(page.id))
                        bubbles = project.bubbles(page.id)
                        view.set_page(source, bubbles)
                        screenshot = QImage(source.size(), image_format)
                        with QPainter(screenshot) as painter:
                            view.scene().render(painter)
                        saved = QImage.fromData(archive.read(name)).convertToFormat(image_format)
                        self.assertEqual(saved, screenshot)
                        self.assertEqual(saved, render_page(source, bubbles).convertToFormat(image_format))
                        mask = _outline(WAIST)
                        old_box = _lettering_rect(mask, mask.boundingRect())
                        ink = 0
                        ink_beyond_old_box = 0
                        for y in range(16, 173):
                            for x in range(12, 292):
                                if saved.pixel(x, y) != source.pixel(x, y):
                                    ink += 1
                                    point = QPointF(x + .5, y + .5)
                                    self.assertTrue(mask.contains(point))
                                    if not old_box.contains(point):
                                        ink_beyond_old_box += 1
                        self.assertGreater(ink, 200)
                        self.assertGreater(ink_beyond_old_box, 100)
            finally:
                project.close()
