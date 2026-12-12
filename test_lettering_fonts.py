import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFont, QImage, QRawFont
from PySide6.QtWidgets import QApplication

from app import Workbench
from canvas import render_page
from exports import export_page
from lettering_fonts import FONT_DIR, FONT_MENU, qt_family, register_fonts
from storage import Bubble, Project
from translation_advice_dialog import _suggested_family


class BundledFontsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_distributed_families_and_actual_glyphs(self):
        families = register_fonts()
        self.assertTrue(all(family in families for items in FONT_MENU.values() for _, family in items))
        rows = (
            ("简体中文", "dialogue", "你能写下来吗？", "Noto Sans CJK SC"),
            ("zh-Hant-HK", "dialogue", "唔該，等陣！", "Noto Sans CJK HK"),
            ("zh-TW", "serif", "「這句話……」", "Noto Serif CJK TC"),
            ("zh", "handwritten", "待会儿见。", "LXGW WenKai"),
            ("zh", "display", "喂！快回来！", "Smiley Sans"),
            ("ja", "dialogue", "「ねえ、待って！」", "Shippori Antique"),
            ("ko", "dialogue", "잠깐만요!", "Noto Sans CJK KR"),
            ("fr", "dialogue", "Hé, ça va ?", "Comic Neue"),
            ("hi", "handwritten", "ज़रा ठहरो।", "Kalam"),
            ("en", "display", "WHAM!", "Bangers"),
        )
        for language, style, text, expected in rows:
            with self.subTest(language=language, style=style):
                bubble = Bubble(1, 1, [], translation_language=language, translation=text)
                self.assertEqual(_suggested_family(bubble, style), expected)
                font = QRawFont.fromFont(QFont(expected))
                self.assertTrue(all(font.glyphIndexesForString(text)))
        for family in ("Comic Neue", "Noto Sans CJK SC"):
            font = QFont(family)
            font.setBold(True)
            raw = QRawFont.fromFont(font)
            self.assertEqual(raw.weight(), QFont.Weight.Bold)

    def test_expanded_families_draw_their_own_glyphs(self):
        register_fonts()
        examples = {
            "快回来！": ["ZCOOL KuaiLe", "ChillRoundF", "ZCOOL QingKe HuangYou",
                       "ZCOOL XiaoWei", "Zhi Mang Xing", "Ma Shan Zheng"],
            "我還留著那封信……": ["jf-openhuninn-2.1", "ChenYuluoyan 2.0", "Iansui"],
            "「ねえ、待って！」": ["Hachi Maru Pop", "Dela Gothic One", "Yomogi"],
            "잠깐, 기다려!": ["Jua", "Black Han Sans", "Nanum Pen"],
            "Wait!": ["Balsamiq Sans", "Creepster", "Special Elite", "Patrick Hand"],
            "สวัสดี": ["Mali"], "انتظر": ["Aref Ruqaa"],
        }
        for text, families in examples.items():
            for family in families:
                with self.subTest(family=family):
                    raw = QRawFont.fromFont(QFont(qt_family(family)))
                    self.assertTrue(raw.isValid() and all(raw.glyphIndexesForString(text)))
        xiaowei = QRawFont(str(FONT_DIR / "zcool-xiaowei/ZCOOLXiaoWei-Regular.ttf"), 16,
                           QFont.HintingPreference.PreferDefaultHinting)
        selected = QRawFont.fromFont(QFont(qt_family("ZCOOL XiaoWei")))
        self.assertEqual(selected.fontTable("name"), xiaowei.fontTable("name"))

    def test_menu_choice_round_trips_and_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "sample.comicproj"
            window = Workbench()
            try:
                project = Project.create(path)
                image = (Path(__file__).parent / "tests/fixtures/ocr-dialogue.png").read_bytes()
                page = project.add_page("page.png", image)
                bubble = project.add_bubble(page.id, [(5, 5), (220, 5), (220, 95), (5, 95)])
                project.update_bubble(replace(bubble, translation="快回来！"))
                window.use_project(project)
                window.select_region(bubble.id)
                group = window.bundled_font_menu.actions()[0].menu()
                next(a for a in group.actions() if a.data() == "ZCOOL XiaoWei").trigger()
                window.open_path(path)
                stored, = window.project.bubbles(page.id)
                self.assertEqual(stored.font_family, "ZCOOL XiaoWei")
                target = root / "page.png"
                export_page(window.project, page.id, target)
                actual = QImage(str(target)).convertToFormat(QImage.Format.Format_ARGB32)
                src = QImage.fromData(image)
                self.assertEqual(actual, render_page(src, [stored]))
                self.assertNotEqual(actual, render_page(src, [replace(stored, font_family="LXGW WenKai")]))
            finally:
                window.close()
