"""Exercise batch history through the editor's actual start, delivery and finish slots."""
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QMessageBox

from app import Workbench
from auto_dialogue import FoundDialogue
from storage import Project
from test_flow_tools import FakeSettings, BOX
from test_region_tools import png


class BatchHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for guard in (patch("app.remember_recent_project"), patch("app.load_recent_projects", return_value=[]),
                      patch("app.QSettings", FakeSettings), patch.object(FakeSettings, "store", {}),
                      patch("app.missing_models", return_value=[]), patch("app.AutoDialogueJob.start"),
                      patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes)):
            self.enterContext(guard)
        self.p = Project.create(root / "batch.comicproj")
        self.w = Workbench(library_path=root / "shelf.db")
        self.addCleanup(self.w.close)
        self.errors = []
        self.w.error = self.errors.append

    def start(self, n=3):
        self.pages = []
        for i in range(n):
            pid = self.p.add_page(f"{i}.png", png()).id
            b = self.p.add_bubble(pid, BOX)
            self.p.update_bubble(replace(b, source=f"old{i}", source_origin="ocr"))
            self.p.mark_scanned(pid)
            self.pages.append(pid)
        self.w.use_project(self.p)
        self.w.refind_dialogue()
        self.job = self.w.auto_job
        self.assertIsNotNone(self.job)

    def deliver(self, index):
        pid = self.pages[index]
        self.job.completed_page_ids.append(pid)
        self.job.done_pages += 1
        self.w.store_found_dialogue(self.job.token, pid, 0, [FoundDialogue(BOX, f"new{index}", True, .98, True)])

    def finish(self):
        self.w.finish_auto_dialogue(self.job.token)
        self.assertEqual(self.errors, [])

    def check_sources(self, expected):
        self.assertEqual([[b.source for b in self.p.bubbles(pg)] for pg in self.pages], [[s] for s in expected])
        self.assertEqual(self.errors, [])

    def test_running_batch_cannot_be_undone_or_pruned(self):
        self.start(5)
        self.deliver(0)
        self.deliver(1)
        self.w.undo_region_edit()
        self.w.redo_region_edit()
        self.assertIsNone(self.w.undo_manager.undo(self.p))
        self.check_sources(["new0", "new1", "old2", "old3", "old4"])
        for i in range(201):
            self.w.remember({"kind": "page_rename", "page": self.pages[0], "name": f"page{i}"})
        for i in range(2, 5):
            self.deliver(i)
        self.finish()
        history = self.w.undo_manager
        self.assertLessEqual(history.undo_count, history.max_steps)
        while history.undo_count > 1:
            history.undo(self.p)
        self.w.undo_region_edit()
        self.check_sources([f"old{i}" for i in range(5)])
        self.w.redo_region_edit()
        self.check_sources([f"new{i}" for i in range(5)])

    def test_late_manual_edits_survive_both_directions(self):
        self.start()
        for i in range(3):
            self.deliver(i)
        self.finish()
        first, second, _ = self.pages
        with closing(Project.open(self.p.path)) as other:
            other.set_translation(other.bubbles(first)[0], "手写", "manual", "zh-Hans")
        self.w.undo_region_edit()
        self.check_sources(["new0", "old1", "old2"])
        self.assertIn("跳过 1 页", self.w.statusBar().currentMessage())
        self.p.set_translation(self.p.bubbles(second)[0], "修改", "manual", "zh-Hans")
        self.w.redo_region_edit()
        self.check_sources(["new0", "old1", "new2"])
        self.assertEqual(self.p.bubbles(first)[0].translation, "手写")
        self.assertEqual(self.p.bubbles(second)[0].translation, "修改")

    def test_fully_edited_batch_stays_intact_after_new_edit(self):
        self.start()
        for i in range(3):
            self.deliver(i)
        self.finish()
        for pid in self.pages:
            self.p.set_translation(self.p.bubbles(pid)[0], f"新稿{pid}", "manual", "zh-Hans")
        self.w.undo_region_edit()
        self.assertIn("未改动任何页面", self.w.statusBar().currentMessage())
        self.assertFalse(self.w.undo_manager.can_redo)
        self.w.create_region([(160, 10), (200, 10), (200, 80), (160, 80)])
        for pid in self.pages:
            self.assertEqual(self.p.bubbles(pid)[0].translation, f"新稿{pid}")

    def test_uncommitted_role_and_drag_are_protected(self):
        self.start()
        self.w.select_region(self.p.bubbles(self.pages[0])[0].id)
        self.w.speaker.setText("小明")
        self.w.speaker.setModified(True)
        self.deliver(0)
        self.assertEqual(self.p.bubbles(self.pages[0])[0].speaker, "小明")
        self.w.go_to_page(self.pages[1])
        self.w.select_region(self.p.bubbles(self.pages[1])[0].id)
        with patch.object(self.w.canvas, "is_busy", return_value=True):
            self.deliver(1)
        self.deliver(2)
        self.finish()
        self.check_sources(["old0", "old1", "new2"])

    def test_external_page_deletion_does_not_invalidate_batch(self):
        self.start(26)
        for i in range(26):
            self.deliver(i)
        self.finish()
        with closing(Project.open(self.p.path)) as other:
            other.delete_page(self.pages.pop(9))
        self.w.undo_region_edit()
        self.check_sources([f"old{i}" for i in range(26) if i != 9])
        self.w.redo_region_edit()
        self.check_sources([f"new{i}" for i in range(26) if i != 9])
