"""Lettering on open artwork, leaning phone messages and line ends inside words."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PySide6.QtCore import QPointF
from PySide6.QtGui import QFont, QPainterPath, QPolygonF
from PySide6.QtWidgets import QApplication

import auto_dialogue as ad
import canvas
import vertical_layout as vl
from lettering_fonts import qt_family, register_fonts

F = ad.DialogueFinder


def turned_rect(x0, y0, x1, y1, matrix):
    return ad.turned([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], matrix).astype(np.float32)


class OpenBackgroundTest(unittest.TestCase):
    def test_lettering_beside_a_figure_on_the_open_panel_background_is_no_balloon(self):
        # Two columns at the left edge of a white background that runs on round the figure.
        background = np.zeros((700, 560), np.uint8)
        background[20:680, 20:540] = 1
        self.assertTrue(F.open_background(background, (30, 150, 178, 544), 71))
        outline = F.balloon(background, (30, 150, 178, 544), 71)
        self.assertTrue(F.open_outline(outline, (30, 150, 178, 544), 71))

    def test_a_balloon_and_a_caption_on_a_plain_panel_are_kept(self):
        balloon = np.zeros((400, 400), np.uint8)
        cv2.ellipse(balloon, (200, 200), (120, 150), 0, 0, 360, 1, -1)
        self.assertFalse(F.open_background(balloon, (150, 110, 250, 290), 36))
        caption = np.zeros((300, 500), np.uint8)
        caption[10:277, 10:480] = 1
        caption[60:277, 10:130] = 0                      # the figure the caption sits beside
        self.assertFalse(F.open_background(caption, (233, 41, 366, 223), 41.7))


class LeaningMessageTest(unittest.TestCase):
    ANGLE = 12.0

    def page(self):
        """Five lines of a message leaning 12°: the text mask and the boxes the line head drew."""
        upright = np.zeros((400, 400), np.uint8)
        lengths = (170, 180, 160, 120, 190)
        for k, length in enumerate(lengths):
            top = 100 + 34 * k
            upright[top:top + 22, 105:105 + length] = 1
        matrix = cv2.getRotationMatrix2D((200, 200), self.ANGLE, 1.0)
        ink = cv2.warpAffine(upright, matrix, (400, 400), flags=cv2.INTER_NEAREST)
        lumped = turned_rect(95, 88, 305, 270, matrix)                       # over four lines and more
        last = turned_rect(98, 100 + 34 * 4 - 8, 302, 100 + 34 * 4 + 30, matrix)
        return ink, [(lumped, 0.8), (last, 0.9)]

    def test_lines_lumped_into_one_box_are_found_again_one_by_one(self):
        ink, lines = self.page()
        found = F.restack_slanted(lines, ink, True)
        self.assertEqual(len(found), 5)
        slant = ad.quad_slant(lines[1][0])
        centers = []
        for quad, score in found:
            self.assertAlmostEqual(ad.quad_slant(quad), slant, delta=1.5)
            self.assertFalse(F.orientation(quad))
            self.assertTrue(26 <= ad.quad_glyph(quad) <= 40, ad.quad_glyph(quad))
            self.assertEqual(score, 0.9)
            centers.append(quad.mean(axis=0))
        back = cv2.invertAffineTransform(cv2.getRotationMatrix2D((200, 200), self.ANGLE, 1.0))
        for k, (x, y) in enumerate(ad.turned(centers, back)):      # stood upright again: the rows
            self.assertAlmostEqual(y, 111 + 34 * k, delta=3)

    def test_lines_that_are_already_apart_are_left_as_they_are(self):
        ink, _ = self.page()
        matrix = cv2.getRotationMatrix2D((200, 200), self.ANGLE, 1.0)
        lines = [(turned_rect(98, 100 + 34 * k - 6, 302, 100 + 34 * k + 28, matrix), 0.9) for k in range(5)]
        self.assertEqual(F.restack_slanted(lines, ink, True), lines)

    def test_level_lettering_is_never_restacked(self):
        ink = np.zeros((300, 300), np.uint8)
        ink[50:250, 50:250] = 1
        square = np.array([[40, 40], [260, 40], [260, 260], [40, 260]], np.float32)
        line = np.array([[40, 100], [260, 100], [260, 140], [40, 140]], np.float32)
        lines = [(square, 0.8), (line, 0.8)]
        self.assertEqual(F.restack_slanted(lines, ink, True), lines)


class LeanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def path(points):
        path = QPainterPath()
        path.addPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
        path.closeSubpath()
        return path

    def bubble(self, writing="horizontal"):
        return type("Bubble", (), {"writing": writing})()

    def test_a_leaning_message_box_leans_its_lines(self):
        matrix = cv2.getRotationMatrix2D((300, 300), -12, 1.0)      # turned 12° clockwise on the page
        box = self.path(turned_rect(200, 220, 400, 380, matrix).tolist())
        self.assertAlmostEqual(canvas.text_lean(self.bubble(), box), 12, delta=0.5)

    def test_balloons_level_boxes_and_columns_stay_level(self):
        matrix = cv2.getRotationMatrix2D((300, 300), -12, 1.0)
        box = self.path(turned_rect(200, 220, 400, 380, matrix).tolist())
        self.assertEqual(canvas.text_lean(self.bubble("vertical"), box), 0.0)
        oval = QPainterPath()
        oval.addEllipse(100, 100, 200, 140)
        self.assertEqual(canvas.text_lean(self.bubble(), oval), 0.0)
        level = self.path([(10, 10), (210, 10), (210, 110), (10, 110)])
        self.assertEqual(canvas.text_lean(self.bubble(), level), 0.0)
        nudged = cv2.getRotationMatrix2D((300, 300), -2, 1.0)        # a box drawn a little askew by hand
        self.assertEqual(canvas.text_lean(self.bubble(), self.path(turned_rect(200, 220, 400, 380, nudged).tolist())), 0.0)


class WordWrapTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        register_fonts()
        cls.font = QFont(qt_family("Noto Sans CJK SC"))

    def lines(self, text, width):
        layouts, _height, _width = canvas._layout(text, self.font, 25, width)
        out = []
        for layout, paragraph in zip(layouts, text.split("\n")):
            units = paragraph.encode("utf-16-le")
            for i in range(layout.lineCount()):
                line = layout.lineAt(i)
                out.append(units[2 * line.textStart():2 * (line.textStart() + line.textLength())].decode("utf-16-le"))
        return out

    def test_a_line_ends_between_words(self):
        self.assertEqual(self.lines("泉，晚上好", 100), ["泉，", "晚上好"])
        for line in self.lines("对不起！突然发了那么大胆的照片……我只是想让你开心……", 170):
            self.assertFalse(line.startswith(("…", "！", "的")), line)

    def test_inside_words_marks_breaks_within_words_and_before_clinging_words(self):
        inside = vl.inside_words("石墨先生说的")
        self.assertIn(1, inside)                # 石 / 墨
        self.assertIn(2, inside)                # 石墨 / 先生
        self.assertIn(5, inside)                # 说 / 的
        self.assertEqual(vl.inside_words("OK"), set())

    def test_text_with_characters_beyond_the_basic_plane_keeps_every_character(self):
        self.assertEqual("".join(self.lines("再来🙂真的\n真的再来", 65)), "再来🙂真的真的再来")


if __name__ == "__main__":
    unittest.main()
