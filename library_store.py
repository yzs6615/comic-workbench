"""An independent local shelf referencing existing comic projects."""

import math
import os
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from storage import APPLICATION_ID as PROJECT_ID, SCHEMA_VERSION as PROJECT_VERSION


SHELF_ID = int.from_bytes(b"CMSH", "big")


@dataclass(frozen=True)
class Book:
    id: int
    title: str


@dataclass(frozen=True)
class Chapter:
    id: int
    book_id: int
    title: str
    path: Path
    is_read: bool


@dataclass(frozen=True)
class Progress:
    chapter_id: int
    page_id: int
    offset: float
    mode: str


@dataclass(frozen=True)
class Bookmark:
    id: int
    chapter_id: int
    page_id: int
    offset: float
    label: str


def _project_path(path):
    path = Path(path).expanduser().resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA application_id").fetchone()[0] != PROJECT_ID:
            raise ValueError(f"文件并非漫画工作台工程：{path.name}")
        if not 1 <= db.execute("PRAGMA user_version").fetchone()[0] <= PROJECT_VERSION:
            raise ValueError(f"当前工作台不支持这个工程版本：{path.name}")
        db.execute("SELECT id, name, image FROM pages LIMIT 0")
    return path


def _location(page_id, offset):
    if type(page_id) is not int or page_id < 1:
        raise ValueError("请选择有效页面。")
    if not isinstance(offset, (float, int)) or not math.isfinite(offset) or not 0 <= offset <= 1:
        raise ValueError("页内阅读位置须在 0 至 1 之间。")


def _chapter(row):
    if row is None:
        raise ValueError("这个章节已移出书架。")
    return Chapter(row["id"], row["book_id"], row["title"], Path(row["path"]), bool(row["is_read"]))


class LibraryStore:
    def __init__(self, path):
        self.path = Path(path).expanduser().absolute()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, isolation_level=None, timeout=10.0)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA busy_timeout = 10000")
            self._db.execute("PRAGMA foreign_keys = ON")
            with self._write():
                app = self._db.execute("PRAGMA application_id").fetchone()[0]
                version = self._db.execute("PRAGMA user_version").fetchone()[0]
                if app == SHELF_ID and version == 1:
                    return
                if app or version or self._db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                    raise ValueError("无法将此文件作为当前版本的书架打开。")
                self._db.execute(f"PRAGMA application_id = {SHELF_ID}")
                self._db.execute("PRAGMA user_version = 1")
                self._db.execute("CREATE TABLE books(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL)")
                self._db.execute("""CREATE TABLE chapters(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, book_id INTEGER NOT NULL REFERENCES books ON DELETE CASCADE,
                    title TEXT NOT NULL, path TEXT NOT NULL, path_key TEXT NOT NULL, position INTEGER NOT NULL,
                    is_read INTEGER NOT NULL DEFAULT 0, UNIQUE(book_id, path_key))""")
                self._db.execute("""CREATE TABLE reading(
                    chapter_id INTEGER PRIMARY KEY REFERENCES chapters ON DELETE CASCADE,
                    page_id INTEGER NOT NULL, offset REAL NOT NULL, mode TEXT NOT NULL, sequence INTEGER NOT NULL)""")
                self._db.execute("""CREATE TABLE bookmarks(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, chapter_id INTEGER NOT NULL REFERENCES chapters ON DELETE CASCADE,
                    page_id INTEGER NOT NULL, offset REAL NOT NULL, label TEXT NOT NULL,
                    UNIQUE(chapter_id, page_id, offset, label))""")
        except BaseException:
            self._db.close()
            raise

    @contextmanager
    def _write(self):
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._db.commit()
        except BaseException:
            self._db.rollback()
            raise

    def close(self):
        self._db.close()

    def books(self):
        return [Book(*row) for row in self._db.execute("SELECT id, title FROM books ORDER BY id")]

    def create_book(self, title):
        title = title.strip()
        if not title:
            raise ValueError("请输入作品名称。")
        with self._write():
            row = self._db.execute("INSERT INTO books(title) VALUES (?)", (title,))
            return Book(row.lastrowid, title)

    def remove_book(self, book_id):
        self._db.execute("DELETE FROM books WHERE id=?", (book_id,))

    def chapters(self, book_id):
        return [_chapter(row) for row in self._db.execute(
            "SELECT * FROM chapters WHERE book_id=? ORDER BY position, id", (book_id,))]

    def get_chapter(self, chapter_id):
        return _chapter(self._db.execute("SELECT * FROM chapters WHERE id=?", (chapter_id,)).fetchone())

    def _insert_chapter(self, book_id, path, title):
        key = os.path.normcase(str(path))
        self._db.execute("""INSERT INTO chapters(book_id, path, path_key, title, position)
            VALUES (?, ?, ?, ?, (SELECT COALESCE(MAX(position), -1) + 1 FROM chapters WHERE book_id=?))
            ON CONFLICT(book_id, path_key) DO NOTHING""", (book_id, str(path), key, title, book_id))
        return _chapter(self._db.execute(
            "SELECT * FROM chapters WHERE book_id=? AND path_key=?", (book_id, key)).fetchone())

    def add_chapter(self, book_id, path, title=None):
        path = _project_path(path)
        with self._write():
            return self._insert_chapter(book_id, path, (title or "").strip() or path.stem)

    def add_chapters(self, book_id, paths):
        paths = [_project_path(path) for path in paths]
        with self._write():
            return [self._insert_chapter(book_id, path, path.stem) for path in paths]

    def register_series(self, title, paths):
        """Creating the shelf entry and registering ALL chapter files is one write."""
        paths = [_project_path(path) for path in paths]
        with self._write():
            row = self._db.execute("SELECT id FROM books WHERE title=? ORDER BY id LIMIT 1", (title,)).fetchone()
            book_id = row[0] if row else self._db.execute("INSERT INTO books(title) VALUES (?)", (title,)).lastrowid
            for path in paths:
                self._insert_chapter(book_id, path, path.stem)
            return book_id

    def relink_chapter(self, chapter_id, path):
        path = _project_path(path)
        key = os.path.normcase(str(path))
        with self._write():
            try:
                self._db.execute("UPDATE chapters SET path=?, path_key=? WHERE id=?", (str(path), key, chapter_id))
            except sqlite3.IntegrityError:
                raise ValueError("这部作品中已有该章节文件。") from None
            return self.get_chapter(chapter_id)

    def move_chapter(self, chapter_id, offset):
        with self._write():
            chapter = self.get_chapter(chapter_id)
            ids = [c.id for c in self.chapters(chapter.book_id)]
            current = ids.index(chapter_id)
            target = min(max(0, current + offset), len(ids) - 1)
            if target != current:
                ids.insert(target, ids.pop(current))
                self._db.executemany("UPDATE chapters SET position=? WHERE id=?", enumerate(ids))

    def remove_chapter(self, chapter_id):
        self._db.execute("DELETE FROM chapters WHERE id=?", (chapter_id,))

    def set_read(self, chapter_id, is_read):
        self._db.execute("UPDATE chapters SET is_read=? WHERE id=?", (bool(is_read), chapter_id))

    def save_progress(self, chapter_id, page_id, offset=0.0, mode="paged"):
        _location(page_id, offset)
        if mode not in {"paged", "continuous"}:
            raise ValueError("未知阅读模式。")
        with self._write():
            self._db.execute("""INSERT INTO reading(chapter_id, page_id, offset, mode, sequence)
                VALUES (?, ?, ?, ?, (SELECT COALESCE(MAX(sequence), 0) + 1 FROM reading))
                ON CONFLICT(chapter_id) DO UPDATE SET page_id=excluded.page_id, offset=excluded.offset,
                mode=excluded.mode, sequence=excluded.sequence""", (chapter_id, page_id, offset, mode))

    def progress(self, book_id):
        row = self._db.execute("""SELECT chapter_id, page_id, offset, mode FROM reading
            JOIN chapters ON chapters.id=reading.chapter_id WHERE book_id=? ORDER BY sequence DESC LIMIT 1""",
            (book_id,)).fetchone()
        return Progress(*row) if row else None

    def chapter_progress(self, chapter_id):
        row = self._db.execute("SELECT chapter_id, page_id, offset, mode FROM reading WHERE chapter_id=?",
                               (chapter_id,)).fetchone()
        return Progress(*row) if row else None

    def add_bookmark(self, chapter_id, page_id, offset=0.0, label=""):
        _location(page_id, offset)
        values = (chapter_id, page_id, offset, label.strip())
        with self._write():
            self._db.execute("""INSERT INTO bookmarks(chapter_id, page_id, offset, label) VALUES (?, ?, ?, ?)
                ON CONFLICT(chapter_id, page_id, offset, label) DO NOTHING""", values)
            row = self._db.execute("""SELECT id, chapter_id, page_id, offset, label FROM bookmarks
                WHERE chapter_id=? AND page_id=? AND offset=? AND label=?""", values).fetchone()
            return Bookmark(*row)

    def bookmarks(self, chapter_id):
        return [Bookmark(*row) for row in self._db.execute("""SELECT id, chapter_id, page_id, offset, label
            FROM bookmarks WHERE chapter_id=? ORDER BY page_id, offset, id""", (chapter_id,))]

    def remove_bookmark(self, bookmark_id):
        self._db.execute("DELETE FROM bookmarks WHERE id=?", (bookmark_id,))
