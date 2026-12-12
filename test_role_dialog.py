import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from dataclasses import replace
from shutil import copyfile
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QPointF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog

from role_dialog import RoleDialog, WorkBuddyRoleExchange
from role_vision import parse_roles
from storage import Project
from translation_provider import ModelConfig


class RoleWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        sample = Path(__file__).parent / "样例/长短译文校对/排练场-长短译文.comicproj"
        self.project = Project.open(copyfile(sample, self.root / "roles.comicproj"))
        self.addCleanup(self.project.close)
        self.page = self.project.pages()[0].id
        self.dlg = RoleDialog(self.project, self.page)
        self.addCleanup(self.dispose)
        self.a, self.b = self.dlg.request.bubbles
        self.before = self.project.bubbles(self.page)

    def dispose(self):
        self.dlg.close()
        self.dlg.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def reply(self):
        return json.dumps({"roles": [
            {"id": b.id, "offscreen": True,
             "speaker": {"name": b.listener, "confidence": "low", "evidence": "尾巴伸出画面。"},
             "listener": {"name": "", "confidence": "unknown", "evidence": "同框两人均未回头。"}}
            for b in self.dlg.request.bubbles]}, ensure_ascii=False)

    def test_model_never_replaces_manual_choices_or_unknown_listener(self):
        dialog = self.dlg
        dialog.fields[1].setCurrentText("工作台外的观众")
        dialog.receive(parse_roles(self.reply(), dialog.request), "")
        self.assertEqual(dialog.changes, {self.a.id: (self.a.speaker, "工作台外的观众")})
        self.assertIn("待判断", dialog.items[self.a.id].text(2))
        self.assertIn("同框", dialog.proposals[1].text())
        self.assertFalse(dialog.use_buttons[1].isVisibleTo(dialog))
        self.assertIn("画外音", dialog.voice.text())
        dialog.use_buttons[0].click()
        self.assertEqual(dialog.changes[self.a.id], (self.a.listener, "工作台外的观众"))
        dialog.table.setCurrentItem(dialog.items[self.b.id])
        self.assertEqual(dialog.fields[0].currentText(), self.b.speaker)
        dialog.table.setCurrentItem(dialog.items[self.a.id])
        self.assertEqual(dialog.fields[1].currentText(), "工作台外的观众")
        dialog.reset_line()
        self.assertEqual(dialog.changes, {})
        dialog.fields[1].setCurrentText("")
        dialog.apply.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.changes, {self.a.id: (self.a.speaker, "")})
        self.assertEqual(self.project.bubbles(self.page), self.before)

    def test_anchor_picture_and_workbuddy_roundtrip(self):
        d = self.dlg
        original_png = d.request.image_png
        d.anchor.click()
        with patch.object(QInputDialog, "getItem", return_value=("灯光师", True)):
            d.page_clicked(QPointF(57, 89))
        self.assertIn("灯光师", d.request.names)
        self.assertIn('"x":57,"y":89', d.request.prompt)
        self.assertNotEqual(d.request.image_png, original_png)
        box = WorkBuddyRoleExchange(d.request, d)
        path = self.root / "numbered.png"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            box.save_image()
        self.assertEqual(path.read_bytes(), d.request.image_png)
        box.copy_image()
        self.assertFalse(self.app.clipboard().image().isNull())
        box.copy_prompt()
        self.assertEqual(self.app.clipboard().text(), d.request.prompt)
        box.reply.setPlainText('{"roles":[]}')
        box.validate_reply()
        self.assertIsNone(box.answers)
        self.assertIn("遗漏", box.status.text())
        box.reply.setPlainText(self.reply())
        box.validate_reply()
        self.assertEqual(set(box.answers), set(d.originals))
        d.receive(box.answers, "")
        d.remove_anchor()
        self.assertEqual(d.answers, {})
        self.assertEqual(d.request.image_png, original_png)
        self.assertEqual(self.project.bubbles(self.page), self.before)

    def test_async_arrival_keeps_drafts_and_stale_context_is_ignored(self):
        d = self.dlg
        cfg = ModelConfig("http://localhost:1234", "vision")
        answers = parse_roles(self.reply(), d.request)
        with patch("role_dialog._api_config", return_value=cfg), patch("role_dialog.request_roles", return_value=answers):
            d.run_api()
            d.fields[0].setCurrentText("改过的人名")
            until = time.monotonic() + 3
            while d._task is not None and time.monotonic() < until:
                QTest.qWait(10)
        self.assertEqual(d.answers, answers)
        self.assertEqual(d.fields[0].currentText(), "改过的人名")
        metadata = self.project.translation_metadata()
        metadata["synopsis"] = "章节剧情已更正"
        self.project.save_translation_metadata(metadata)
        d.answers = {}
        d.receive(answers, "")
        self.assertEqual(d.answers, {})
        self.assertIn("变化", d.status.text())
        d.reject()
        d.receive(answers, "")
        self.assertEqual(d.answers, {})

    def test_bulk_confident_fills_only_untouched_empty_fields(self):
        old = self.a
        self.project.update_bubble(replace(old, speaker="", listener=""), expected=old)
        self.dispose()
        self.dlg = d = RoleDialog(self.project, self.page)
        rows = json.loads(self.reply())
        for row in rows["roles"]:
            row["speaker"].update(name="米娅", confidence="high")
            row["listener"].update(name="阿乔", confidence="high")
        d.fields[1].setCurrentText("暂定")
        d.fields[1].setCurrentText("")
        d.receive(parse_roles(json.dumps(rows, ensure_ascii=False), d.request), "")
        d.fill_clear.click()
        self.assertEqual(d.changes, {old.id: ("米娅", "")})
        self.assertEqual(d.fields[1].currentText(), "")
