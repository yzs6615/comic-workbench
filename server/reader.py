"""作品书架 and the bilingual reader for the web UI: shelf_dialog.ShelfDialog, reader_dialog.ReaderDialog
and reader_edit.ReaderEditDialog, over the same LibraryStore and the same page renderer.

A chapter is read from its own read-only connection, like the desktop reader; every page the
browser shows is ``canvas.render_page`` — the composite the exports write — so reading shows what
the delivered files contain. An in-place edit saves through a separate writable connection with
the snapshot it was shown as ``expected`` (ReaderEditDialog.save), then the chapter is read again.
Core thread only.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
from collections import OrderedDict
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QRect, QSize
from PySide6.QtGui import QImage, QImageReader

from canvas import _mask_paths, _outline, _render_overlay, render_page
from exports import _page_effects
from library_store import LibraryStore
from page_import import natural_order
from review_data import check_bubble_secret_constraint
from storage import Project
from variant_fit import preview_bubble

from . import imaging
from .editor import _media_type
from .review import fingerprint

READ_ERRORS = (ValueError, OSError, sqlite3.Error)
NO_CHAPTERS = "这部作品尚未添加章节。"
NO_PAGES = "这一章还没有页面。"
MOVED = "这处对白已移动或删除，请重新选择。"
STALE_READING = "阅读器已在别处换了章节或关闭，请从书架重新打开。"
OVERTAKEN = "阅读器刚在别处打开了别的章节，这次打开没有生效。请从书架重新打开。"


def _missing(error: Exception, raw) -> ValueError:
    """The shelf dialog showed the error; a missing file or a file that is no project gets plain words."""
    name = Path(str(raw)).name
    if isinstance(error, FileNotFoundError):
        return ValueError(f"找不到工程文件：{name}")
    if isinstance(error, sqlite3.DatabaseError):
        return ValueError(f"文件并非漫画工作台工程：{name}")
    return ValueError(str(error))


def _size(data: bytes) -> QSize:
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    size = QImageReader(buffer).size()
    return size if size.isValid() else QSize(600, 800)


def _stamp(project, page_id) -> str:
    """Changes whenever what render_page draws for this page changes."""
    parts = (project.active_version(page_id), [repr(b) for b in project.bubbles(page_id)],
             [repr(e) for e in _page_effects(project, page_id)])
    return hashlib.sha1(repr(parts).encode("utf-8")).hexdigest()[:16]


REPLACED = "本章的工程文件在阅读时变了（被换成另一份，或有页面换了处理版本），这句没有保存。请回到书架重新打开本章，再改这一句。"


def _file_identity(path) -> tuple:
    """Which file a chapter's path held when it was opened: another project copied over the same
    path (same page numbers and versions, other pictures) is another file to every cache."""
    try:
        st = os.stat(path)
        return str(path), st.st_ino, st.st_mtime_ns, st.st_size
    except OSError:
        return str(path), secrets.token_hex(4)


class Reader:
    def __init__(self, host, folders):
        self.host = host
        self.folders = folders
        self.book_id: int | None = None
        self.chapter = None
        # One id per opening of a chapter (open, go): the page sends it with everything it asks of
        # that chapter, so a window still showing a chapter left since (another window opened
        # another one, or this one was closed) can neither read nor write the one open now.
        self.reading: str | None = None
        # When the page asked for the opening open now (its clock), and the last place it wrote.
        self.asked: float | None = None
        self.progress_seq: int | None = None
        self.project: Project | None = None
        # The opened file's identity (_file_identity): part of every cache key below.
        self._file: tuple = ()
        # Every page's pictures as the chapter was opened (Project.picture_marks): a save checks the
        # file it writes is still that project, its pages showing the versions shown here.
        self._pictures: dict[int, tuple] = {}
        self._pages: OrderedDict = OrderedDict()   # (path, page id, stamp) → encoded translated page
        self._sources: OrderedDict = OrderedDict()  # (path, page id, version) → QImage
        self._drafts: OrderedDict = OrderedDict()   # key → PNG of the draft preview

    def _library(self):
        return closing(LibraryStore(self.folders.library))

    # -- 书架 (ShelfDialog)

    def create_book(self, title: str) -> dict:
        with self._library() as library:
            return {"id": library.create_book(title).id}

    def remove_book(self, book_id: int):
        with self._library() as library:
            library.remove_book(book_id)
        if self.book_id == book_id:
            self.close()

    def add_chapters(self, book_id: int, paths: list[str]) -> dict:
        """browse_chapters: in natural file-name order, like the desktop dialog's collator."""
        if not paths:
            raise ValueError("请选择章节工程。")
        ordered = sorted(paths, key=lambda p: natural_order(Path(p).name))
        with self._library() as library:
            if book_id not in {b.id for b in library.books()}:
                raise LookupError("这部作品已移出书架。")
            try:
                joined = library.add_chapters(book_id, ordered)
            except (OSError, sqlite3.DatabaseError) as error:
                raise _missing(error, getattr(error, "filename", "") or ordered[0]) from None
        return {"chapterId": joined[0].id, "count": len(joined)}

    def add_current(self, book_id: int) -> dict:
        session = self.host.session
        if session is None:
            raise ValueError("请先打开一个章节工程。")
        with self._library() as library:
            chapter = library.add_chapter(book_id, session.project.path)
        return {"chapterId": chapter.id, "count": 1}

    def move_chapter(self, chapter_id: int, offset: int):
        with self._library() as library:
            library.move_chapter(chapter_id, offset)

    def set_read(self, chapter_id: int, is_read: bool):
        with self._library() as library:
            library.get_chapter(chapter_id)
            library.set_read(chapter_id, is_read)

    def relink(self, chapter_id: int, path: str):
        with self._library() as library:
            try:
                library.relink_chapter(chapter_id, path)
            except (OSError, sqlite3.DatabaseError) as error:
                raise _missing(error, path) from None

    def remove_chapter(self, chapter_id: int):
        with self._library() as library:
            library.remove_chapter(chapter_id)
        if self.chapter is not None and self.chapter.id == chapter_id:
            self.close()

    # -- reading (ReaderDialog)

    def close(self):
        if self.project is not None:
            self.project.close()
        self.project = None
        self.chapter = None
        self.book_id = None
        self.reading = None
        self.asked = None

    def close_reading(self, reading: str):
        """Leaving the reader: only the opening it was made for. A close that arrives after the
        chapter was opened again (from the shelf, or in another window) leaves that one open."""
        if reading and reading == self.reading:
            self.close()

    def within(self, reading: str, work, *args):
        """Run ``work`` for the opening the page names, refused once another one took its place."""
        if not reading or reading != self.reading:
            raise LookupError(STALE_READING)
        return work(*args)

    def open(self, book_id: int, chapter_id: int | None = None, sent: float | None = None) -> dict:
        """ReaderDialog.__init__: the chapter asked for, else where the book was left, else the first.

        ``sent``: when the page asked. An open asked before the one open now, arriving after it (held
        up on its way, from a window maybe left since), is refused and leaves that one open."""
        if sent is not None and self.reading is not None and self.asked is not None and sent < self.asked:
            raise RuntimeError(OVERTAKEN)
        with self._library() as library:
            books = {b.id: b.title for b in library.books()}
            if book_id not in books:
                raise LookupError("这部作品已移出书架。")
            chapters = library.chapters(book_id)
            progress = library.progress(book_id)
        start = chapter_id if chapter_id is not None else (progress.chapter_id if progress else None)
        chosen = next((c for c in chapters if c.id == start), chapters[0] if chapters else None)
        self.close()
        self.book_id = book_id
        self.asked = sent
        return self._chapter(chosen, books[book_id])

    def go(self, chapter_id: int) -> dict:
        """_chapter_changed: another chapter of the same book, from where it was left."""
        if self.book_id is None:
            raise LookupError("阅读器已关闭，请从书架重新打开。")
        with self._library() as library:
            title = next((b.title for b in library.books() if b.id == self.book_id), "作品")
            chapter = library.get_chapter(chapter_id)
        if chapter.book_id != self.book_id:
            raise ValueError("这一章不在当前作品中。")
        return self._chapter(chapter, title)

    def _chapter(self, chapter, title: str) -> dict:
        if self.project is not None:
            self.project.close()
            self.project = None
        self.chapter = chapter
        self.reading = secrets.token_hex(8)
        self.progress_seq = None
        pages, message, progress, read, marks = [], NO_CHAPTERS, None, False, []
        with self._library() as library:
            chapters = library.chapters(self.book_id)
            if chapter is not None:
                progress = library.chapter_progress(chapter.id)
                read = library.get_chapter(chapter.id).is_read
                marks = library.bookmarks(chapter.id)
        if chapter is not None:
            try:
                self._file = _file_identity(chapter.path)
                self.project = Project.open(chapter.path, readonly=True)
                with self.project.transaction():
                    self._pictures = self.project.picture_marks()
                    for page in self.project.pages():
                        size = _size(self.project.image_bytes(page.id))
                        pages.append({"id": page.id, "name": page.name, "width": size.width(),
                                      "height": size.height(), "stamp": _stamp(self.project, page.id)})
                message = NO_PAGES
            except READ_ERRORS as exc:
                if self.project is not None:
                    self.project.close()
                self.project, pages = None, []
                message = f"无法打开本章，请在书架核对工程路径。\n{exc}"
        return {
            "reading": self.reading,
            "book": {"id": self.book_id, "title": title},
            "chapters": [{"id": c.id, "title": c.title, "isRead": c.is_read, "exists": c.path.is_file()}
                         for c in chapters],
            "chapter": None if chapter is None else {
                "id": chapter.id, "title": chapter.title, "isRead": read, "path": str(chapter.path),
                "current": self._is_session(chapter.path),
            },
            "pages": pages,
            "message": "" if pages else message,
            "position": None if progress is None else {
                "pageId": progress.page_id, "offset": progress.offset, "mode": progress.mode},
            "bookmarks": self._marks(marks),
        }

    def _is_session(self, path) -> bool:
        session = self.host.session
        try:
            return session is not None and Path(session.project.path).resolve() == Path(path).resolve()
        except OSError:
            return False

    def _open(self) -> Project:
        if self.project is None or self.chapter is None:
            raise LookupError("阅读器已关闭，请从书架重新打开。")
        return self.project

    def _page_ids(self) -> list[int]:
        return [p.id for p in self._open().pages()]

    def page(self, page_id: int) -> dict:
        """The regions a click can land on (mouseReleaseEvent) and 本页对白 in reading order."""
        project = self._open()
        if page_id not in self._page_ids():
            raise LookupError("这一页已不在本章中，请重新打开章节。")
        bubbles = project.bubbles(page_id)
        return {
            "regions": [{"id": b.id, "points": [list(p) for p in b.points]} for b in bubbles],
            "lines": [{"id": b.id, "number": n, "source": b.source, "translation": b.translation}
                      for n, b in enumerate(bubbles, 1)],
        }

    def _source(self, page_id: int) -> QImage:
        project = self._open()
        key = (self._file, page_id, project.active_version(page_id))
        image = self._sources.get(key)
        if image is None:
            image = QImage.fromData(project.image_bytes(page_id))
            if image.isNull():
                raise ValueError("无法读取工程内的原图。")
            self._sources[key] = image
            while len(self._sources) > 6:
                self._sources.popitem(last=False)
        else:
            self._sources.move_to_end(key)
        return image

    def image(self, page_id: int, layer: str) -> tuple[bytes, str]:
        """paintEvent: the translated page (render_page), or the original for 看原图."""
        project = self._open()
        if page_id not in self._page_ids():
            raise LookupError("这一页已不在本章中，请重新打开章节。")
        if layer == "source":
            data = project.image_bytes(page_id)
            kind = _media_type(data)
            if kind == "application/octet-stream":
                return imaging.encode(self._source(page_id)), "image/png"
            return data, kind
        with project.transaction():
            key = (self._file, page_id, _stamp(project, page_id))
            data = self._pages.get(key)
            if data is None:
                picture = render_page(self._source(page_id), project.bubbles(page_id), _page_effects(project, page_id))
                data = imaging.encode(picture)
                self._pages[key] = data
                while len(self._pages) > 12:
                    self._pages.popitem(last=False)
            else:
                self._pages.move_to_end(key)
        return data, "image/png"

    def save_progress(self, chapter_id: int, page_id: int, offset: float, mode: str, seq: int | None = None) -> bool:
        """Where reading stopped. ``seq`` counts up with each place the page sends: one that arrives after
        a later one (overtaken on the way) is not written over it. Answers whether it was written."""
        if seq is not None and self.progress_seq is not None and seq <= self.progress_seq:
            return False
        if seq is not None:
            self.progress_seq = seq
        with self._library() as library:
            library.save_progress(chapter_id, page_id, offset, mode)
        return True

    # -- bookmarks (_add_bookmark, _bookmark_menu)

    def _marks(self, marks) -> list[dict]:
        order = {p.id: i for i, p in enumerate(self.project.pages())} if self.project is not None else {}
        out = []
        for mark in marks:
            index = order.get(mark.page_id)
            out.append({"id": mark.id, "pageId": mark.page_id, "offset": mark.offset, "page": None if index is None
                        else index + 1, "label": (f"第 {index + 1} 页" if index is not None else "已移除的页面")
                        + f" · {round(mark.offset * 100)}%"})
        return out

    def bookmarks(self) -> list[dict]:
        if self.chapter is None:
            return []
        with self._library() as library:
            return self._marks(library.bookmarks(self.chapter.id))

    def add_bookmark(self, page_id: int, offset: float) -> dict:
        ids = self._page_ids()
        if page_id not in ids:
            raise LookupError("这一页已不在本章中，请重新打开章节。")
        with self._library() as library:
            library.add_bookmark(self.chapter.id, page_id, offset)
        return {"message": f"已收藏第 {ids.index(page_id) + 1} 页的当前位置", "bookmarks": self.bookmarks()}

    def remove_bookmark(self, bookmark_id: int) -> dict:
        # Only a bookmark of the chapter open here: one shown by mistake from another chapter is
        # refused rather than deleted from that chapter.
        if self.chapter is None:
            raise LookupError("还没有打开章节。")
        with self._library() as library:
            if not any(mark.id == bookmark_id for mark in library.bookmarks(self.chapter.id)):
                raise LookupError("这个书签不属于正在阅读的这一章，没有移出。请重新打开书签列表。")
            library.remove_bookmark(bookmark_id)
        return {"bookmarks": self.bookmarks()}

    # -- 原位校改 (ReaderEditDialog)

    def _bubble(self, page_id: int, bubble_id: int):
        project = self._open()
        bubble = next((b for b in project.bubbles(page_id) if b.id == bubble_id), None) \
            if page_id in self._page_ids() else None
        if bubble is None:
            raise LookupError(MOVED)
        return bubble

    def edit(self, page_id: int, bubble_id: int) -> dict:
        bubble = self._bubble(page_id, bubble_id)
        return {"pageId": page_id, "id": bubble.id, "source": bubble.source, "translation": bubble.translation,
                "speaker": bubble.speaker, "listener": bubble.listener, "base": fingerprint(bubble),
                **self.draft(page_id, bubble_id, {})}

    @staticmethod
    def _draft_of(bubble, fields: dict):
        source = fields.get("source", bubble.source)
        return replace(bubble, source=source, translation=fields.get("translation", bubble.translation),
                       speaker=str(fields.get("speaker", bubble.speaker)).strip(),
                       listener=str(fields.get("listener", bubble.listener)).strip(),
                       source_origin="manual" if source != bubble.source else bubble.source_origin)

    def draft(self, page_id: int, bubble_id: int, fields: dict) -> dict:
        """update_preview: the page around this line as it would be lettered, and the fit line."""
        project = self._open()
        with project.transaction():
            bubbles = project.bubbles(page_id)
            original = next((b for b in bubbles if b.id == bubble_id), None)
            if original is None:
                raise LookupError(MOVED)
            draft = self._draft_of(original, fields)
            changed = draft != original
            shown = preview_bubble(original, draft.translation) if changed else original
            image = self._source(page_id)
            effects = _page_effects(project, page_id)
            path = _outline(shown.points)
            layer = _render_overlay(shown, path, image.rect(), _mask_paths(shown, path), image)
            fit = layer[2] if layer else None
            if fit and fit.complete:
                info = f"实际 {fit.pixels} px · {fit.lines} 行"
            elif fit:
                info = "译文未能完整排入气泡。"
            else:
                info = "生成字层" if shown.gen_mode == "generated" else ""
            box = path.boundingRect().toAlignedRect()
            margin = max(24, round(max(box.width(), box.height()) * 0.35))
            crop = box.adjusted(-margin, -margin, margin, margin).intersected(QRect(0, 0, image.width(), image.height()))
            picture = render_page(image, [shown if b.id == shown.id else b for b in bubbles], effects).copy(crop)
            # The whole page drawn around the line (its neighbours, the effects, the picture), not only
            # the line: a neighbour changed in another window is a new preview.
            page_stamp = _stamp(project, page_id)
        key = hashlib.sha1(repr((self._file, page_id, page_stamp, repr(shown), crop.getRect())).encode("utf-8")).hexdigest()[:16]
        if key not in self._drafts:
            self._drafts[key] = imaging.encode(picture)
            while len(self._drafts) > 24:
                self._drafts.popitem(last=False)
        return {"preview": {"key": key, "x": crop.x(), "y": crop.y(), "w": crop.width(), "h": crop.height()},
                "info": info, "overflow": bool(fit and not fit.complete), "changed": changed}

    def draft_png(self, key: str) -> bytes:
        data = self._drafts.get(key)
        if data is None:
            raise LookupError("预览已更新，请稍候。")
        return data

    def save(self, page_id: int, bubble_id: int, base: str, fields: dict) -> dict:
        """ReaderEditDialog.save: through its own connection, against the snapshot that was shown."""
        original = self._bubble(page_id, bubble_id)
        if fingerprint(original) != base:
            raise ValueError("这句对白已在别处修改，请关闭后重新点选。")
        draft = self._draft_of(original, fields)
        if draft == original:
            return {"saved": False, "message": ""}
        path = self.chapter.path
        writer = Project.open(path)
        try:
            with writer.transaction():
                # The file at the path is the one that was opened: another project copied over it in
                # place (Windows refuses renaming an open file, not overwriting it) keeps the old pages
                # on screen here, while the words would go into the other one. Any page of the chapter
                # tells, by its imported picture or the version it shows; pages deleted since do not.
                # A version chosen elsewhere since (the editor) is refused, too: reopened, it is shown.
                now = writer.picture_marks()
                kept = [p for p in self._pictures if p in now]
                if not kept or any(now[p] != self._pictures[p] for p in kept):
                    raise ValueError(REPLACED)
                check_bubble_secret_constraint(writer, original.id, draft.translation)
                writer.update_bubble(draft, expected=original)
        finally:
            writer.close()
        # Read the chapter again, so the page is drawn from what was saved.
        self.project.close()
        self.project = Project.open(path, readonly=True)
        return {"saved": True, "message": "已保存这句对白。", "stamp": _stamp(self.project, page_id),
                "current": self._is_session(path)}
