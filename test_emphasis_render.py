import os
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice, QRect
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QApplication

from canvas import ComicCanvas, _layout, _outline, render_page
from exports import export_chapter, export_page
from lettering_fonts import qt_family, register_fonts, size_adjust
from shape_layout import fit_shape_text
from storage import Bubble, Project


class EmphasisRenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        register_fonts()

    def test_only_selected_glyphs_ink_changes_and_canvas_refreshes(self):
        image = QImage(400, 130, QImage.Format.Format_ARGB32)
        image.fill(QColor("white"))
        bubble = Bubble(1, 1, [(0, 0), (400, 0), (400, 130), (0, 130)],
                        translation="我要听你说话", font_family="Noto Sans CJK SC", font_size=42)
        regular = render_page(image, [bubble])
        # These Chinese glyphs are full width in both weights. Centering does
        # not move the neighbours when just the two middle glyphs turn bold.
        bold = render_page(image, [replace(bubble, font_bold=True)])
        selected = replace(bubble, emphasis=((2, 4),), font_bold=True)
        mixed = render_page(image, [selected])
        # Size 42 is drawn as large as the face needs to look 42 (lettering_fonts.size_adjust): the six
        # glyphs sit centred, and the middle two span from the start of the third to the end of the fourth.
        glyph = round(42 * size_adjust(QFont(qt_family("Noto Sans CJK SC"))))
        left = (400 - 6 * glyph) // 2 + 2 * glyph
        center = QRect(left, 0, 2 * glyph, 130)
        self.assertNotEqual(mixed.copy(center), regular.copy(center))
        self.assertEqual(mixed.copy(center), bold.copy(center))
        for side in (QRect(0, 0, left, 130), QRect(left + 2 * glyph, 0, 400 - left - 2 * glyph, 130)):
            self.assertEqual(mixed.copy(side), regular.copy(side))
            self.assertNotEqual(mixed.copy(side), bold.copy(side))
        self.assertEqual(mixed, render_page(image, [replace(selected, font_bold=False)]))

        view = ComicCanvas()
        self.addCleanup(view.close)
        view.set_page(image, [bubble])
        for updated in (selected, replace(selected, emphasis=((4, 6),)), bubble):
            view.set_bubbles([updated])
            preview = QImage(image.size(), image.format())
            with QPainter(preview) as painter:
                view.scene().render(painter)
            self.assertEqual(preview, render_page(image, [updated]))

    def test_automatic_wrap_and_manual_break_use_paragraph_utf16_offsets(self):
        text = "再来🙂真的\n真的再来"
        spans = ((3, 8),)
        font = QFont("Noto Sans CJK SC")
        layouts, _, _ = _layout(text, font, 25, 65, spans)
        self.assertGreater(layouts[0].lineCount(), 1)
        self.assertEqual([(layout.formats()[0].start, layout.formats()[0].length)
                          for layout in layouts], [(4, 2), (0, 2)])
        for layout in layouts:
            span, = layout.formats()
            self.assertEqual(span.format.fontWeight(), QFont.Weight.Bold)
        self.assertEqual([layout.text() for layout in layouts], text.split("\n"))

    def test_contour_layout_measures_mixed_weights_before_fitting(self):
        path = _outline([(55, 0), (190, 0), (190, 46), (256, 46), (256, 108),
                         (190, 108), (190, 154), (55, 154), (55, 108), (0, 108),
                         (0, 46), (55, 46)])
        text = "别出声。\n后台那台旧收音机\n还开着。"
        first = text.index("旧收音机")
        layouts, origin, _ = fit_shape_text(text, QFont("Noto Sans CJK SC"), 34,
                                            path, path.boundingRect(), emphasis=((first, first + 4),))
        self.assertFalse(layouts[0].formats())
        self.assertFalse(layouts[2].formats())
        middle, = layouts[1].formats()
        self.assertEqual((middle.start, middle.length), (4, 4))
        for layout in layouts:
            for i in range(layout.lineCount()):
                line = layout.lineAt(i)
                self.assertLessEqual(line.naturalTextWidth(), line.width())
                self.assertTrue(path.contains(line.naturalTextRect().translated(origin)))

    def test_saved_project_png_and_cbz_keep_the_selected_words(self):
        base = QImage(420, 150, QImage.Format.Format_ARGB32)
        base.fill(QColor("#f1e4ce"))
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        self.assertTrue(base.save(buffer, "PNG"))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "emphasis.comicproj"
            project = Project.create(path)
            try:
                page = project.add_page("对白.png", bytes(buffer.data()))
                bubble = project.add_bubble(page.id, [(4, 4), (416, 4), (416, 145), (4, 145)])
                bubble.translation = "现在，走。"
                project.update_bubble(bubble)
                project.set_manual_emphasis(project.bubbles(page.id)[0], ((3, 4),))
            finally:
                project.close()
            project = Project.open(path)
            try:
                bubbles = project.bubbles(page.id)
                expected = render_page(base, bubbles)
                self.assertNotEqual(expected, render_page(base, [replace(bubbles[0], emphasis=())]))
                png = path.with_suffix(".png")
                cbz = path.with_suffix(".cbz")
                export_page(project, page.id, png)
                export_chapter(project, cbz)
                with ZipFile(cbz) as archive:
                    images = [QImage(str(png)), QImage.fromData(archive.read("0001.png"))]
                for image in images:
                    self.assertEqual(expected, image.convertToFormat(expected.format()))
            finally:
                project.close()
