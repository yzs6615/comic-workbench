import os
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF
from PySide6.QtGui import QFont, QPainterPath
from PySide6.QtWidgets import QApplication

import canvas
import storage
import vertical_layout as vl
from auto_dialogue import FoundDialogue
from dialogue_service import commit_found_dialogue
from lettering_fonts import FONT_MENU, qt_family, register_fonts
from storage import Project

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201b2a3a3e10000000049454e44ae426082")


def _ellipse(w, h):
    path = QPainterPath()
    path.addEllipse(QRectF(0, 0, w, h))
    return path


def _rect(w, h):
    path = QPainterPath()
    path.addRect(QRectF(0, 0, w, h))
    return path


def _fit(text, path, size=40, family="Noto Sans CJK SC", emphasis=()):
    return vl.fit_vertical_text(text, QFont(qt_family(family)), size, path, path.boundingRect(), emphasis=emphasis)


def _ink():
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QImage
    image = QImage(20, 20, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    image.setPixel(10, 10, 0xFF000000)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return data.data()


def _centre(piece):
    box = piece[1].boundingRect()
    return box.center().x(), box.center().y()


class VerticalLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        register_fonts()

    def test_columns_run_top_to_bottom_and_right_to_left_inside_the_balloon(self):
        path = _ellipse(260, 420)
        fit = _fit("石墨先生真是个怪人呢", path, 48)
        self.assertGreaterEqual(fit.columns, 2)
        self.assertEqual("".join(fit.text), "石墨先生真是个怪人呢")
        first, second, last = _centre(fit.pieces[0]), _centre(fit.pieces[1]), _centre(fit.pieces[-1])
        self.assertAlmostEqual(first[0], second[0], delta=3)        # 石 above 墨, in one column
        self.assertLess(first[1], second[1])
        self.assertGreater(first[0], last[0] + 30)                   # the first column is the rightmost
        for _raw, outline in fit.pieces:
            self.assertTrue(path.boundingRect().contains(outline.boundingRect()))

    def test_columns_end_at_the_punctuation_when_the_text_has_any(self):
        fit = _fit("啊，不是！抱歉，突然说这种话…", _ellipse(230, 520), 40)
        self.assertGreater(fit.columns, 1)
        for column in fit.text[:-1]:
            self.assertIn(column[-1], "，。！？…、")
        self.assertEqual("".join(fit.text), "啊，不是！抱歉，突然说这种话…")

    def test_without_punctuation_a_column_ends_between_words_not_inside_one(self):
        fit = _fit("相亲期间本来就要见很多人", _rect(150, 330), 40)
        self.assertEqual(fit.text, ["相亲期间本来", "就要见很多人"])
        self.assertEqual(vl._seam(*vl._units("期间", ())), vl.MID_BREAK)
        self.assertEqual(vl._seam(*vl._units("的人", ())), vl.SOFT_BREAK)
        self.assertEqual(vl._seam(*vl._units("现在", ())), vl.MID_BREAK)   # a word, not 现|在…
        self.assertEqual(vl._seam(*vl._units("我在", ())), vl.SOFT_BREAK)

    def test_words_found_by_segmentation_let_columns_break_between_them(self):
        self.assertIsNotNone(vl.jieba)

        def seams(text, fit):
            ends, at = [], 0
            for column in fit.text[:-1]:
                at += len(column)
                ends.append(at)
            self.assertEqual("".join(fit.text), text)
            return ends

        def whole(text, fit, *words):
            for word in words:
                start = text.index(word)
                self.assertFalse([e for e in seams(text, fit) if start < e < start + len(word)], (word, fit.text))

        # The tables alone know no seam in 说不定那样反而更好: 那样|反而 counted as inside a word.
        text = "说不定那样反而更好…"
        self.assertEqual(_fit(text, _rect(120, 260), 40).text, ["说不定那样", "反而更好…"])
        self.assertEqual(vl._Breaker(vl._units(text, ())).seam[5], vl.WORD_BREAK)
        self.assertEqual(vl._Breaker(vl._units(text, ())).seam[2], vl.MID_BREAK)     # 说不|定
        jieba, vl.jieba = vl.jieba, None
        try:
            self.assertEqual(vl._Breaker(vl._units(text, ())).seam[5], vl.MID_BREAK)
        finally:
            vl.jieba = jieba

        text = "今天一定要给两人这拖泥带水的关系…！"
        fit = _fit(text, _rect(170, 250), 40)
        whole(text, fit, "今天", "一定", "两人", "拖泥带水", "关系")
        # A particle never opens a column, a preposition never closes one, 时 stays with its phrase.
        fit = _fit("就连石墨先生喜欢的那位女性也是", _rect(200, 230), 40)
        whole("就连石墨先生喜欢的那位女性也是", fit, "石墨先生", "喜欢", "女性")
        for text in ("潮小姐明明是在认真找结婚对象的", "他看起来比在公司时柔和多了", "而是让石墨跟别的女人开心的样子被看到"):
            for size in (30, 40):
                fit = _fit(text, _rect(150, 220), size)
                for column in fit.text:
                    self.assertNotIn(column[0], "的了着吗呢吧时", fit.text)
                    self.assertNotIn(column[-1], "在跟让把被", fit.text)

    def test_no_column_opens_on_closing_punctuation_or_ends_on_an_opening_bracket(self):
        text = "「好」，他说：「走吧！」（笑）……真的？"
        for width, height in ((120, 260), (160, 300), (200, 240)):
            fit = _fit(text, _rect(width, height), 40)
            if fit is None:
                continue
            for k, column in enumerate(fit.text):
                if k:
                    self.assertNotIn(column[0], vl.CLOSING, fit.text)
                if k < len(fit.text) - 1:
                    self.assertNotIn(column[-1], vl.OPENING, fit.text)

    def test_punctuation_takes_its_vertical_form_in_every_chinese_font(self):
        families = {family for _label, family in FONT_MENU["简体中文"]}
        self.assertIn("ZCOOL XiaoWei", families)            # no 'vert' table: the Unicode forms stand in
        for family in sorted(families):
            fit = _fit("我，", _rect(80, 400), 60, family)
            self.assertIsNotNone(fit, family)
            ideograph, comma = _centre(fit.pieces[0]), _centre(fit.pieces[-1])
            # A vertical comma sits high on the right of its square; the horizontal one low on the left.
            self.assertGreater(comma[0] - ideograph[0], 6, family)
            self.assertLess(comma[1] - ideograph[1], 60 * .9, family)

    def test_quotes_dashes_and_latin(self):
        units = vl._units("“好”——第56话 HELLO", ())
        self.assertEqual([(u.text, u.kind) for u in units],
                         [("「", "upright"), ("好", "upright"), ("」", "upright"), ("——", "side"),
                          ("第", "upright"), ("56", "across"), ("话", "upright"), (" ", "space"), ("HELLO", "side")])
        self.assertEqual(units[3].em, 2.0)
        fit = _fit("第56话", _rect(80, 400), 50)
        self.assertEqual(fit.text, ["第56话"])
        number = fit.pieces[1][1].boundingRect()
        self.assertLess(number.width(), 50)                   # two digits across one column

    def test_a_strip_falls_back_to_lines(self):
        strip = _rect(620, 56)
        self.assertIsNone(_fit("第56话社长与对手", strip, 40))
        bubble = storage.Bubble(id=1, page_id=1, points=[(0, 0), (620, 0), (620, 56), (0, 56)],
                                translation="第56话社长与对手", font_family="Noto Sans CJK SC", font_size=40,
                                writing="vertical")
        _layouts, _origin, fit = canvas._plan_text(bubble, strip, strip.boundingRect())
        self.assertFalse(fit.columns)
        tall = _ellipse(260, 420)
        bubble = replace(bubble, points=[(0, 0), (260, 0), (260, 420), (0, 420)], translation="石墨先生真是个怪人呢")
        layouts, _origin, fit = canvas._plan_text(bubble, tall, tall.boundingRect())
        self.assertTrue(fit.columns and fit.complete)
        self.assertIsInstance(layouts, vl.VerticalText)
        _layouts, _origin, flat = canvas._plan_text(replace(bubble, writing="horizontal"), tall, tall.boundingRect())
        self.assertFalse(flat.columns)


class WritingStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "a.comicproj"
        self.project = Project.create(self.path)
        self.page = self.project.add_page("p.png", PNG)

    def tearDown(self):
        self.project.close()
        self.tmp.cleanup()

    def test_direction_is_stored_kept_and_switched(self):
        box = [(1, 1), (60, 1), (60, 60), (1, 60)]
        plain = self.project.add_bubble(self.page.id, box)
        tall = self.project.add_bubble(self.page.id, box, writing="vertical")
        self.assertEqual((plain.writing, tall.writing), ("horizontal", "vertical"))
        with self.assertRaises(ValueError):
            self.project.add_bubble(self.page.id, box, writing="diagonal")
        tall.translation = "你好"
        self.project.update_bubble(tall)
        self.assertEqual([b.writing for b in self.project.bubbles(self.page.id)], ["horizontal", "vertical"])
        self.project.update_bubble(replace(self.project.bubbles(self.page.id)[0], writing="vertical"))
        self.assertEqual(self.project.bubbles(self.page.id)[0].writing, "vertical")
        self.assertEqual(self.project.set_writing([plain.id, tall.id, plain.id], "horizontal"), [plain.id, tall.id])
        self.assertEqual(self.project.set_writing([plain.id], "horizontal"), [])
        with self.assertRaises(ValueError):
            self.project.set_writing([plain.id], "diagonal")

        # Generated lettering was drawn for lines: turning it to columns falls back to local lettering.
        generated = self.project.set_generated_lettering(self.project.bubbles(self.page.id)[1], _ink(), model="m")
        self.assertEqual(generated.gen_mode, "generated")
        self.project.set_writing([generated.id], "vertical")
        self.assertEqual(self.project.bubbles(self.page.id)[1].gen_mode, "local")

    def test_a_direction_chosen_by_hand_is_kept(self):
        box = [(1, 1), (60, 1), (60, 60), (1, 60)]
        bubble = self.project.add_bubble(self.page.id, box)
        self.project.update_bubble(replace(bubble, writing="vertical", writing_manual=True))
        stored = self.project.bubbles(self.page.id)[0]
        self.assertEqual((stored.writing, stored.writing_manual), ("vertical", True))
        self.project.set_writing([stored.id], "horizontal")      # a chapter-wide switch would skip it; storage
        self.assertTrue(self.project.bubbles(self.page.id)[0].writing_manual)   # keeps the mark either way

    def test_the_originals_direction_is_read_from_its_lines(self):
        import numpy as np
        import lettering_sizes

        def quad(cx, cy, w, h):
            return np.array([(cx - w, cy - h), (cx + w, cy - h), (cx + w, cy + h), (cx - w, cy + h)], np.float32)

        class Finder:
            def detect(self, image):
                return [], [(quad(50, 100, 10, 60), .9), (quad(80, 100, 10, 50), .9),      # two columns
                            (quad(250, 60, 60, 10), .9),                                  # a name, in a line
                            (quad(250, 160, 12, 12), .9)], None                           # a lone ！

        def square(x0, y0, x1, y1):
            return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]

        found = lettering_sizes.directions(Finder(), _ink(), {
            1: square(20, 20, 120, 190), 2: square(170, 40, 330, 80), 3: square(220, 130, 280, 190),
            4: square(340, 10, 390, 60)})
        self.assertEqual(found, {1: "vertical", 2: "horizontal", 3: "vertical"})   # 3 goes with the page
        self.assertEqual(lettering_sizes.directions(Finder(), b"not an image", {1: square(0, 0, 9, 9)}), {})

    def test_detection_follows_the_original_direction(self):
        found = [FoundDialogue([(1, 1), (60, 1), (60, 60), (1, 60)], "嬉しい", True, .9, True, 45.0),
                 FoundDialogue([(70, 70), (99, 70), (99, 99), (70, 99)], "Hi", False, .9, True)]
        commit_found_dialogue(self.project, self.page.id, 0, found)
        self.assertEqual([b.writing for b in self.project.bubbles(self.page.id)], ["vertical", "horizontal"])

    def test_older_projects_gain_the_column_as_lines(self):
        self.project.add_bubble(self.page.id, [(1, 1), (60, 1), (60, 60), (1, 60)])
        self.project.close()
        with sqlite3.connect(self.path) as db:              # a version 14 project, before directions
            db.execute("DROP TRIGGER invalidate_generated_lettering")
            db.execute("ALTER TABLE bubbles DROP COLUMN writing")
            db.execute(storage._generated_trigger(storage._GENERATED_INPUTS))
            db.execute("PRAGMA user_version=14")
        db.close()
        self.project = Project.open(self.path)
        self.assertEqual([b.writing for b in self.project.bubbles(self.page.id)], ["horizontal"])
        version = self.project._connection.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(version, storage.SCHEMA_VERSION)
        trigger = self.project._connection.execute(
            "SELECT sql FROM sqlite_master WHERE name='invalidate_generated_lettering'").fetchone()[0]
        self.assertIn("NEW.writing IS NOT OLD.writing", trigger)


if __name__ == "__main__":
    unittest.main()
