"""Regression coverage for 05k B1, B2 and B4 on isolated chapter copies."""
import os
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from app import Workbench
from chapter_review import ReviewDialog
from review_data import Rule, save_review, scan_review, settings
from storage import Project
from test_flow_tools import FakeSettings
from test_region_tools import SQUARE, png


class ReviewConflictTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.a = Project.create(self.folder / "chapter.comicproj")
        self.addCleanup(self.a.close)
        for name, text in (("1", "老师"), ("2", "真相")):
            page = self.a.add_page(name + ".png", png()).id
            bubble = self.a.add_bubble(page, SQUARE)
            self.a.update_bubble(replace(bubble, source="先生", speaker="甲", listener="乙", translation=text))
        self.x, self.y = [self.a.bubbles(page.id)[0] for page in self.a.pages()]
        self.b = Project.open(self.a.path)
        self.addCleanup(self.b.close)
        self.rule = Rule("先生", "老师", True)

    def dialog(self):
        d = ReviewDialog(self.a, *scan_review(self.a, lambda _: None, self.folder / "shelf.sqlite3"))
        self.addCleanup(d.deleteLater)
        d.load(self.x.id)
        return d

    def test_keep_draft_preserves_external_secret_and_rule(self):
        d = self.dialog()
        d.main.editor.setPlainText("老师好")
        save_review(self.b, self.x, "老师", self.rule, partner=self.y, other_text="真相", secret="真相")
        d.save()
        self.assertFalse(d.saved)
        d.reload_current(keep_draft=True)
        self.assertEqual(d.main.editor.toPlainText(), "老师好")
        d.save()
        self.assertTrue(d.saved, d.message.text())
        self.assertEqual(settings(self.b), ({self.x.id: (self.y.id, "真相")}, {self.x.id: self.rule}))
        self.assertEqual(self.b.bubbles(self.x.page_id)[0].translation, "老师好")

    def test_keep_draft_does_not_restore_remote_deletion_or_stale_text(self):
        save_review(self.a, self.x, "老师", self.rule, partner=self.y, other_text="真相", secret="真相")
        d = self.dialog()
        save_review(self.b, self.b.bubbles(self.x.page_id)[0], "新译文", None)
        d.save()
        self.assertFalse(d.saved)
        d.reload_current(keep_draft=True)
        d.save()
        self.assertTrue(d.saved, d.message.text())
        self.assertEqual(settings(self.b), ({}, {}))
        self.assertEqual(self.b.bubbles(self.x.page_id)[0].translation, "新译文")

    def test_revision_stays_with_original_even_after_unrelated_queries(self):
        save_review(self.b, self.x, "老师", self.rule)
        self.a.bubbles(self.x.page_id)
        settings(self.a)
        with self.assertRaisesRegex(ValueError, "变更"):
            save_review(self.a, self.x, "老师", None)
        self.assertEqual(settings(self.a)[1][self.x.id], self.rule)

    def test_deleted_partner_cannot_redirect_unsaved_text_to_a_different_line(self):
        d = self.dialog()
        d.partner.setCurrentIndex(d.partner.findData(self.y.id))
        d.right.editor.setPlainText("还没保存")
        self.b.delete_page(self.y.page_id)
        d.save()
        self.assertFalse(d.saved)
        d.reload_current(keep_draft=True)
        self.assertIn("复制", d.message.text())
        self.assertEqual(d.right.editor.toPlainText(), "还没保存")
        self.assertEqual(self.b.bubbles(self.x.page_id)[0].translation, "老师")

    def test_commit_busy_rollback_allows_retry_with_same_snapshot(self):
        self.a._connection.execute("PRAGMA busy_timeout=50")
        with self.b.transaction():
            self.b.bubbles(self.x.page_id)
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                save_review(self.a, self.x, "老师", self.rule)
        self.assertEqual(self.a.review_revision(self.x.id), 0)
        save_review(self.a, self.x, "老师", self.rule)
        self.assertEqual(settings(self.a)[1][self.x.id], self.rule)

    def test_main_editor_rejects_disclosure_before_autosave(self):
        save_review(self.a, self.x, "老师", None, partner=self.y, other_text="真相", secret="真相")
        with patch("app.QSettings", FakeSettings), patch("app.load_recent_projects", return_value=[]), \
                patch("app.remember_recent_project"), patch.object(FakeSettings, "store", {}):
            window = Workbench(theme="day")
            self.addCleanup(window.close)
            window.use_project(Project.open(self.a.path))
            window.select_region(self.x.id)
            before = window.project._connection.total_changes
            window.translation.setPlainText("提前揭露真相")
            self.assertIn("未保存", window.statusBar().currentMessage())
            self.assertEqual(window.project._connection.total_changes, before)
            self.assertEqual(window.translation.toPlainText(), "老师")
            self.assertEqual(self.b.bubbles(self.x.page_id)[0].translation, "老师")
            window.translation.setPlainText("老师好")
            self.assertEqual(self.b.bubbles(self.x.page_id)[0].translation, "老师好")
