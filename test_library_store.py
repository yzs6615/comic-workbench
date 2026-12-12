import hashlib
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from library_store import LibraryStore, Progress
from storage import Project


class LibraryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "shelf" / "library.sqlite"
        self.store = LibraryStore(self.path)
        self.addCleanup(self.store.close)
        self.book = self.store.create_book("排练场")

    def chapter_path(self, name):
        path = self.root / (name + ".comicproj")
        project = Project.create(path)
        try:
            project.add_page("条漫.jpg", b"preserved image bytes")
        finally:
            project.close()
        return path

    def test_reopen_recovers_per_book_and_per_chapter_positions(self):
        first, second = self.store.add_chapters(self.book.id, [self.chapter_path("1"), self.chapter_path("2")])
        other = self.store.create_book("短篇")
        another = self.store.add_chapter(other.id, first.path)
        self.store.save_progress(second.id, 1, 0.75, "continuous")
        self.store.save_progress(first.id, 1, 0.125)
        self.store.save_progress(another.id, 1, 0.25)
        mark = self.store.add_bookmark(second.id, 1, 0.875, "灯灭之前")
        self.assertEqual(self.store.add_bookmark(second.id, 1, 0.875, "灯灭之前").id, mark.id)
        self.store.set_read(second.id, True)
        self.store.close()
        reopened = LibraryStore(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.progress(self.book.id), Progress(first.id, 1, 0.125, "paged"))
        self.assertEqual(reopened.chapter_progress(second.id), Progress(second.id, 1, 0.75, "continuous"))
        self.assertEqual(reopened.progress(other.id), Progress(another.id, 1, 0.25, "paged"))
        self.assertTrue(reopened.get_chapter(second.id).is_read)
        self.assertEqual(reopened.bookmarks(second.id), [mark])
        self.assertEqual(reopened.bookmarks(another.id), [])
        reopened.remove_bookmark(mark.id)
        self.assertEqual(reopened.bookmarks(second.id), [])

    def test_file_move_sort_and_removal_preserve_project(self):
        path = self.chapter_path("一")
        digest = hashlib.sha256(path.read_bytes()).digest()
        first, second, third = self.store.add_chapters(self.book.id, [path, self.chapter_path("二"), self.chapter_path("三")])
        self.assertEqual(self.store.add_chapter(self.book.id, path), first)
        self.store.move_chapter(third.id, -2)
        self.store.move_chapter(third.id, -1)
        self.assertEqual([c.id for c in self.store.chapters(self.book.id)], [third.id, first.id, second.id])
        self.store.save_progress(second.id, 1)
        self.store.save_progress(first.id, 1, 0.5)
        mark = self.store.add_bookmark(first.id, 1, 0.5)
        moved = path.rename(self.root / "改名.comicproj")
        self.assertFalse(self.store.get_chapter(first.id).path.exists())
        with self.assertRaises(ValueError):
            self.store.relink_chapter(first.id, second.path)
        self.assertEqual(self.store.relink_chapter(first.id, moved).id, first.id)
        self.assertEqual(self.store.bookmarks(first.id), [mark])
        self.store.remove_chapter(first.id)
        self.assertEqual(self.store.progress(self.book.id).chapter_id, second.id)
        self.assertIsNone(self.store.chapter_progress(first.id))
        self.assertEqual(self.store.bookmarks(first.id), [])
        self.store.remove_book(self.book.id)
        self.assertEqual(self.store.chapters(self.book.id), [])
        self.assertEqual(hashlib.sha256(moved.read_bytes()).digest(), digest)
        self.assertTrue(second.path.exists())

    def test_rejected_batch_or_invalid_position_leaves_previous_state(self):
        path = self.chapter_path("有效章节")
        bad = self.root / "空工程.comicproj"
        bad.write_bytes(b"")
        with self.assertRaises(ValueError):
            self.store.add_chapters(self.book.id, [path, bad])
        self.assertEqual(self.store.chapters(self.book.id), [])
        chap = self.store.add_chapter(self.book.id, path)
        self.store.save_progress(chap.id, 1, 0.5)
        for page_id, offset, mode in [(0, 0.5, "paged"), (1, float("nan"), "continuous"), (1, 0, "")]:
            with self.assertRaises(ValueError):
                self.store.save_progress(chap.id, page_id, offset, mode)
        self.assertEqual(self.store.progress(self.book.id), Progress(chap.id, 1, 0.5, "paged"))
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.add_bookmark(chap.id + 1, 1)

    def test_concurrent_connections_and_foreign_database(self):
        other = LibraryStore(self.path)
        self.addCleanup(other.close)
        path = self.chapter_path("排练")
        first = self.store.add_chapter(self.book.id, path)
        self.assertEqual(other.add_chapter(self.book.id, path), first)
        other.save_progress(first.id, 1, 0.2)
        self.assertEqual(self.store.progress(self.book.id).offset, 0.2)
        self.store.set_read(first.id, True)
        self.assertTrue(other.get_chapter(first.id).is_read)
        digest = hashlib.sha256(path.read_bytes()).digest()
        with self.assertRaises(ValueError):
            LibraryStore(path)
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), digest)

    def test_reading_readonly_legacy_project_migrates_only_a_private_copy(self):
        path = self.chapter_path("九版工程")
        with closing(sqlite3.connect(path)) as db:
            db.execute("DROP TABLE translation_variants")
            db.execute("PRAGMA user_version=9")
            db.commit()
        before = hashlib.sha256(path.read_bytes()).digest()
        previous_mode = path.stat().st_mode
        path.chmod(stat.S_IREAD)
        try:
            with closing(Project.open(path, readonly=True)) as project:
                page, = project.pages()
                self.assertEqual(project.image_bytes(page.id), b"preserved image bytes")
                self.assertEqual(project.path, path)
                self.assertEqual(project._connection.execute("SELECT COUNT(*) FROM translation_variants").fetchone()[0], 0)
                with self.assertRaises(sqlite3.OperationalError):
                    project.add_page("禁止写入", b"page")
        finally:
            path.chmod(previous_mode)
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), before)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 9)
        with closing(Project.open(path)) as editor:
            editor.add_page("编辑时正常升级", b"page")
            self.assertEqual(len(editor.pages()), 2)

    def test_readonly_current_project_uses_live_source(self):
        path = self.chapter_path("新版")
        with closing(Project.open(path, readonly=True)) as reader, closing(Project.open(path)) as editor:
            editor.add_page("更新", b"new")
            self.assertEqual(reader.image_bytes(reader.pages()[-1].id), b"new")
            with self.assertRaises(sqlite3.OperationalError):
                reader.add_page("禁止写入", b"page")


if __name__ == "__main__":
    unittest.main()
