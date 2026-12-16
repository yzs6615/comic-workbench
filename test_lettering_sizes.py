import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QRawFont
from PySide6.QtWidgets import QApplication

import lettering_ink
import lettering_sizes
from auto_dialogue import GLYPH_TO_PIXELS, FoundDialogue, lettering_pixels
from canvas import _layout
from dialogue_service import commit_found_dialogue
from lettering_fonts import qt_family, register_fonts
from storage import Project

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201b2a3a3e10000000049454e44ae426082")


def _raw(family, bold=False, pixels=40):
    font = QFont(qt_family(family))
    font.setPixelSize(pixels)
    font.setBold(bold)
    layouts, _height, _width = _layout("永国我的", font, pixels, 1000)
    return layouts[0].glyphRuns()[0].rawFont()


def _ink(layouts, draw):
    image = QImage(320, 200, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.white)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        draw(painter)
    pixels = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)
    return pixels[:, :image.width(), 0] < 128


class EvenWeightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        register_fonts()

    def test_light_faces_are_thickened_toward_the_target_and_heavy_ones_left(self):
        serif = lettering_ink.added_stroke(_raw("Noto Serif CJK SC"))
        sans = lettering_ink.added_stroke(_raw("Noto Sans CJK SC"))
        sans_bold = lettering_ink.added_stroke(_raw("Noto Sans CJK SC", bold=True))
        heavy = lettering_ink.added_stroke(_raw("Dela Gothic One"))
        self.assertGreater(serif, sans)                 # the light serif needs the most help
        self.assertGreater(sans, 0.01)
        self.assertLessEqual(serif, lettering_ink.MOST_ADDED)
        self.assertLess(sans_bold, sans)                # bold already sits near its own target
        self.assertEqual(heavy, 0.0)
        self.assertEqual(lettering_ink.added_stroke(QRawFont()), 0.0)

    def test_outline_drawing_keeps_every_glyph_where_the_layout_put_it(self):
        font = QFont(qt_family("Noto Sans CJK SC"))
        # Unhinted, so the plain drawing rasterizes the same outlines draw_lettering strokes. Qt's default
        # hinting snaps the plain glyphs to the pixel grid on Linux (FreeType), which moves their ink away
        # from the outlines even though both are laid out in the same place.
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        layouts, _height, _width = _layout("石墨先生…\n再见Abc", font, 30, 260, ((2, 4),))
        origin = QPointF(20, 20)
        plain = _ink(layouts, lambda p: [p.setPen(QColor("#151515")), *(l.draw(p, origin) for l in layouts)])
        even = _ink(layouts, lambda p: lettering_ink.draw_lettering(p, layouts, origin))
        self.assertGreater(even.sum(), plain.sum())    # darker…
        self.assertGreater((plain & even).sum(), 0.97 * plain.sum())   # …over the very same glyphs
        rows = np.nonzero(even.any(axis=1))[0]
        plain_rows = np.nonzero(plain.any(axis=1))[0]
        self.assertLessEqual(abs(rows.min() - plain_rows.min()), 2)
        self.assertLessEqual(abs(rows.max() - plain_rows.max()), 2)


class OriginalSizeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = Project.create(Path(self.tmp.name) / "a.comicproj")
        self.page = self.project.add_page("p.png", PNG)

    def tearDown(self):
        self.project.close()
        self.tmp.cleanup()

    def test_detected_line_width_becomes_the_starting_size(self):
        self.assertIsNone(lettering_pixels(0))
        self.assertEqual(lettering_pixels(41), round(41 * GLYPH_TO_PIXELS))
        self.assertEqual(lettering_pixels(2), 10)
        self.assertEqual(FoundDialogue([(0, 0)], "x", True, 1.0, True).glyph, 0.0)   # older callers
        box = [(1, 1), (60, 1), (60, 60), (1, 60)]
        found = [FoundDialogue(box, "嬉しい", True, .9, True, 45.0),
                 FoundDialogue([(70, 70), (99, 70), (99, 99), (70, 99)], "え", True, .9, True)]
        result = commit_found_dialogue(self.project, self.page.id, 0, found)
        first, second = self.project.bubbles(self.page.id)
        self.assertEqual(result.added_ids, [first.id, second.id])
        self.assertEqual((first.font_size, first.font_source), (36, "default"))   # a default, not a choice
        self.assertEqual((second.font_size, second.font_source), (24, "default"))
        with self.assertRaises(ValueError):
            self.project.add_bubble(self.page.id, box, 0)

    def test_measuring_keeps_hand_sizes_and_the_models_relative_size(self):
        box = [(1, 1), (60, 1), (60, 60), (1, 60)]
        made = [self.project.add_bubble(self.page.id, box) for _ in range(3)]
        for bubble in (made[0], made[2]):
            bubble.translation = "你好"
            self.project.update_bubble(bubble)
        plain, model, manual = self.project.bubbles(self.page.id)
        manual.font_size = 30
        self.project.update_bubble(manual)                       # a size chosen by hand
        details = {"speaker": "", "listener": "", "lettering": {
            "tone": "", "style": "dialogue", "weight": "normal", "size_percent": 120, "family": "Noto Sans CJK SC",
            "font_reason": "", "emphasis": []}}
        model = self.project.set_translation(model, "你好", "machine", "zh-Hans")   # as a translation run does
        self.project.set_translation_advice(model, details, base_font_size=24)
        model = self.project.apply_model_lettering(self.project.bubbles(self.page.id)[1], "Noto Sans CJK SC", False, 29)
        self.assertEqual((model.font_size, model.font_base_size, model.font_source), (29, 24, "model"))

        changed = self.project.set_lettering_base(plain, 36)
        self.assertEqual(changed, {"size": 36, "changed": True,
                                   "before": {"size": 24, "base": None, "adviceBase": None}})
        self.assertIsNone(self.project.set_lettering_base(self.project.bubbles(self.page.id)[2], 36))
        moved = self.project.set_lettering_base(model, 40)
        self.assertEqual(moved["size"], 48)                     # 120% of the measured 40
        plain, model, manual = self.project.bubbles(self.page.id)
        self.assertEqual((plain.font_size, plain.font_source), (36, "default"))
        self.assertEqual((model.font_size, model.font_base_size, model.font_source), (48, 40, "model"))
        self.assertEqual(manual.font_size, 30)
        self.assertEqual(self.project.get_translation_advice(model)["base_font_size"], 40)
        self.assertEqual(self.project.set_lettering_base(model, 40), {"size": 48, "changed": False})

        # Put back, but not over a size changed again since.
        self.assertTrue(self.project.restore_lettering_size(model, 48, moved["before"]))
        model = self.project.bubbles(self.page.id)[1]
        self.assertEqual((model.font_size, model.font_base_size, model.font_source), (29, 24, "model"))
        self.assertEqual(self.project.get_translation_advice(model)["base_font_size"], 24)
        plain.font_size = 50
        self.project.update_bubble(plain)
        self.assertFalse(self.project.restore_lettering_size(plain, 36, changed["before"]))
        self.assertEqual(self.project.bubbles(self.page.id)[0].font_size, 50)

    def test_measure_reads_the_lines_inside_each_region(self):
        class Finder:
            def detect(self, image):
                def quad(x0, y0, x1, y1):
                    return np.array([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], np.float32)
                # Two columns 40 wide in the first region, one 50 wide outside everything.
                return [], [(quad(10, 10, 50, 90), .9), (quad(60, 10, 100, 90), .9), (quad(300, 10, 350, 90), .9)], None

        image = QImage(400, 120, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        data = bytes(_png(image))
        sizes = lettering_sizes.measure(Finder(), data, {
            1: [(0, 0), (120, 0), (120, 110), (0, 110)], 2: [(150, 0), (250, 0), (250, 110), (150, 110)]})
        self.assertEqual(sizes, {1: lettering_pixels(40)})
        self.assertEqual(lettering_sizes.measure(Finder(), b"not an image", {1: [(0, 0), (1, 0), (1, 1)]}), {})


def _png(image):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return data.data()


if __name__ == "__main__":
    unittest.main()
