import json
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from app import Workbench
from storage import Project
from gen_provider import ImageRefusal
from translation_dialog import TranslationDialog
from translation_provider import ModelReply
from workbuddy_exchange import WorkBuddyExchange


class TranslationWindowTests(unittest.TestCase):
    def wait_for_job(self, app, window):
        until = time.monotonic() + 15
        while window.job is not None and time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        self.assertIsNone(window.job)

    def test_translate_from_toolbar_save_reopen_and_protect_manual_edit(self):
        app = QApplication.instance() or QApplication([])
        fixture = Path(__file__).parent / "tests" / "fixtures" / "ocr-dialogue.png"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            window = Workbench()
            errors = []
            window.error = errors.append
            try:
                path = root / "test.comicproj"
                project = Project.create(path)
                page = project.add_page("one.png", fixture.read_bytes())
                region = project.add_bubble(page.id, [(10, 10), (250, 10), (250, 180)])
                project.update_bubble(replace(region, source="Sure thing, boss.", speaker="Kai", listener="Ren"))
                window.use_project(project)
                window.select_region(region.id)
                window.show()
                app.processEvents()
                settings = QSettings(str(root / "test.ini"), QSettings.Format.IniFormat)

                def run_dialog(dialog):
                    dialog.tier.setCurrentIndex(dialog.tier.findData("fine"))
                    dialog.channel.setCurrentIndex(dialog.channel.findData("workbuddy"))
                    dialog.submit()
                    return dialog.result()

                def exchange(dialog):
                    dialog.reply.setPlainText(json.dumps({"translations": [{
                        "id": region.id, "text": "得嘞，老大！", "speaker": "Kai", "listener": "Ren",
                        "lettering": {"style": "display", "weight": "bold", "size_percent": 110,
                                      "tone": "爽快、带点调侃", "family": "ChillRoundF",
                                      "font_reason": "熟人间用圆体显得轻快。"},
                    }]}, ensure_ascii=False))
                    dialog.submit.click()
                    return dialog.result()

                with patch("translation_dialog.QSettings", return_value=settings), \
                     patch.object(TranslationDialog, "exec", run_dialog), patch.object(WorkBuddyExchange, "exec", exchange):
                    window.translate_button.click()
                    self.wait_for_job(app, window)
                    self.assertEqual(errors, [])
                    self.assertEqual(window.translation.toPlainText(), "得嘞，老大！")
                    self.assertIn("机器草稿", window.translation_label.text())
                    self.assertEqual(project.translation_runs()[0]["tier"], "fine")
                    self.assertIsNone(project.translation_runs()[0]["input_tokens"])
                    self.assertTrue(window.advice_button.isEnabled())
                    self.assertTrue(window.font_bold.isChecked())
                    self.assertEqual((window.font_size.value(), window.regions[0].font_source,
                                      window.regions[0].font_family), (26, "model", "ChillRoundF"))
                    def accept_bold(parent, bubble, advice):
                        self.assertEqual((advice["speaker"], advice["listener"]), ("Kai", "Ren"))
                        return replace(bubble, font_bold=False, font_source="manual")
                    with patch("translation_advice_dialog.review_advice", accept_bold):
                        window.advice_button.click()
                    self.assertFalse(window.font_bold.isChecked())
                    self.assertTrue(window.auto_font_action.isEnabled())
                    window.auto_font_action.trigger()
                    self.assertEqual(window.regions[0].font_source, "default")
                    window.translation.setPlainText("好嘞，老大！")
                    self.assertFalse(window.advice_button.isEnabled())
                    window.open_path(path)
                    reopened, = window.project.bubbles(page.id)
                    self.assertEqual(reopened.translation_state, "manual")
                    self.assertFalse(reopened.font_bold)
                    dialog = TranslationDialog(window, window.project, page.id, region.id)
                    self.assertFalse(dialog.ok.isEnabled())
                    self.assertEqual(dialog.plan.skipped, 1)
            finally:
                window.close()

    def test_fourth_tier_reuses_manual_text_and_can_revert_one_generated_bubble(self):
        app = QApplication.instance() or QApplication([])
        fixture = Path(__file__).parent / "tests" / "fixtures" / "ocr-dialogue.png"
        with tempfile.TemporaryDirectory() as folder:
            window = Workbench()
            errors = []
            window.error = errors.append
            try:
                project = Project.create(Path(folder) / "ink.comicproj")
                page = project.add_page("page", fixture.read_bytes()).id
                for i, words in enumerate(("Wait!", "Go!")):
                    y = 20 + i * 70
                    region = project.add_bubble(page, [(10, y), (270, y), (270, y+64), (10, y+64)])
                    project.set_translation(region, words, "manual", "en")
                window.use_project(project)
                settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.Format.IniFormat)
                settings.setValue("language", "en")
                def choose(dialog):
                    dialog.scope.setCurrentIndex(dialog.scope.findData("page"))
                    dialog.tier.setCurrentIndex(dialog.tier.findData("generative"))
                    self.assertEqual(len(dialog.ink_targets), 2)
                    self.assertFalse(dialog.plan.requests)
                    self.assertTrue(dialog.channel.isHidden())
                    dialog.image_endpoint.setText("http://127.0.0.1/v1")
                    dialog.image_model.setText("test-image")
                    dialog.image_key.setText("test-memory-key")
                    dialog.submit()
                    return dialog.result()
                calls = []
                def generate(config, prompt, reference):
                    calls.append(config)
                    if len(calls) == 2:
                        raise ImageRefusal("test refusal")
                    return reference
                with patch("translation_dialog.QSettings", return_value=settings), patch.object(TranslationDialog, "exec", choose), \
                     patch("workbuddy_exchange.collect_workbuddy_replies", side_effect=AssertionError("unexpected chat")), \
                     patch("generative_jobs.generate_ink", side_effect=generate), \
                     patch("generative_jobs._ocr_language", return_value="en-US"), patch("generative_jobs.verify_ink"):
                    window.translate_button.click()
                    self.wait_for_job(app, window)
                self.assertFalse(errors)
                self.assertEqual(len(calls), 2)
                self.assertEqual(project.translation_runs(), [])
                first, second = project.bubbles(page)
                self.assertEqual((first.gen_mode, second.gen_mode), ("generated","local"))
                self.assertEqual((first.translation_state, second.translation_state), ("manual","manual"))
                window.select_region(first.id)
                self.assertNotIn("实际", window.lettering_status.text())
                self.assertIn("test-image", window.lettering_status.text())
                self.assertTrue(window.local_ink_action.isEnabled())
                window.local_ink_action.trigger()
                self.assertEqual(project.bubbles(page)[0].gen_mode, "local")
                window.select_region(second.id)
                self.assertIn("拒绝", window.lettering_status.text())
                self.assertFalse(any("test-memory-key" in str(settings.value(key)) for key in settings.allKeys()),
                                 "a key is never kept as plain text")
            finally:
                window.close()

    def test_fourth_tier_translates_missing_first_and_stops_if_text_service_fails(self):
        app = QApplication.instance() or QApplication([])
        fixture = Path(__file__).parent / "tests" / "fixtures" / "ocr-dialogue.png"
        with tempfile.TemporaryDirectory() as folder:
            window = Workbench()
            errors = []
            window.error = errors.append
            try:
                project = Project.create(Path(folder) / "chapter.comicproj")
                page = project.add_page("page", fixture.read_bytes()).id
                b = project.add_bubble(page, [(20, 30), (200, 30), (200, 120), (20,120)])
                project.update_bubble(replace(b, source="好。"))
                window.use_project(project)
                settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.Format.IniFormat)
                settings.setValue("language", "en")
                def choose(dialog):
                    dialog.tier.setCurrentIndex(dialog.tier.findData("generative"))
                    dialog.scope.setCurrentIndex(dialog.scope.findData("chapter"))
                    dialog.channel.setCurrentIndex(dialog.channel.findData("api"))
                    self.assertEqual(dialog.plan.tier, "fine")
                    self.assertEqual(set(dialog.plan.targets), {b.id})
                    self.assertEqual([item.id for item in dialog.ink_targets], [b.id])
                    self.assertFalse(dialog.api_box.isHidden())
                    dialog.endpoint.setText("http://127.0.0.1/v1")
                    dialog.model.setText("test-text")
                    dialog.image_endpoint.setText("http://127.0.0.1/v1")
                    dialog.image_model.setText("test-image")
                    dialog.submit()
                    return dialog.result()
                reply = ModelReply({b.id: "Fine."}, 10, 3, {b.id: {"speaker": "", "listener": "", "lettering": {
                    "style": "dialogue", "tone": "平静", "weight": "normal", "size_percent": 100,
                    "family": "Noto Sans CJK SC", "font_reason": "清晰"}}})
                with patch("translation_dialog.QSettings", return_value=settings), patch.object(TranslationDialog, "exec", choose), \
                     patch("translation_jobs.complete", side_effect=[ValueError("测试文字服务失败"), reply]), \
                     patch("generative_jobs.generate_ink", side_effect=ImageRefusal("test")) as generate, \
                     patch("generative_jobs._ocr_language", return_value="en-US"):
                    window.translate_button.click()
                    self.wait_for_job(app, window)
                    generate.assert_not_called()
                    self.assertEqual(project.bubbles(page)[0].translation, "")
                    self.assertIn("测试文字服务失败", errors[0])
                    window.translate_button.click()
                    self.wait_for_job(app, window)
                    generate.assert_called_once()
                saved, = project.bubbles(page)
                self.assertEqual((saved.translation, saved.translation_state, saved.gen_mode), ("Fine.", "machine", "local"))
                self.assertEqual(len(errors), 1)
            finally:
                window.close()
