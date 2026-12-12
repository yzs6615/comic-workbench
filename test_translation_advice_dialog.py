import os
import unittest
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QImage, QPainter
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLabel

from canvas import ComicCanvas, render_page
from storage import Bubble
from translation_advice_dialog import TranslationAdviceDialog, _font_group


class TranslationAdviceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # The Windows offscreen platform starts with an empty font database.
        if not QFontDatabase.families() and os.name == "nt":
            fonts = Path(os.environ["SystemRoot"]) / "Fonts"
            for file in ("arial.ttf", "arialbd.ttf"):
                handle = QFontDatabase.addApplicationFont(str(fonts / file))
                if handle >= 0:
                    cls.addClassCleanup(QFontDatabase.removeApplicationFont, handle)

    def setUp(self):
        self.bubble = Bubble(3, 2, [(1, 1), (180, 1), (180, 90), (1, 90)],
                             translation="One more!", speaker="Jo", font_size=24,
                             font_family="Arial" if "Arial" in QFontDatabase.families()
                             else QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont).family())
        self.advice = {"speaker": "Mia", "listener": "Vale", "base_font_size": 24,
                       "lettering": {"tone": "坚定", "style": "display", "weight": "bold", "size_percent": 125}}

    def dialog(self, bubble):
        result = TranslationAdviceDialog(None, bubble, self.advice)
        self.addCleanup(result.close)
        return result

    def test_adoption_is_explicit_and_only_fills_empty_roles(self):
        dialog = self.dialog(self.bubble)
        self.assertEqual(dialog.edited_bubble(), self.bubble)
        ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        self.assertFalse(ok.isEnabled())
        dialog.roles.setChecked(True)
        self.assertTrue(ok.isEnabled())
        roles = dialog.edited_bubble()
        self.assertEqual((roles.speaker, roles.listener), ("Jo", "Vale"))
        self.assertEqual((roles.font_size, roles.font_bold), (24, False))
        dialog.roles.setChecked(False)
        dialog.lettering.setChecked(True)
        applied = dialog.edited_bubble()
        self.assertEqual(applied.listener, "")
        self.assertEqual((applied.font_size, applied.font_bold), (30, True))
        self.assertIn(applied.font_family, QFontDatabase.families())
        again = self.dialog(applied)
        again.lettering.setChecked(True)
        self.assertEqual(again.edited_bubble(), applied)

    def test_unidentified_roles_and_regional_scripts(self):
        self.advice["listener"] = ""
        dialog = self.dialog(self.bubble)
        self.assertFalse(dialog.roles.isEnabled())
        self.assertEqual(_font_group("日本語", "東京"), "ja")
        self.assertEqual(_font_group("zh-Hant", "好"), "zh-tw")
        self.assertEqual(_font_group("", "明日ね"), "ja")
        self.assertEqual(_font_group("", "한국어!"), "ko")
        self.assertEqual(_font_group("ไทย", "สวัสดี"), "th")

    def test_try_alternate_font_before_accepting(self):
        dialog = self.dialog(self.bubble)
        dialog.family_choice.setCurrentText("Creepster")
        self.assertEqual(dialog.edited_bubble().font_family, self.bubble.font_family)
        dialog.lettering.setChecked(True)
        self.assertEqual(dialog.edited_bubble().font_family, "Creepster")

    def test_honors_model_family_reason_and_manual_protection(self):
        self.advice["lettering"].update(family="Creepster", font_reason="Jo 故意吓唬好友。")
        bubble = replace(self.bubble, translation_language="en")
        dialog = self.dialog(bubble)
        self.assertEqual(dialog.family_choice.currentText(), "Creepster")
        self.assertIn("Jo 故意吓唬好友。", [label.text() for label in dialog.findChildren(QLabel)])
        locked = self.dialog(replace(bubble, font_source="manual"))
        self.assertEqual(locked.family_choice.currentText(), bubble.font_family)
        self.assertNotEqual(locked.family_choice.findText("Creepster"), -1)
        chosen = replace(bubble, font_family="Creepster", font_source="model", font_base_size=24)
        confirm = self.dialog(chosen)
        confirm.lettering.setChecked(True)
        result = confirm.edited_bubble()
        self.assertEqual((result.font_source, result.font_base_size), ("manual", None))

    def test_missing_body_glyph_keeps_current_font(self):
        self.advice["lettering"].update(family="Creepster", font_reason="故作惊吓。")
        dialog = self.dialog(replace(self.bubble, translation="안녕?", translation_language="en"))
        self.assertEqual(dialog.family_choice.currentText(), self.bubble.font_family)
        self.assertEqual(dialog.family_choice.findText("Creepster"), -1)
        self.assertIn("字形核验", [label.text() for label in dialog.findChildren(QLabel)])

    def test_bold_changes_export_and_preview_refreshes_to_match(self):
        image = QImage(190, 100, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.white)
        canvas = ComicCanvas()
        self.addCleanup(canvas.close)
        canvas.set_page(image, [self.bubble])
        before = render_page(image, [self.bubble])
        bold = replace(self.bubble, font_bold=True)
        canvas.set_bubbles([bold])
        after = render_page(image, [bold])
        self.assertNotEqual(before, after)
        preview = QImage(image)
        with QPainter(preview) as painter:
            canvas.scene().render(painter)
        self.assertEqual(after, preview)
