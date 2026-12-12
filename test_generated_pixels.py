import os
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import numpy as np
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from canvas import ComicCanvas, _outline, lettering_reference, normalize_generated_ink, render_page
from exports import export_chapter, export_page
from generated_pixels import from_rgba, png_bytes, rgba
from storage import Bubble, Project


class GeneratedPixelsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        pixels = np.random.default_rng(29).integers(0, 256, (120, 200, 4), dtype=np.uint8)
        self.art = from_rgba(pixels)
        self.b = Bubble(1, 1, [(4.3, 5), (190, 11), (171, 88), (150, 88), (140, 106), (4, 99)],
                        translation="Read\nTHIS!", font_size=22, gen_mode="local",
                        layout_points=[(32, 15), (188, 15), (174, 89), (89, 89), (90, 69), (32, 69)])
        self.reference = lettering_reference(self.b, self.art.rect())

    def test_guarded_local_and_generated_keep_every_outside_pixel_including_alpha(self):
        generated = normalize_generated_ink(self.reference, self.b, self.art.rect())
        zone = _outline(self.b.points).intersected(_outline(self.b.layout_points))
        for b in (self.b, replace(self.b, gen_mode="generated", generated_ink=generated)):
            changed = np.any(rgba(render_page(self.art, [b])) != rgba(self.art), axis=2)
            rows, cols = changed.nonzero()
            self.assertGreater(len(rows), 20)
            self.assertTrue(all(zone.contains(QPointF(int(x) + .5, int(y) + .5)) for y, x in zip(rows, cols)))
            self.assertFalse(changed[10, 190])
        pixels = rgba(QImage.fromData(generated))
        self.assertFalse(pixels[:, :, :3].any())
        self.assertTrue((pixels[:, :, 3] == 0).any())

    def test_marked_erase_only_touches_neutral_ink_on_light_paper(self):
        image = QImage(200, 120, QImage.Format.Format_ARGB32)
        image.fill(QColor("#f8f4ec"))
        image.setPixelColor(14, 30, QColor("black"))
        image.setPixelColor(15, 30, QColor("#aa1122"))
        image.setPixelColor(16, 30, QColor("#f7f4eb"))
        image.setPixelColor(8, 30, QColor("black"))
        b = replace(self.b, erase_points=[(10, 20), (26, 20), (26, 40), (10, 40)])
        result = render_page(image, [b])
        self.assertEqual(result.pixelColor(14, 30), QColor("#f8f4ec"))
        for x in (8, 15, 16):
            self.assertEqual(result.pixelColor(x, 30), image.pixelColor(x, 30))

    def test_invalid_image_fails_closed(self):
        for color in ("transparent", "white", "black", "red"):
            image = QImage(100, 80, QImage.Format.Format_ARGB32)
            image.fill(QColor(color))
            with self.subTest(color=color), self.assertRaises(ValueError):
                normalize_generated_ink(image, self.b, self.art.rect())

    def test_offwhite_reference_does_not_become_an_opaque_paper_rectangle(self):
        pixels = rgba(self.reference)
        pixels[:, :, :3] = np.minimum(pixels[:, :, :3], 222)
        ink = normalize_generated_ink(from_rgba(pixels), self.b, self.art.rect())
        alpha = rgba(QImage.fromData(ink))[:, :, 3]
        self.assertLess(np.count_nonzero(alpha), alpha.size // 3)
        self.assertGreater(np.count_nonzero(alpha > 128), 20)

    def test_reopened_project_matches_preview_and_exports(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "sample.comicproj"
            p = Project.create(path)
            opaque = QImage(self.art.size(), QImage.Format.Format_RGB32)
            opaque.fill(QColor("#dddaca"))
            try:
                page = p.add_page("page.png", png_bytes(opaque))
                bubble = p.add_bubble(page.id, self.b.points)
                p.update_bubble(replace(bubble, translation=self.b.translation, layout_points=self.b.layout_points))
                bubble, = p.bubbles(page.id)
                ink = normalize_generated_ink(self.reference, bubble, opaque.rect())
                p.set_generated_lettering(bubble, ink, model="fixture")
            finally:
                p.close()
            p = Project.open(path)
            view = ComicCanvas()
            try:
                bubble, = p.bubbles(page.id)
                view.set_page(opaque, [bubble])
                scene_img = QImage(opaque.size(), QImage.Format.Format_ARGB32)
                scene_img.fill(QColor("transparent"))
                with QPainter(scene_img) as painter:
                    view.scene().render(painter)
                export_page(p, page.id, root / "out.png")
                export_chapter(p, root / "out.cbz")
                saved = QImage(str(root / "out.png"))
                self.assertEqual(saved.convertToFormat(scene_img.format()), scene_img)
                with ZipFile(root / "out.cbz") as z:
                    self.assertEqual(QImage.fromData(z.read("0001.png")), saved)
            finally:
                view.close()
                p.close()
