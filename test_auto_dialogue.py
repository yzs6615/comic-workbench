import math
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

import auto_dialogue as ad
import manga_reader
from storage import Project

FIXTURE = Path(__file__).parent / "tests" / "fixtures" / "ja-vertical-page.png"
EXPECTED = ["まだ終わってないよ！", "行こうか先輩", "どうしてここにいるの？", "ちょっと待って"]
JOINED = Path(__file__).parent / "tests" / "fixtures" / "ja-joined-page.png"
JOINED_EXPECTED = ["ゲームの発売日だ！", "よく眠れそう～", "あの～話してください", "可愛いですね"]
MARKS = Path(__file__).parent / "tests" / "fixtures" / "ja-marks-page.png"
MARKS_EXPECTED = ["もしかして「バイト」で何か…？", "じゃあ練習しよぉ～（ほんと）"]
LEAK = Path(__file__).parent / "tests" / "fixtures" / "ja-leak-page.png"
MODELS = not ad.missing_models()
MANGA_OCR = MODELS and not manga_reader.missing_models()


class GeometryTests(unittest.TestCase):
    def test_manga_reading_order_is_rows_then_right_to_left(self):
        boxes = [(100, 100, 200, 300),   # top left
                 (600, 80, 700, 320),    # top right
                 (500, 700, 650, 900),   # lower right
                 (120, 760, 300, 820)]   # lower left, overlaps the lower right row
        self.assertEqual(ad.reading_order(boxes), [1, 0, 2, 3])

    def test_join_keeps_cjk_tight_and_spaces_latin(self):
        self.assertEqual(ad._join(["まだ終わって", "ないよ！"]), "まだ終わってないよ！")
        self.assertEqual(ad._join(["WAIT", "FOR", "ME!"]), "WAIT FOR ME!")

    def test_box_overlap_uses_smaller_box(self):
        self.assertAlmostEqual(ad.box_overlap((0, 0, 10, 10), (0, 0, 100, 100)), 1.0)
        self.assertEqual(ad.box_overlap((0, 0, 10, 10), (20, 20, 30, 30)), 0.0)

    def test_vertical_column_becomes_a_row_of_upright_cells(self):
        column = np.full((200, 40, 3), 255, np.uint8)
        for i in range(4):          # four square 28 px "glyphs"; the second has two strokes like 「こ」
            top = 8 + i * 46
            if i == 1:
                column[top:top + 8, 6:34] = 0
                column[top + 20:top + 28, 6:34] = 0
            else:
                column[top:top + 28, 6:34] = 0
        row = ad.stack_vertical(column)
        self.assertGreater(row.shape[1], row.shape[0] * 3)
        dark_columns = (row.min(axis=(0, 2)) < 128).astype(int)
        glyphs = int(np.sum(np.diff(np.concatenate([[0], dark_columns])) == 1))
        self.assertEqual(glyphs, 4)


class TextTidyTests(unittest.TestCase):
    def test_vertical_punctuation_slips_are_undone(self):
        self.assertEqual(ad.tidy_text("有給を：", True), "有給を…")
        self.assertEqual(ad.tidy_text("それ・-.--何度目", True), "それ何度目")
        self.assertEqual(ad.tidy_text("、え…", True), "え…")
        self.assertEqual(ad.tidy_text("そりゃもう…。", True), "そりゃもう…")

    def test_long_vowel_and_one_are_told_apart_by_context(self):
        self.assertEqual(ad.tidy_text("ー緒に", True), "一緒に")
        self.assertEqual(ad.tidy_text("ゲ一ム", True), "ゲーム")
        self.assertEqual(ad.tidy_text("社長ー！", True), "社長ー！")
        self.assertEqual(ad.tidy_text("嫌なー日", True), "嫌な1日")
        self.assertEqual(ad.tidy_text("ケーキー個", True), "ケーキー個")

    def test_real_punctuation_is_kept(self):
        for text in ("そんな――", "Win-Win", "すごーい", "週1、2日"):
            self.assertEqual(ad.tidy_text(text, True), text)

    def test_marks_alone_are_not_dialogue(self):
        self.assertFalse(ad.meaningful("!:."))
        self.assertTrue(ad.meaningful("え"))


class LanguageTests(unittest.TestCase):
    def test_kana_mark_a_page_as_japanese(self):
        self.assertTrue(ad.japanese(["まだ終わってないよ！", "社長！"]))
        self.assertFalse(ad.japanese(["你还没走吗？", "社长！"]))
        self.assertFalse(ad.japanese(["WAIT FOR ME!"]))
        self.assertFalse(ad.japanese(["社長！"]))     # too little to tell: PP-OCR's reading stands

    def test_manga_ocr_dots_and_marks_are_tidied(self):
        self.assertEqual(manga_reader._tidy("まだ.... 終わって ない!?"), "まだ…終わってない！？")
        self.assertEqual(manga_reader._tidy("あ・・・・・・"), "あ……")
        self.assertEqual(manga_reader._tidy("しよぉ~(ほんと)"), "しよぉ～（ほんと）")

    def test_manga_ocr_may_repeat_words_but_not_loop(self):
        self.assertEqual(manga_reader._loop(list(range(5)) + [1, 2] * 5), 0)    # 「大丈夫大丈夫」 and longer runs stay
        self.assertEqual(manga_reader._loop([7] * 5), 0)
        self.assertEqual(manga_reader._loop([1, 2] * 6), 8)                    # six times over: a loop

    def test_unsure_characters_take_ppocrs_reading(self):
        tokens = [("サ", 0.99), ("イ", 1.0), ("ス", 0.4), ("っ", 0.9), ("て", 1.0)]
        self.assertEqual(ad.merge_readings(tokens, "サイズって"), "サイズって")
        self.assertEqual(ad.merge_readings([("こ", 1.0), ("い", 1.0), ("っ", 0.84)], "こいつ"), "こいっ")
        self.assertEqual(ad.merge_readings([("へ", 0.3)], "S"), "へ")           # PP-OCR's stray letters stay out
        self.assertEqual(ad.merge_readings([("重", 0.9), ("温", 0.3), ("だ", 1.0)], "だ"), "重温だ")


class SidewaysMarkTests(unittest.TestCase):
    """Vertical text turns ー 〜 … on their side; 「く」「し」「1」「！」 stay upright."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtGui import QGuiApplication
        from lettering_fonts import qt_family, register_fonts

        cls.app = QGuiApplication.instance() or QApplication([])
        register_fonts()
        cls.family = qt_family("Noto Sans CJK JP")

    def glyph(self, ch: str, size: int, sideways: bool) -> np.ndarray:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QFont, QImage, QPainter

        image = QImage(80, 80, QImage.Format.Format_Grayscale8)
        image.fill(255)
        painter = QPainter(image)
        font = QFont(self.family)
        font.setPixelSize(size)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(0, 0, 0))
        painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, ch)
        painter.end()
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(80, image.bytesPerLine())[:, :80]
        if sideways:
            pixels = np.rot90(pixels, -1)
        ink = pixels < 128
        rows = np.nonzero(ink.any(axis=1))[0]
        return ink[rows.min():rows.max() + 1]

    def test_sideways_marks_are_turned_back_and_upright_glyphs_kept(self):
        for size in (24, 32):
            for ch in "くし1り！いっ":
                self.assertFalse(ad._sideways(self.glyph(ch, size, False), size), (ch, size))
            for ch in "ー〜…‥―":
                self.assertTrue(ad._sideways(self.glyph(ch, size, True), size), (ch, size))


class BracketShapeTests(unittest.TestCase):
    """Vertical text sets 「」『』（） as ┐ └ and arches; strokes of 「こ」「さ」「へ」 must not pass for them."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtGui import QGuiApplication
        from lettering_fonts import register_fonts

        cls.app = QGuiApplication.instance() or QApplication([])
        register_fonts()

    def ink(self, family: str, ch: str, size: int, bold: bool) -> np.ndarray:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QFont, QImage, QPainter
        from lettering_fonts import qt_family

        image = QImage(96, 96, QImage.Format.Format_Grayscale8)
        image.fill(255)
        painter = QPainter(image)
        font = QFont(qt_family(family))
        font.setPixelSize(size)
        font.setBold(bold)
        painter.setFont(font)
        painter.setPen(QColor(0, 0, 0))
        painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, ch)
        painter.end()
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(96, image.bytesPerLine())[:, :96]
        return pixels < 195     # the reader's own ink threshold: 60 levels darker than the paper

    def test_vertical_brackets_are_known_by_shape(self):
        for family in ("Noto Sans CJK JP", "Noto Serif CJK JP"):
            for bold in (False, True):
                for size in (24, 32, 40):
                    column = round(size * 0.95)
                    for vertical, bracket in zip("﹁﹂﹃﹄︵︶", "「」『』（）"):
                        self.assertEqual(ad._bracket(self.ink(family, vertical, size, bold), column), bracket,
                                         (family, bold, size, vertical))

    def test_kana_and_their_strokes_are_not_brackets(self):
        for family in ("Noto Sans CJK JP", "Noto Serif CJK JP"):
            for bold in (False, True):
                for size in (24, 32, 40):
                    column = round(size * 0.95)
                    for ch in "こさへヘ一フてとくつしコニ二ーマヲラう":
                        glyph = self.ink(family, ch, size, bold)
                        for piece in [glyph] + [glyph[a:b] for a, b in ad._runs(glyph.any(axis=1))]:
                            self.assertIsNone(ad._bracket(piece, column), (family, bold, size, ch))


class CellReadingTests(unittest.TestCase):
    """What a stacked column's cells say overrides what the recogniser read there."""

    @staticmethod
    def row(*cells):
        """Cells side by side, 40 px each, with the x where each character is read."""
        built = [ad.Cell(40 * i, 40 * i + 40, size, mark, shift) for i, (size, mark, shift) in enumerate(cells)]
        return built, [40 * i + 20.0 for i in range(len(cells))]

    def test_small_kana_by_size_and_place(self):
        cells, xs = self.row((36, None, 0.0), (29, None, 0.06))
        self.assertEqual(ad.fit_cells("まあ", xs, cells, 36.0), "まぁ")
        self.assertEqual(ad.fit_cells("じや", xs, cells, 36.0), "じゃ")
        centred, xs = self.row((36, None, 0.0), (29, None, 0.0))
        self.assertEqual(ad.fit_cells("えっ", xs, centred, 36.0), "えっ")    # small but centred: left alone
        self.assertEqual(ad.fit_cells("まあ", xs, centred, 36.0), "まあ")
        full, xs = self.row((36, None, 0.0), (37, None, 0.0))
        self.assertEqual(ad.fit_cells("やっ", xs, full, 36.0), "やつ")
        self.assertEqual(ad.fit_cells("じゃ", xs, full, 36.0), "じや")

    def test_small_ya_yu_yo_only_follow_i_row_kana(self):
        cells, xs = self.row((36, None, 0.0), (29, None, 0.07))
        self.assertEqual(ad.fit_cells("だよ", xs, cells, 36.0), "だよ")     # narrow 「よ」 at the end of a sentence
        self.assertEqual(ad.fit_cells("だょ", xs, cells, 36.0), "だよ")
        self.assertEqual(ad.fit_cells("しょ", xs, cells, 36.0), "しょ")

    def test_unknown_size_changes_nothing(self):
        cells, xs = self.row((36, None, 0.0), (29, None, 0.06))
        self.assertEqual(ad.fit_cells("まあ", xs, cells, 0.0), "まあ")

    def test_brackets_replace_or_fill_in_what_was_read(self):
        cells, xs = self.row((0, "「", 0.0), (36, None, 0.0), (36, None, 0.0), (0, "」", 0.0), (36, None, 0.0))
        self.assertEqual(ad.fit_cells("コバイーで", xs, cells, 36.0), "「バイ」で")
        self.assertEqual(ad.fit_cells("バイで", [xs[1], xs[2], xs[4]], cells, 36.0), "「バイ」で")

    def test_kana_are_compared_within_one_lettering_size(self):
        big, big_xs = self.row((40, None, 0.0), (40, None, 0.0), (40, None, 0.0))
        small, small_xs = self.row((24, None, 0.0), (24, None, 0.0), (24, None, 0.0))
        sizes = ad.kana_sizes([("かなた", big_xs, big), ("ごにょ", small_xs, small)])
        self.assertEqual(sizes, [40.0, 24.0])


class LeakTests(unittest.TestCase):
    """A balloon whose border has a gap runs on into the artwork; the balloon itself is cut free."""

    def shapes(self):
        balloon = np.zeros((400, 400), np.uint8)
        cv2.ellipse(balloon, (200, 120), (90, 100), 0, 0, 360, 1, -1)
        leaked = balloon.copy()
        cv2.rectangle(leaked, (190, 210), (214, 250), 1, -1)        # the gap in the border
        cv2.fillPoly(leaked, [np.array([[60, 245], [340, 245], [380, 390], [20, 390]], np.int32)], 1)
        return balloon, leaked, (160, 60, 240, 180)

    def test_a_leak_is_told_from_a_balloon(self):
        balloon, leaked, box = self.shapes()
        self.assertFalse(ad.DialogueFinder.leaks(balloon, box, 36))
        self.assertTrue(ad.DialogueFinder.leaks(leaked, box, 36))

    def test_the_balloon_is_cut_free_of_its_leak(self):
        balloon, leaked, box = self.shapes()
        sealed = ad.DialogueFinder.seal(leaked, box, 36)
        self.assertIsNotNone(sealed)
        x, y, w, h = cv2.boundingRect(sealed)
        self.assertTrue(105 <= x <= 115 and 15 <= y <= 25 and y + h <= 235, (x, y, w, h))

    def test_a_balloon_open_to_its_panel_through_a_narrow_break_is_trimmed(self):
        # A thought balloon in an empty white panel: its border breaks for 4 px, so the balloon and
        # the panel background are one white area, as convex as the panel itself.
        page = np.zeros((600, 520), np.uint8)
        page[20:580, 20:500] = 1
        cv2.ellipse(page, (300, 220), (120, 160), 0, 0, 360, 0, 4)
        page[216:220, 170:190] = 1                                  # the break, on the left
        box = (250, 130, 350, 300)
        self.assertFalse(ad.DialogueFinder.leaks(page, box, 36), "the joined area looks like one balloon")
        kept = ad.DialogueFinder.trim_spill(page, box, 36)
        x, y, w, h = cv2.boundingRect(kept)
        self.assertTrue(176 <= x <= 186 and 58 <= y <= 66 and x + w <= 424 and y + h <= 384, (x, y, w, h))
        outline = ad.DialogueFinder.balloon(page, box, 36)
        x0, y0, x1, y1 = ad.polygon_box(outline)
        self.assertTrue(x0 >= 170 and y0 >= 55 and x1 <= 425 and y1 <= 385, (x0, y0, x1, y1))

    def test_a_column_of_text_beside_the_gap_stays_with_its_balloon(self):
        balloon, _leaked, _box = self.shapes()
        leaked = balloon.copy()
        cv2.rectangle(leaked, (230, 200), (254, 250), 1, -1)        # the gap, at the foot of the right column
        cv2.fillPoly(leaked, [np.array([[60, 245], [340, 245], [380, 390], [20, 390]], np.int32)], 1)
        for top in range(70, 200, 16):                               # glyph strokes down that column
            leaked[top:top + 10, 238:241] = 0
            leaked[top + 4:top + 7, 230:250] = 0
        lines = [(160, 60, 190, 205), (192, 60, 222, 205), (225, 60, 255, 205)]
        sealed = ad.DialogueFinder.seal(leaked, (160, 60, 255, 205), 36, lines)
        self.assertIsNotNone(sealed)
        contours, _ = cv2.findContours(sealed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        outline = np.zeros_like(sealed)
        cv2.drawContours(outline, contours, -1, 1, cv2.FILLED)
        self.assertGreater(outline[70:200, 230:250].mean(), 0.95, "the column is not cut away with the leak")
        x, y, w, h = cv2.boundingRect(sealed)
        self.assertLessEqual(y + h, 260, "what leaked out below is")

    def test_a_balloon_with_a_thin_tail_and_short_text_is_left_whole(self):
        page = np.zeros((600, 600), np.uint8)
        cv2.ellipse(page, (300, 250), (170, 190), 0, 0, 360, 1, -1)
        cv2.fillPoly(page, [np.array([[290, 430], [306, 430], [330, 560]], np.int32)], 1)   # the tail
        box = (280, 220, 320, 280)                                      # a short shout in a big balloon
        self.assertIs(ad.DialogueFinder.trim_spill(page, box, 36), page)

    def test_open_background_is_not_carved_into_a_balloon(self):
        page = np.ones((900, 900), np.uint8)
        page[0, :] = page[-1, :] = page[:, 0] = page[:, -1] = 0
        # Dark artwork close round the text leaves only narrow white passages out of the open panel.
        page[300:420, 300:380] = 0
        page[300:420, 470:560] = 0
        self.assertIsNone(ad.DialogueFinder.balloon(page, (400, 380, 450, 520), 36))
        balloon, leaked, box = self.shapes()
        self.assertIsNotNone(ad.DialogueFinder.balloon(leaked, box, 36))


class PlainOutlineTests(unittest.TestCase):
    """Lettering without a balloon is boxed round its own lines, not round a corner of the art."""

    def test_columns_of_unequal_length_are_stepped_round(self):
        columns = [np.array([[x0, 100], [x0 + 30, 100], [x0 + 30, bottom], [x0, bottom]], np.float32)
                   for x0, bottom in ((100, 400), (135, 300), (170, 200))]
        box = ad.plain_outline(columns, 8, (1000, 1000))
        outline = np.asarray(ad.hug_lines(columns, 8, box), np.float32)
        below_short_column = (185, 350)
        self.assertGreater(cv2.pointPolygonTest(np.asarray(box, np.float32), below_short_column, False), 0)
        self.assertLess(cv2.pointPolygonTest(outline, below_short_column, False), 0, "a face there stays clear")
        for inside in ((115, 390), (150, 290), (185, 190)):
            self.assertGreater(cv2.pointPolygonTest(outline, inside, False), 0)

    def test_lines_far_apart_keep_their_box(self):
        lines = [np.array([[100, 100], [130, 100], [130, 400], [100, 400]], np.float32),
                 np.array([[400, 100], [430, 100], [430, 200], [400, 200]], np.float32)]
        self.assertIsNone(ad.hug_lines(lines, 8, ad.plain_outline(lines, 8, (1000, 1000))))


class ArtworkLetteringTests(unittest.TestCase):
    """Horizontal lettering on the art of a vertical page: speech, or a title, sign or print."""

    def test_titles_signs_and_print_are_artwork_and_shouts_are_speech(self):
        art = ad.DialogueFinder.on_artwork
        self.assertTrue(art("第1話はじまり", False, False, True, 60, 36), "large and plain: a title")
        self.assertTrue(art("休憩室", False, False, True, 51, 36), "a sign on a door")
        self.assertFalse(art("誰かたおれてるぞー！", False, False, True, 62, 36), "a shout ends on a mark")
        self.assertFalse(art("うままー", False, False, True, 150, 36), "a hiragana drawl is said")
        self.assertTrue(art("パーティー", False, False, True, 60, 36), "a katakana word on a sign ends in ー too")
        self.assertFalse(art("それで、", False, False, True, 40, 36), "lettering of the usual size is speech")
        self.assertTrue(art("NO CAT NO LIFE", False, False, True, 28, 36), "print on a T-shirt")
        self.assertTrue(art("20:30", False, False, True, 36, 36), "a clock")
        self.assertFalse(art("NO CAT", False, True, True, 28, 36), "in a balloon it is said")
        self.assertFalse(art("HELLO", False, False, False, 28, 36), "a horizontal page writes this way")
        self.assertFalse(art("WOW", True, False, True, 28, 36))


class LineReachTests(unittest.TestCase):
    """Widely spaced hand lettering: the line head stops short, the text mask goes on."""

    def column(self):
        ink = np.zeros((400, 200), np.uint8)
        for top in (50, 100, 140, 180, 220, 300):      # characters 30 px tall, gaps of 10–20 px and one of 50
            ink[top:top + 30, 90:120] = 1
        return ink

    def test_a_line_takes_in_characters_just_past_its_ends(self):
        ink = self.column()
        self.assertEqual(ad.DialogueFinder.extend_line((88, 100, 122, 250), ink, True), (88, 50, 122, 250))

    def test_a_wide_gap_or_another_line_stops_it(self):
        ink = self.column()
        grown = ad.DialogueFinder.extend_line((88, 100, 122, 250), ink, True)
        self.assertEqual(grown[3], 250)                    # 50 px is past 0.7 glyph: 300 stays out
        blocked = ad.DialogueFinder.extend_line((88, 100, 122, 250), ink, True, [(85, 45, 125, 85)])
        self.assertEqual(blocked[1], 100)
        beside = ad.DialogueFinder.extend_line((88, 100, 122, 250), ink, True, [(20, 45, 60, 85)])
        self.assertEqual(beside[1], 50)

    def test_horizontal_lines_grow_sideways(self):
        ink = self.column().T.copy()
        self.assertEqual(ad.DialogueFinder.extend_line((100, 88, 250, 122), ink, False), (50, 88, 250, 122))


class SlantTests(unittest.TestCase):
    """Lettering drawn at a slant on the artwork: boxes lean with it and keep off one another."""

    LEANING = np.array([[709, 860], [670, 724], [705, 714], [744, 849]], np.float32)   # 16 degrees

    @staticmethod
    def rect(x0, y0, x1, y1):
        return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], np.float32)

    def test_slant_and_size_of_a_line_box(self):
        self.assertAlmostEqual(ad.quad_slant(self.LEANING), -16.0, delta=0.5)
        self.assertEqual(ad.quad_slant(self.rect(10, 10, 40, 200)), 0.0)
        self.assertAlmostEqual(ad.quad_glyph(self.LEANING), 36.5, delta=1)

    def test_upright_lettering_keeps_a_square_box_and_slanted_lettering_leans(self):
        self.assertEqual(ad.plain_outline([self.rect(10, 10, 50, 200)], 6, (500, 500)),
                         [(4.0, 4.0), (56.0, 4.0), (56.0, 206.0), (4.0, 206.0)])
        leaning = ad.plain_outline([self.LEANING], 8, (1191, 1664))
        self.assertAlmostEqual(ad.quad_slant(leaning), -16.0, delta=0.5)
        inside = np.asarray(leaning, np.float32).reshape(-1, 1, 2)
        for x, y in self.LEANING:
            self.assertGreater(cv2.pointPolygonTest(inside, (float(x), float(y)), True), 7)

    def test_a_slanted_line_grows_along_its_own_slant(self):
        ink = np.zeros((400, 400), np.uint8)
        angle = math.radians(16)
        for step in range(6):           # characters 30 px apart down a column leaning 16 degrees
            cx, cy = 150 + step * 34 * math.sin(angle), 60 + step * 34 * math.cos(angle)
            cv2.circle(ink, (round(cx), round(cy)), 13, 1, -1)
        start, end = np.array([150, 60]), np.array([150, 60]) + 5 * 34 * np.array([math.sin(angle), math.cos(angle)])
        across = np.array([math.cos(angle), -math.sin(angle)]) * 15
        along = (end - start) / 5
        head = start + along * 1.6, end - along * 1.6      # the head saw only the middle characters
        quad = np.array([head[0] - across, head[0] + across, head[1] + across, head[1] - across], np.float32)
        grown = ad.DialogueFinder.extend_quad(quad, ink, True)
        self.assertIsNotNone(grown)
        self.assertAlmostEqual(ad.quad_slant(grown), ad.quad_slant(quad), delta=1)
        ys = grown[:, 1]
        self.assertLess(ys.min(), 60 + 5)
        self.assertGreater(ys.max(), end[1] - 5)

    def test_a_white_rim_round_lettering_is_no_balloon(self):
        gray = np.full((300, 300), 90, np.uint8)               # screentone night sky
        cv2.rectangle(gray, (122, 62), (158, 238), 255, -1)     # white rim 2 px round the strokes
        for top in range(64, 236, 44):
            cv2.rectangle(gray, (124, top), (156, top + 36), 20, -1)
        rim = [(122, 62), (158, 62), (158, 238), (122, 238)]
        self.assertTrue(ad.DialogueFinder.halo(gray, rim, (124, 64, 156, 236), 32))
        balloon = np.full((300, 300), 90, np.uint8)
        cv2.ellipse(balloon, (140, 150), (50, 115), 0, 0, 360, 255, -1)
        for top in range(64, 236, 44):
            cv2.rectangle(balloon, (124, top), (156, top + 36), 20, -1)
        points = cv2.ellipse2Poly((140, 150), (50, 115), 0, 0, 360, 10).tolist()
        self.assertFalse(ad.DialogueFinder.halo(balloon, points, (124, 64, 156, 236), 32))

    def test_leaning_lettering_is_read_stood_upright(self):
        image = np.full((300, 300), 255, np.uint8)
        quad = cv2.boxPoints(((150, 150), (30, 160), 16)).astype(np.float32)
        cv2.fillPoly(image, [np.round(quad).astype(np.int32)], 0)
        crop = ad.upright_crop(image, quad, ad.quad_slant(quad), 0)
        self.assertAlmostEqual(crop.shape[0], 161, delta=3)
        self.assertAlmostEqual(crop.shape[1], 31, delta=3)
        self.assertLess(float(crop[3:-3, 3:-3].mean()), 40)

    def test_pieces_of_one_line_join_and_neighbours_part(self):
        def entry(*quads, balloon=False):
            quads = [self.rect(*q) for q in quads]
            box = (min(q[:, 0].min() for q in quads), min(q[:, 1].min() for q in quads),
                   max(q[:, 0].max() for q in quads), max(q[:, 1].max() for q in quads))
            return [0, quads, box, 30.0, [(0, 0), (1, 0), (1, 1)] if balloon else None, balloon]
        kept = ad.DialogueFinder.join_plain(
            [entry((100, 100, 130, 300)), entry((115, 120, 150, 280)),   # one column, read twice
             entry((160, 100, 190, 300)),                               # its neighbour, 10 px off
             entry((400, 100, 430, 300), balloon=True)], (600, 600))
        self.assertEqual(len(kept), 3)
        self.assertEqual(len(kept[0][1]), 2)
        self.assertEqual(kept[2][4], [(0, 0), (1, 0), (1, 1)])
        self.assertLessEqual(ad.shared_area(kept[0][4], kept[1][4]), 1.0)

    def test_a_plain_box_gives_way_to_a_balloon(self):
        plain = [0, [self.rect(100, 200, 160, 400)], (100, 200, 160, 400), 40.0, None, False]
        balloon = [1, [self.rect(150, 60, 260, 190)], (150, 60, 260, 190), 40.0,
                   [(140, 40), (280, 40), (280, 230), (140, 230)], True]
        kept = ad.DialogueFinder.join_plain([plain, balloon], (600, 600))
        self.assertLessEqual(ad.drawn_overlap(kept[0][4], kept[1][4]), 1)
        inside = np.asarray(kept[0][4], np.float32).reshape(-1, 1, 2)
        self.assertGreaterEqual(cv2.pointPolygonTest(inside, (110.0, 210.0), False), 0)
        self.assertGreaterEqual(cv2.pointPolygonTest(inside, (130.0, 390.0), False), 0)


class GroupingTests(unittest.TestCase):
    def test_vertical_lines_read_column_by_column(self):
        def quad(x0, y0, x1, y1):
            return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], np.float32)
        # Right column broken into two pieces, then the left column.
        quads = [quad(100, 10, 130, 200), quad(150, 120, 180, 200), quad(150, 10, 180, 110)]
        self.assertEqual(ad.line_order(quads, True), [2, 1, 0])

    def test_furigana_beside_a_column_is_dropped(self):
        def quad(x0, y0, x1, y1):
            return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], np.float32)
        body = [quad(100, 10, 140, 200), quad(50, 10, 90, 200)]
        ruby = quad(142, 10, 156, 80)
        self.assertEqual(len(ad.drop_ruby(body + [ruby], True)), 2)
        self.assertEqual(len(ad.drop_ruby(body, True)), 2)

    def test_joined_balloons_meet_at_the_neck(self):
        shape = np.zeros((100, 220), np.uint8)
        cv2.ellipse(shape, (60, 50), (55, 45), 0, 0, 360, 1, -1)
        cv2.ellipse(shape, (160, 50), (55, 45), 0, 0, 360, 1, -1)
        seeds = np.where(shape > 0, 0, -1).astype(np.int32)
        seeds[45:55, 55:65] = 1
        seeds[45:55, 155:165] = 2
        grown = ad.flood(cv2.distanceTransform(shape, cv2.DIST_L2, 5), seeds)
        left = np.nonzero((grown == 1).any(axis=0))[0]
        right = np.nonzero((grown == 2).any(axis=0))[0]
        self.assertTrue(100 <= left.max() <= 118 and 102 <= right.min() <= 120, (left.max(), right.min()))


@unittest.skipUnless(MODELS, "需要 models/ctd 与 models/ppocr 中的模型文件")
class FinderTests(unittest.TestCase):
    reader = "ppocr"

    @classmethod
    def setUpClass(cls):
        cls.finder = ad.shared_finder()
        cls.image = ad.image_to_bgr(FIXTURE.read_bytes())

    def setUp(self):
        previous, self.finder.reader = self.finder.reader, self.reader
        self.addCleanup(setattr, self.finder, "reader", previous)

    def test_finds_vertical_japanese_in_reading_order(self):
        found = self.finder.find(self.image)
        self.assertEqual([item.text for item in found], EXPECTED)
        self.assertTrue(all(item.in_balloon for item in found))
        self.assertEqual([item.vertical for item in found], [True, True, True, False])

    def test_balloon_outline_covers_the_bubble_not_the_panel(self):
        first = self.finder.find(self.image)[0]
        x0, y0, x1, y1 = ad.polygon_box(first.points)
        # The fixture's first balloon is the ellipse (560, 70, 250, 330) plus a tail.
        self.assertTrue(550 <= x0 <= 575 and 60 <= y0 <= 85 and 795 <= x1 <= 815, (x0, y0, x1, y1))
        self.assertLess(y1, 470)

    def test_existing_regions_are_skipped(self):
        first = self.finder.find(self.image)[0]
        rest = self.finder.find(self.image, [ad.polygon_box(first.points)])
        self.assertEqual([item.text for item in rest], EXPECTED[1:])

    def test_joined_balloons_furigana_and_sentence_breaks(self):
        found = self.finder.find(ad.image_to_bgr(JOINED.read_bytes()))
        self.assertEqual([item.text.replace("〜", "～") for item in found], JOINED_EXPECTED)
        self.assertTrue(all(item.in_balloon for item in found))
        first, second = (ad.polygon_box(item.points) for item in found[:2])
        # The joined pair (ellipses 500..770 and 250..520 across) is cut near the neck at x ≈ 510.
        self.assertTrue(490 <= first[0] <= 530 and 490 <= second[2] <= 530, (first, second))

    def test_brackets_and_small_kana(self):
        found = self.finder.find(ad.image_to_bgr(MARKS.read_bytes()))
        self.assertEqual([item.text.replace("〜", "～") for item in found], MARKS_EXPECTED)

    def test_leaking_balloon_and_lettering_on_the_artwork(self):
        found = self.finder.find(ad.image_to_bgr(LEAK.read_bytes()))
        texts = [item.text for item in found]
        # The author's credit, lettered large and sideways on the art of a vertical page, is not speech.
        self.assertEqual(texts, ["まさか本当に？", "そんな感じかな", "第1話はじまり"])
        leaked = found[1]
        self.assertTrue(leaked.in_balloon)
        x0, y0, x1, y1 = ad.polygon_box(leaked.points)
        # The balloon is the ellipse (150, 120, 260, 330); the shirt below it reaches y = 760.
        self.assertTrue(140 <= x0 <= 160 and 400 <= x1 <= 420 and y1 <= 470, (x0, y0, x1, y1))

    def test_reads_a_hand_drawn_region(self):
        region = [(520, 700), (820, 700), (820, 1040), (520, 1040)]
        self.assertEqual(ad.read_region(self.finder, self.image, region), "どうしてここにいるの？")
        self.assertEqual(ad.read_region(self.finder, self.image, [(500, 500), (560, 500), (560, 560)]), "")


@unittest.skipUnless(MANGA_OCR, "需要 models/mangaocr 中的 manga-ocr 模型")
class MangaFinderTests(FinderTests):
    """The same pages, each block read in one go by manga-ocr."""
    reader = "manga"

    def test_japanese_pages_go_to_manga_ocr_by_themselves(self):
        self.finder.reader = "auto"
        tokens = [("ま", 0.9), ("だ", 0.9)]
        with patch.object(manga_reader.MangaReader, "read_tokens", autospec=True, return_value=tokens) as read:
            found = self.finder.find(self.image)
        self.assertEqual(read.call_count, len(EXPECTED))
        self.assertEqual([item.text for item in found], ["まだ"] * len(EXPECTED))

    def test_a_lost_manga_ocr_reading_gives_way_to_ppocr(self):
        self.finder.reader = "auto"
        tokens = [("無", 0.2), ("戦", 0.3), ("場", 0.4)] + [("ま", 0.95)] * 7    # a quarter unsure
        with patch.object(manga_reader.MangaReader, "read_tokens", autospec=True, return_value=tokens):
            found = self.finder.find(self.image)
        self.assertEqual([item.text for item in found], EXPECTED)


@unittest.skipUnless(MODELS, "需要 models/ctd 与 models/ppocr 中的模型文件")
class WorkbenchAutoDialogueTests(unittest.TestCase):
    def setUp(self):
        from app import Workbench

        self.app = QApplication.instance() or QApplication([])
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.window = Workbench()
        self.addCleanup(self.window.close)
        self.errors = []
        self.window.error = self.errors.append
        self.window.auto_import_action.blockSignals(True)
        self.window.auto_import_action.setChecked(True)
        self.window.auto_import_action.blockSignals(False)
        self.project = Project.create(Path(self.folder.name) / "auto.comicproj")
        self.window.use_project(self.project)
        self.window.show()

    def wait(self, attribute, seconds=90):
        end = time.monotonic() + seconds
        while getattr(self.window, attribute) is not None and time.monotonic() < end:
            QTest.qWait(20)
        self.assertIsNone(getattr(self.window, attribute))
        self.assertFalse(self.errors, self.errors)

    def test_import_finds_dialogue_on_every_page_without_duplicates(self):
        pages = [Path(self.folder.name) / f"p{i}.png" for i in (1, 2)]
        for page in pages:
            page.write_bytes(FIXTURE.read_bytes())
        with patch.object(QFileDialog, "getOpenFileNames", return_value=([str(p) for p in pages], "")):
            self.window.import_images()
        self.wait("job")
        self.wait("auto_job")
        for page in self.project.pages():
            bubbles = self.project.bubbles(page.id)
            self.assertEqual([b.source for b in bubbles], EXPECTED)
            self.assertTrue(all(b.source_origin == "ocr" for b in bubbles))
        self.assertIn("自动识别", self.window.region_list.itemText(1))
        self.assertIn("新增 8 处", self.window.statusBar().currentMessage())

        self.window.find_dialogue(None)
        self.wait("auto_job")
        self.assertEqual(sum(len(self.project.bubbles(p.id)) for p in self.project.pages()), 8)

    def test_stop_ends_the_batch_early(self):
        ids = [self.project.add_page(f"p{i}.png", FIXTURE.read_bytes()).id for i in range(6)]
        self.window.reload_pages(ids[0])
        self.window.find_dialogue(ids)
        self.window.stop_auto_dialogue()
        self.wait("auto_job")
        self.assertIn("已停止", self.window.statusBar().currentMessage())
        done = sum(1 for page_id in ids if self.project.bubbles(page_id))
        self.assertLess(done, len(ids))


if __name__ == "__main__":
    unittest.main()
