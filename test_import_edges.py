"""Synthetic coverage for chapter discovery, drag/drop and transactional shelf registration."""
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QMimeData, QUrl
from PySide6.QtWidgets import QApplication
from app import Workbench
from import_service import import_series
from library_store import LibraryStore
from page_import import inspect_folder, read_drop
from storage import Project
from test_region_tools import png


class ImportEdgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.data = png(20, 20)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "作品"
        self.dest = self.root / "工程"
        self.shelf = self.root / "书架.db"

    def add(self, name):
        path = self.src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.data)
        return path

    def test_auxiliary_words_in_page_names_are_not_exclusions(self):
        names = ["page_preview_01.png", "page_preview_02.png", "mask.png", "_001.png", "capture_003.png",
                 "Mask_of_Zorro_04.png", "thumb_05.png", "temp_06.png", "07.png", "Overview 08.png", "backup09.png"]
        for name in names + ["contact.jpg", "original_contact.jpg", "_debug_p1.png", "_contact_new.jpg"]:
            self.add(name)
        self.assertCountEqual([p.name for p in inspect_folder(self.src).images], names)

    def test_cover_junk_folders_and_numbered_titles(self):
        self.add("cover.jpg")
        for folder in ["01 - Start", "10 - End", "02 - Middle", "tmp58", "export_20260912", "captures_current58"]:
            self.add(folder + "/001.png")
        self.assertEqual([c.name for c in inspect_folder(self.src).chapters],
                         ["01 - Start", "02 - Middle", "10 - End"])

    def test_volumes_and_chinese_numerals(self):
        names = ["第一话", "第二话", "第三话", "第十话", "第十一话", "第二十话"]
        for v in ("Vol10", "Vol2"):
            for ch in names:
                self.add(f"{v}/{ch}/原图/001.png")
        drop = read_drop([self.src])
        self.assertEqual([c.name for c in drop.chapters], [f"{v} {name}" for v in ["Vol2", "Vol10"] for name in names])

    def test_multi_drop_does_not_merge_pages(self):
        folders = [self.add(f"c{n}/original/1.png").parent.parent for n in (10, 2)]
        drop = read_drop(folders)
        self.assertEqual([ch.name for ch in drop.chapters], ["c2", "c10"])
        self.assertEqual(drop.images, [])
        self.assertEqual(drop.series_name, "作品")

    def test_modal_choice_resolves_ambiguous_drag_and_can_cancel_before_any_write(self):
        for n in (1, 2, 3):
            self.add(f"chapter_{n}/original/1.png")
        self.add("chapter_2/raw/2.png")
        drop = read_drop([self.src])
        self.assertEqual(len(drop.chapters), 3)
        self.assertEqual(len(drop.chapters[1].candidates), 2)
        with self.assertRaises(ValueError):
            import_series(drop.chapters, drop.name, self.dest, self.shelf)
        host = SimpleNamespace(job=None, choose_raw_source=Mock(return_value=None), run_job=Mock())
        Workbench.import_series_chapters(host, drop.chapters, drop.name)
        host.run_job.assert_not_called()
        self.assertFalse(self.dest.exists())
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(self.src / "chapter_2"))])
        ambiguous = Workbench.dragged_files(host, mime)
        self.assertIsNotNone(ambiguous)
        host.choose_raw_source.return_value = ambiguous.candidates[1]
        host.bring_in = Mock()
        host.pages_from = Workbench.pages_from
        Workbench.take_drop(host, ambiguous)
        self.assertEqual(host.bring_in.call_args.args[0][0][0], "2.png")

    def test_reimport_reuses_work_and_failed_shelf_write_rolls_back(self):
        self.add("chapter1/original/001.png")
        self.add("chapter2/original/001.png")
        def run():
            return import_series(read_drop([self.src]).chapters, "作品", self.dest, self.shelf)
        first = run()
        with closing(Project.open(first.project_paths[0])) as project:
            project.add_bubble(project.pages()[0].id, [(1, 1), (18, 1), (18, 18), (1, 18)])
        second = run()
        self.assertEqual(first.project_paths, second.project_paths)
        self.assertEqual(second.reused, 2)
        self.add("chapter3/original/001.png")
        self.add("chapter4/original/001.png")
        insert = LibraryStore._insert_chapter
        def failing(shelf, book_id, path, title):
            if title == "chapter4":
                raise OSError("simulated")
            return insert(shelf, book_id, path, title)
        with patch.object(LibraryStore, "_insert_chapter", failing), self.assertRaises(OSError):
            run()
        self.assertCountEqual(list(self.dest.rglob("*.comicproj")), first.project_paths)
        with closing(LibraryStore(self.shelf)) as shelf:
            self.assertEqual(len(shelf.chapters(first.book_id)), 2)
        with closing(Project.open(first.project_paths[0], readonly=True)) as project:
            self.assertEqual(len(project.bubbles(project.pages()[0].id)), 1)
