import os
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QCoreApplication, QEvent, QIODevice
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from storage import Project
from translation_provider import ModelConfig
from variant_dialog import VariantDialog


class VariantDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.project = Project.create(Path(directory.name) / "story.comicproj")
        self.addCleanup(self.project.close)
        image = QImage(350, 170, QImage.Format.Format_RGB32)
        image.fill(QColor("lightblue"))
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buf, "PNG")
        page = self.project.add_page("01.png", bytes(buf.data()))
        bubble = self.project.add_bubble(page.id, [(30, 25), (190, 25), (190, 96), (30, 96)])
        bubble = replace(bubble, font_size=35, source="Boss, I've already marked that rope.", speaker="Jo")
        self.project.update_bubble(bubble)
        self.bubble = self.project.set_translation(bubble, "老板，那条绳子我之前就已经亲手给它做过记号了。",
                                                   "confirmed", "zh-Hans")
        self.short = "老板，那绳子我标过。"

    def dialog(self):
        bubble, = self.project.bubbles(self.bubble.page_id)
        d = VariantDialog(None, self.project, bubble)
        d.show()
        self.app.processEvents()
        def dispose():
            d.close()
            d.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(dispose)
        return d

    def test_switch_same_viewport_metrics_and_close_do_not_edit(self):
        d = self.dialog()
        focus = d.proof.mapToScene(d.proof.viewport().rect().center())
        full_fit = d.proof.lettering_fit(self.bubble.id)
        d.short.setPlainText(self.short)
        QTest.qWait(120)
        short_fit = d.proof.lettering_fit(self.bubble.id)
        self.assertGreater(short_fit.pixels, full_fit.pixels)
        self.assertEqual(d.short_metrics.text(), f"{short_fit.pixels} px · {short_fit.lines} 行")
        self.assertEqual(d.proof.mapToScene(d.proof.viewport().rect().center()), focus)
        d.full_radio.click()
        self.assertEqual(d.proof.lettering_fit(self.bubble.id), full_fit)
        d.reject()
        self.assertEqual(self.project.translation_variants(self.bubble).short, "")
        self.assertEqual(self.project.bubbles(self.bubble.page_id), [self.bubble])

    def test_candidate_save_adopt_and_restore_confirmed(self):
        d = self.dialog()
        d.short.setPlainText(self.short)
        d.save.click()
        self.assertFalse(d.generate.isEnabled())
        self.assertTrue(d.pair.short_manual)
        self.assertEqual(self.project.bubbles(self.bubble.page_id), [self.bubble])
        d.adopt.click()
        self.assertEqual(d.result(), d.DialogCode.Accepted)
        d2 = self.dialog()
        self.assertTrue(d2.short_radio.isChecked())
        self.assertEqual(d2.full.toPlainText(), self.bubble.translation)
        d2.full_radio.click()
        d2.adopt.click()
        used, = self.project.bubbles(self.bubble.page_id)
        self.assertEqual((used.translation, used.translation_state), (self.bubble.translation, "confirmed"))

    def test_late_api_reply_respects_manual_draft_and_closed_dialog(self):
        for close in (False, True):
            d = self.dialog()
            release = threading.Event()
            def wait_reply(*_):
                release.wait(2)
                return "模型候选"
            with patch("variant_dialog._api_config", return_value=ModelConfig("https://example.test", "test")), \
                    patch("variant_dialog.get_short", side_effect=wait_reply):
                d.request_candidate(True)
                self.assertIsNotNone(d._task)
                if close:
                    d.reject()
                else:
                    d.short.setPlainText(self.short)
                release.set()
                deadline = time.monotonic() + 3
                while d._task is not None and time.monotonic() < deadline:
                    QTest.qWait(10)
            self.assertIsNone(d._task)
            self.assertEqual(d.short.toPlainText(), "" if close else self.short)
            self.assertFalse(self.project.translation_variants(self.bubble).short)
            d.close()

    def test_trial_uses_saved_emphasis_and_warns_about_missing_glossary_term(self):
        self.project.save_translation_metadata({"reference_language": "zh-Hans", "glossary": [
            {"source": "mark", "target": "记号"}]})
        self.bubble = self.project.set_manual_emphasis(self.bubble, ((0, 2),))
        d = self.dialog()
        d.short.setPlainText(self.short)
        d.refresh()
        self.assertTrue(d.review_note.isVisible())
        self.assertIn("记号", d.review_note.text())
        saved_fit = d.proof.lettering_fit(self.bubble.id)
        d.adopt.click()
        used, = self.project.bubbles(self.bubble.page_id)
        self.assertEqual(used.emphasis, ((0, 2),))
        d2 = self.dialog()
        self.assertEqual(d2.proof.lettering_fit(self.bubble.id), saved_fit)

    def test_workbuddy_reply_for_old_chapter_notes_is_not_used(self):
        d = self.dialog()
        def external_reply(*_):
            self.project.save_translation_metadata({"chapter_summary": "后文明示这条绳是舞台机关。"})
            return self.short
        with patch("variant_dialog._workbuddy", side_effect=external_reply):
            d.request_candidate(False)
        self.assertEqual(d.short.toPlainText(), "")
        self.assertIn("上下文已经变化", d.status.text())
