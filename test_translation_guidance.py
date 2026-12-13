"""Local translation setup and keyboard guidance. Never send a request."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt, QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from test_flow_tools import chapter
from test_workbuddy_exchange import request, answer
from translation_dialog import TranslationDialog
from workbuddy_exchange import WorkBuddyExchange


class TranslationGuidanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.settings = QSettings(str(Path(root) / "prefs.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch("translation_dialog.QSettings", return_value=self.settings))
        self.enterContext(patch("translation_dialog.secret_store.unseal", return_value=""))
        self.project, self.pages, self.lines = chapter(root)
        self.addCleanup(self.project.close)

    def dialog(self, scope="chapter"):
        w = TranslationDialog(None, self.project, self.pages[1], self.lines[2], scope=scope)
        self.addCleanup(w.close)
        w.show()
        self.app.processEvents()
        return w

    def test_keyboard_setup_and_actionable_missing_model(self):
        w = self.dialog()
        self.assertIn("复制", w.destination.text())
        self.assertIn("返回画布", w.count.text())
        w.scope.setFocus()
        for field in (w.target, w.tier, w.channel):
            QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab)
            self.assertIs(self.app.focusWidget(), field)
            self.assertTrue(field.accessibleName())
        w.channel.setCurrentIndex(w.channel.findData("api"))
        self.assertIn("模型名称", w.issue.text())
        w.ok.click()
        self.assertTrue(w.model.hasFocus())
        self.assertFalse(w.result())
        w.model.setText("fake")
        self.assertIn("127.0.0.1:11434", w.destination.text())
        QTest.keyClick(w.model, Qt.Key.Key_Return)
        self.assertFalse(w.result())
        self.assertFalse(self.settings.contains("channel"))

    def test_compact_destination_is_visible_and_never_echoes_invalid_url(self):
        for key, value in (("channel", "api"), ("model", "fake"),
                           ("endpoint", "https://text.example.org:8080/v1")):
            self.settings.setValue(key, value)
        w = self.dialog()
        self.assertTrue(w.compact)
        self.assertIn("text.example.org:8080", w.destination.text())
        w.expand()
        w.endpoint.setText("https://text.example.org/?key=mocked-secret")
        self.assertNotIn("mocked-secret", w.destination.text() + w.issue.text())
        w.ok.click()
        self.assertTrue(w.endpoint.hasFocus())
        self.assertFalse(w.result())
        w.endpoint.setText("https://text.example.org/v1")
        w.key.setText("invalid key")
        w.ok.click()
        self.assertTrue(w.key.hasFocus())
        self.assertFalse(w.result())

    def test_no_request_explains_why_and_image_only_identifies_recipient(self):
        w = self.dialog()
        w.scope.setCurrentIndex(w.scope.findData("page"))
        self.project.set_translation(self.project.bubbles(self.pages[1])[0], "手写", "manual", "zh-Hans")
        w.refresh()
        self.assertFalse(w.ok.isEnabled())
        self.assertFalse(w.preview_button.isEnabled())
        self.assertIn("换个范围", w.destination.text())
        w.tier.setCurrentIndex(w.tier.findData("generative"))
        w.ok.click()
        self.assertTrue(w.image_endpoint.hasFocus())
        self.assertFalse(w.result())
        w.image_endpoint.setText("https://ink.example.org/v1")
        w.image_model.setText("mock")
        self.assertTrue(w.channel.isHidden())
        self.assertIn("ink.example.org", w.destination.text())
        self.assertIn("参考图", w.destination.text())
        self.assertNotIn("WorkBuddy", w.destination.text())

    def test_workbuddy_returns_focus_to_the_reply_and_guides_to_missing_batch(self):
        plan = SimpleNamespace(requests=[request(7, "Hi!"), request(9, "Hey!")],
                               language="简体中文", tier="quick")
        w = WorkBuddyExchange(None, plan)
        self.addCleanup(w.close)
        w.show()
        self.app.processEvents()
        self.assertTrue(w.copy_button.hasFocus())
        with patch.object(QApplication, "clipboard") as clipboard:
            w.copy_button.click()
            self.assertTrue(w.reply.hasFocus())
            clipboard.return_value.text.return_value = answer(7, "嗨")
            w.paste_reply()
            self.assertIn("第 2 批", w.status.text())
            self.assertFalse(w.submit.isEnabled())
            w.following.click()
            clipboard.return_value.text.return_value = answer(9, "嘿")
            w.paste_reply()
            self.assertIn("使用全部译文", w.status.text())
            self.assertTrue(w.submit.isEnabled())
