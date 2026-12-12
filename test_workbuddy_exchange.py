import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from translation_context import TranslationRequest
from workbuddy_exchange import WorkBuddyExchange, collect_workbuddy_replies, render_prompt


def request(ident, phrase):
    return TranslationRequest([ident], [
        {"role": "system", "content": "根据角色关系选择称呼。"},
        {"role": "user", "content": json.dumps({"dialogue": phrase, "target_ids": [ident]}, ensure_ascii=False)},
    ])


def answer(ident, text):
    return json.dumps({"translations": [{
        "id": ident, "text": text, "speaker": "Kai", "listener": "",
        "lettering": {"tone": "轻松", "style": "handwritten", "weight": "normal", "size_percent": 95,
                      "family": "LXGW WenKai", "font_reason": "用楷书表现好友间轻松的口吻。"},
    }]}, ensure_ascii=False)


class WorkBuddyExchangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.plan = SimpleNamespace(requests=[request(7, "Right, boss."), request(9, "Okay, Chief.")],
                                    language="简体中文", tier="fine")

    def test_render_and_clipboard_use_exact_current_batch(self):
        dlg = WorkBuddyExchange(None, self.plan)
        self.addCleanup(dlg.close)
        clipboard = Mock()
        with patch.object(QApplication, "clipboard", return_value=clipboard):
            dlg.batch.setCurrentIndex(1)
            dlg.copy_prompt()
            expected = render_prompt(self.plan.requests[1].messages)
            clipboard.setText.assert_called_once_with(expected)
            self.assertIn("仅在对话回复、不要调用工具或读写文件", expected)
            for message in self.plan.requests[1].messages:
                self.assertIn(message["content"], expected)
            self.assertNotIn("Right, boss.", expected)
            clipboard.text.return_value = answer(9, "好的，领班。")
            dlg.paste_reply()
            self.assertEqual(dlg.replies[9].texts, {9: "好的，领班。"})
            self.assertEqual(dlg.replies[9].details[9]["lettering"]["style"], "handwritten")

    def test_only_complete_valid_batches_enable_import_and_invalidating_an_edit(self):
        dlg = WorkBuddyExchange(None, self.plan)
        self.addCleanup(dlg.close)
        first = answer(7, "行啊，老大。")
        dlg.reply.setPlainText(first)
        self.assertFalse(dlg.submit.isEnabled())
        dlg.following.click()
        dlg.reply.setPlainText(first)
        self.assertIn("编号", dlg.status.text())
        self.assertFalse(dlg.submit.isEnabled())
        dlg.reply.setPlainText(answer(9, "好的，领班。"))
        self.assertTrue(dlg.submit.isEnabled())
        dlg.previous.click()
        self.assertEqual(dlg.reply.toPlainText(), first)
        dlg.reply.setPlainText('{"translations":[]}')
        self.assertFalse(dlg.submit.isEnabled())
        self.assertEqual(set(dlg.replies), {9})
        self.assertIn("遗漏", dlg.status.text())
        dlg.reply.setPlainText('{"translations":[{"id":7,"text":"行啊。"}]}')
        self.assertFalse(dlg.submit.isEnabled())
        self.assertIn("speaker", dlg.status.text())
        dlg.reply.setPlainText(first.replace("LXGW WenKai", "Noto Sans CJK JP"))
        self.assertFalse(dlg.submit.isEnabled())
        self.assertIn("family", dlg.status.text())
        dlg.reply.setPlainText(first)
        self.assertTrue(dlg.submit.isEnabled())

    def test_accept_and_cancel_through_modal_entry(self):
        def fill():
            dlg = self.app.activeModalWidget()
            for index, (ident, text) in enumerate([(7, "好，老大。"), (9, "好的，领班。")]):
                dlg.batch.setCurrentIndex(index)
                dlg.reply.setPlainText(answer(ident, text))
            dlg.submit.click()

        QTimer.singleShot(0, fill)
        replies = collect_workbuddy_replies(None, self.plan)
        self.assertEqual(replies[7].texts[7], "好，老大。")
        self.assertEqual(replies[9].texts[9], "好的，领班。")
        self.assertTrue(all(r.input_tokens is None and r.output_tokens is None for r in replies.values()))
        QTimer.singleShot(0, lambda: self.app.activeModalWidget().reject())
        self.assertIsNone(collect_workbuddy_replies(None, self.plan))
        self.plan.requests = []
        self.assertEqual(collect_workbuddy_replies(None, self.plan), {})
