import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from font_catalog import is_allowed_font, model_font_catalog, resolve_model_font
from lettering_fonts import FONT_MENU
from storage import Bubble


class ModelFontCatalogTests(unittest.TestCase):
    def test_catalog_uses_menu_names_and_region(self):
        menu_names = {f for entries in FONT_MENU.values() for _, f in entries}
        for language, region in (("zh-Hans", "SC"), ("zh-Hant", "TC"), ("zh-Hant-HK", "HK"),
                                 ("ja", "JP"), ("ko", "KR"), ("el", "SC"), ("", "SC")):
            families = [item["family"] for item in model_font_catalog(language)]
            self.assertEqual(len(families), 29)
            self.assertEqual(set(families), {f for f in menu_names if not f.startswith("Noto ") or f.endswith(region)})
        self.assertTrue(is_allowed_font("ZCOOL XiaoWei", "简体中文"))
        self.assertFalse(is_allowed_font("ZCOOL XiaoWei ", "简体中文"))
        self.assertFalse(is_allowed_font("Noto Sans CJK JP", "zh-Hant-TW"))
        self.assertFalse(is_allowed_font("Comic Sans MS"))
        self.assertTrue(is_allowed_font("Noto Sans CJK HK", "zh-Hant-HK"))
        self.assertTrue(is_allowed_font("Patrick Hand", "fr-CA"))
        self.assertEqual(model_font_catalog("ru")[0]["family"], "Balsamiq Sans")
        self.assertEqual(model_font_catalog("hi-IN")[0]["family"], "Kalam")

    def test_coverage_in_worker_without_graphics_context(self):
        sc = Bubble(1, 1, [], translation_language="zh-Hans", translation="写下来。")
        with ThreadPoolExecutor(2) as executor:
            self.assertEqual(executor.submit(resolve_model_font, sc, "ZCOOL XiaoWei").result(), "ZCOOL XiaoWei")
            self.assertEqual(executor.submit(resolve_model_font, replace(sc, font_bold=True), "Noto Sans CJK SC").result(),
                             "Noto Sans CJK SC")
        self.assertIsNone(resolve_model_font(replace(sc, translation="你好 สวัสดี"), "ZCOOL XiaoWei"))
        self.assertEqual(resolve_model_font(replace(sc, translation="BANG!"), "Bangers"), "Bangers")
        self.assertIsNone(resolve_model_font(sc, "Bangers"))
        ko = replace(sc, translation_language="ko", translation="잠깐…")
        self.assertEqual(resolve_model_font(ko, "Jua"), "Jua")  # Qt can supply the ellipsis.
        arbitrary = replace(sc, translation_language="custom language", translation="अक्षर")
        self.assertIsNone(resolve_model_font(arbitrary, "Bangers"))
        self.assertEqual(resolve_model_font(arbitrary, "Kalam"), "Kalam")
