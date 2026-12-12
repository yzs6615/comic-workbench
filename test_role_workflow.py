import json
import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app import Workbench
from role_changes import confirm_roles, pending_roles
from role_dialog import RoleDialog
from storage import Project
from translation_dialog import TranslationDialog
from workbuddy_exchange import WorkBuddyExchange


class ReviewedRolesWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "page.comicproj"
        project = Project.create(self.path)
        fixture = Path(__file__).parent / "tests/fixtures/ocr-dialogue.png"
        img = fixture.read_bytes()
        self.page = project.add_page("01.png", img).id
        self.other_page = project.add_page("02.png", img).id

        def line(page, text, state="machine"):
            bubble = project.add_bubble(page, [(10, 5), (150, 5), (150, 80), (10, 80)])
            bubble = replace(bubble, source="Can I take it?", speaker="Mia", listener="Jo")
            project.update_bubble(bubble)
            return project.set_translation(bubble, text, state, "zh-Hans")

        self.target = line(self.page, "能拿吗？")
        self.human = line(self.page, "手写稿，别覆盖。", "manual")
        self.untouched = line(self.page, "我能拿走吗？")
        self.other = line(self.other_page, "另一页的旧稿。")
        confirm_roles(project, [self.other], {self.other.id: ("Mia", "Teacher")})
        self.window = Workbench()
        self.errors = []
        self.window.error = self.errors.append
        self.window.use_project(project)
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.close_window)
        settings = QSettings(str(Path(folder.name) / "test.ini"), QSettings.Format.IniFormat)
        settings.setValue("tier", "quick")
        self.enterContext(patch("translation_dialog.QSettings", return_value=settings))

    def close_window(self):
        self.window.close()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def queue(self, page):
        return [b.id for b in pending_roles(self.window.project, page)]

    def choose(self, dialog):
        for bubble in (self.target, self.human):
            dialog.table.setCurrentItem(dialog.items[bubble.id])
            dialog.fields[1].setCurrentText("Boss")
        dialog.apply.click()
        return dialog.result()

    def test_correct_roles_cancel_reopen_and_translate_only_this_pages_machine_draft(self):
        w = self.window
        def choose(dialog):
            return self.choose(dialog)

        observed = []
        def translation(dialog, submit):
            observed.append((dialog.scope.currentData(), dialog.scope.count(), dialog.tier.currentData(),
                             list(dialog.plan.targets), dialog.scope.isEnabled(), dialog.tier.findData("generative")))
            self.assertEqual(dialog.tier.currentData(), "fine")
            if submit:
                dialog.channel.setCurrentIndex(dialog.channel.findData("workbuddy"))
                dialog.submit()
            else:
                dialog.reject()
            return dialog.result()

        with patch.object(RoleDialog, "exec", choose), patch.object(TranslationDialog, "exec", lambda d: translation(d, False)):
            w.role_review_action.trigger()
        self.assertEqual(self.queue(self.page), [self.target.id])
        changed = w.project.bubbles(self.page)
        self.assertEqual(changed[0].translation, self.target.translation)
        self.assertEqual(changed[1], replace(self.human, listener="Boss"))
        self.assertEqual(changed[2], self.untouched)
        w.open_path(self.path)
        with patch.object(TranslationDialog, "exec", lambda d: translation(d, True)), \
                patch.object(WorkBuddyExchange, "exec", lambda d: 0):
            w.role_retry_action.trigger()
        self.assertIsNone(w.job)
        self.assertEqual(self.queue(self.page), [self.target.id])
        self.assertEqual(w.project.translation_runs(), [])
        reply = {"id": self.target.id, "speaker": "Mia", "listener": "Boss", "text": "请问，我可以拿走吗？",
                 "lettering": {"style": "dialogue", "weight": "normal", "size_percent": 100,
                               "tone": "客气", "font_reason": "对上司用端正的字形。", "family": "Noto Serif CJK SC"}}
        def exchange(dialog):
            dialog.reply.setPlainText(json.dumps({"translations": [reply]}, ensure_ascii=False))
            self.assertTrue(dialog.submit.isEnabled(), dialog.status.text())
            dialog.submit.click()
            return dialog.result()
        with patch.object(TranslationDialog, "exec", lambda d: translation(d, True)), patch.object(WorkBuddyExchange, "exec", exchange):
            w.role_retry_action.trigger()
            deadline = time.monotonic() + 8
            while w.job is not None and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.01)
        self.assertEqual(self.errors, [])
        self.assertIsNone(w.job)
        self.assertEqual(observed, [("roles", 1, "fine", [self.target.id], False, -1)] * 3)
        result, human, unchanged = w.project.bubbles(self.page)
        self.assertEqual((result.translation, result.font_family), (reply["text"], "Noto Serif CJK SC"))
        self.assertEqual(w.project.get_translation_advice(result)["lettering"]["tone"], "客气")
        self.assertEqual(human, changed[1])
        self.assertEqual(unchanged, self.untouched)
        self.assertEqual(self.queue(self.page), [])
        self.assertEqual(self.queue(self.other_page), [self.other.id])
        w.role_retry_action.trigger()
        self.assertIn("没有", w.statusBar().currentMessage())

    def test_cancel_role_review_keeps_roles_and_right_panel_corrections_enter_same_queue(self):
        w = self.window
        def cancel(dialog):
            dialog.fields[0].setCurrentText("临时人名")
            dialog.reject()
            return dialog.result()
        with patch.object(RoleDialog, "exec", cancel), patch.object(TranslationDialog, "exec", side_effect=AssertionError):
            w.role_review_action.trigger()
        self.assertEqual(self.queue(self.page), [])
        self.assertEqual(w.project.bubbles(self.page)[0], self.target)
        for bubble in (self.target, self.human):
            w.select_region(bubble.id)
            w.listener.setFocus()
            w.listener.selectAll()
            QTest.keyClicks(w.listener, "Boss")
            QTest.keyClick(w.listener, Qt.Key.Key_Tab)
        w.open_path(self.path)
        machine, hand, unchanged = w.project.bubbles(self.page)
        self.assertEqual(machine.listener, "Boss")
        self.assertEqual(machine.translation, self.target.translation)
        self.assertEqual(hand, replace(self.human, listener="Boss"))
        self.assertEqual(unchanged, self.untouched)
        self.assertEqual(self.queue(self.page), [self.target.id])
        self.assertEqual(self.errors, [])

    def test_new_confirmation_does_not_include_older_pending_edit_in_first_request(self):
        w = self.window
        confirm_roles(w.project, [self.untouched], {self.untouched.id: ("Jo", "Mia")})
        plans = []
        def choose(dialog):
            return self.choose(dialog)
        def inspect(dialog):
            plans.append(list(dialog.plan.targets))
            dialog.reject()
            return dialog.result()
        with patch.object(RoleDialog, "exec", choose), patch.object(TranslationDialog, "exec", inspect):
            w.role_review_action.trigger()
            w.role_retry_action.trigger()
        self.assertEqual(plans, [[self.target.id], [self.target.id, self.untouched.id]])
        self.assertEqual(self.errors, [])

    def test_first_role_typed_over_several_keys_is_saved_without_spurious_retranslation(self):
        w = self.window
        p = w.project
        bubble = p.add_bubble(self.page, [(20, 10), (155, 10), (150, 90)])
        p.update_bubble(replace(bubble, source="You too?"))
        w.reload_pages(self.page)
        w.select_region(bubble.id)
        w.speaker.setFocus()
        QTest.keyClicks(w.speaker, "Maggie")
        w.select_region(self.target.id)
        self.assertEqual(p.bubbles(self.page)[-1].speaker, "Maggie")
        self.assertFalse(self.queue(self.page))
        w.select_region(bubble.id)
        w.listener.setFocus()
        QTest.keyClicks(w.listener, "Joseph")
        w.open_path(self.path)
        self.assertEqual(w.project.bubbles(self.page)[-1].listener, "Joseph")
        self.assertFalse(self.queue(self.page))
        w.select_region(bubble.id)
        w.speaker.setFocus()
        w.speaker.selectAll()
        QTest.keyClicks(w.speaker, "Mia")
        w.close()
        reopened = Project.open(self.path)
        try:
            self.assertEqual(reopened.bubbles(self.page)[-1].speaker, "Mia")
            self.assertEqual([b.id for b in pending_roles(reopened, self.page)], [bubble.id])
        finally:
            reopened.close()
