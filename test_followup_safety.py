"""Regression coverage for the independent 05k audit. No external files or services."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PySide6.QtWidgets import QApplication
from shiboken6 import isValid
from app import Workbench
from export_formats import detect_epub_metadata
from exports import export_chapter
from storage import Project
from test_flow_tools import FakeSettings, BOX
from test_region_tools import png


class SafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "chapter.comicproj"
        self.p = self.enterContext(closing(Project.create(self.path)))
        self.page = self.p.add_page("1.png", png()).id
        for mock in (patch("app.remember_recent_project"), patch("app.load_recent_projects", return_value=[]),
                     patch("app.QSettings", FakeSettings), patch.object(FakeSettings, "store", {})):
            self.enterContext(mock)

    def window(self):
        w = Workbench(library_path=self.root / "shelf.db")
        self.addCleanup(lambda: isValid(w) and w.close())
        w.use_project(self.p)
        w.show()
        self.app.processEvents()
        return w

    def wait(self, predicate):
        until = time.monotonic() + 6
        while not predicate() and time.monotonic() < until:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate())

    def add(self, source, translation=""):
        b = self.p.add_bubble(self.page, BOX)
        self.p.update_bubble(replace(b, source=source, translation=translation, source_origin="ocr"))
        return self.p.bubbles(self.page)[-1]

    def test_migration_backup_is_durable_and_failure_never_replaces_the_database(self):
        self.add("原稿")
        self.p._connection.execute("DROP TABLE bubble_lineage")
        self.p._connection.execute("PRAGMA user_version=13")
        self.p.close()
        with closing(Project.open(self.path, readonly=True)) as reader:
            self.assertFalse(reader.is_bubble_replaceable(reader.bubbles(self.page)[0]))
        self.assertFalse(list(self.root.glob("*.bak")))
        with patch.object(Project, "_add_v14_tables", side_effect=RuntimeError("rollback")):
            with self.assertRaises(RuntimeError):
                Project.open(self.path)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 13)
            db.execute("UPDATE pages SET name='edited.png'")
            db.commit()
        with closing(Project.open(self.path)) as p:
            self.assertEqual(p.pages()[0].name, "edited.png")
            self.assertFalse(p.is_bubble_replaceable(p.bubbles(self.page)[0]))
        backups = list(self.root.glob("*.bak"))
        self.assertEqual(len(backups), 2)
        names = set()
        for file in backups:
            with closing(sqlite3.connect(file)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 13)
                names.add(db.execute("SELECT name FROM pages").fetchone()[0])
        self.assertEqual(names, {"1.png", "edited.png"})

    def test_manual_order_and_failed_page(self):
        first, second = self.add("一"), self.add("二")
        self.p.set_reading_order(self.page, [second.id, first.id])
        self.assertTrue(all(not self.p.is_bubble_replaceable(b) for b in self.p.bubbles(self.page)))
        self.p.set_scan_state(self.page, "failed", error="Test")
        w = self.window()
        self.assertEqual(w.guide.action, "scan")
        w.mark_page_checked()
        self.assertEqual(w.guide.action, "translate")

    def test_mixed_language_epub_and_explicit_direction(self):
        for text in ["Hi", "Hello", "Yes"]:
            self.add("你好啊，老板", text)
        extra = self.add("你好")
        self.p.set_translation(extra, "嗨", "machine", "zh-Hans")
        self.assertEqual(detect_epub_metadata(self.p, self.p.pages()), (["en", "zh-Hans"], "ltr"))
        out = self.root / "test.epub"
        export_chapter(self.p, out, epub_direction="rtl")
        with ZipFile(out) as z:
            self.assertIn(b'page-progression-direction="rtl"', z.read("book.opf"))

    def test_failed_action_cancels_pending_translation(self):
        self.add("こんにちは")
        w = self.window()
        w.guide.chain.setChecked(True)
        with patch("app.QMessageBox.warning"), patch.object(w, "translate_dialog") as translate:
            w.continue_workflow("translate")
            w.error("模拟失败")
            self.app.processEvents()
            w.resume_pending_continuation()
            translate.assert_not_called()
            self.assertFalse(w._continuation().is_pending)

    def test_export_followed_by_actual_edit_invalidates_status(self):
        b = self.add("原文", "译文")
        w = self.window()
        w.export_all()
        self.wait(lambda: w.job is None)
        self.assertTrue((w.last_output / "1.png").is_file())
        w.update_flow()
        self.assertEqual(w.guide.action, "open")
        w.select_region(b.id)
        w.translation.setPlainText("新译文")
        self.wait(lambda: w.guide.action == "export")

    def test_slow_ocr_switch_and_close_are_nonblocking(self):
        w = self.window()
        release = threading.Event()
        with patch("app.missing_models", return_value=[]), patch("auto_dialogue.shared_finder") as finder:
            finder.return_value.find.side_effect = lambda *_: (release.wait(5), [])[1]
            try:
                w.find_dialogue()
                self.wait(lambda: self.p.scan_summary()["scanning"] == 1)
                new = Project.create(self.root / "next.comicproj")
                start = time.monotonic()
                w.use_project(new)
                self.assertLess(time.monotonic() - start, 2)
                self.assertIs(w.project, new)
                self.assertFalse(w.close())
            finally:
                release.set()
            self.wait(lambda: not isValid(w) or not w.isVisible())
