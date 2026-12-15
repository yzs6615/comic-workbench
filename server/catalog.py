"""What the start page lists: recent projects (shared with the desktop window) and the shelf."""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path

from home_view import load_recent_projects, relative_time
from library_store import LibraryStore
from storage import APPLICATION_ID, SCHEMA_VERSION, Project
from workflow_service import compute_workflow_state

from .prefs import Preferences

STEP_NAMES = ("导入", "找对白", "翻译", "校对", "导出")


def _readonly(path: Path):
    return closing(sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True, timeout=2.0))


def project_card(path, opened: float | None = None) -> dict:
    """A cheap summary of a project file. Old-schema files are not upgraded just to be listed."""
    path = Path(path)
    card = {
        "path": str(path), "name": path.stem, "folder": str(path.parent),
        "opened": opened, "openedLabel": relative_time(opened) if opened else "",
        "exists": path.is_file(), "pages": None, "progress": None, "task": None,
        "stepsDone": None, "currentStep": None, "needsUpgrade": False, "error": None,
    }
    if not card["exists"]:
        card["error"] = "文件已移动或删除。"
        return card
    try:
        with _readonly(path) as db:
            if db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
                raise ValueError("这个文件不是漫画工作台工程。")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            card["pages"] = db.execute("SELECT count(*) FROM pages").fetchone()[0]
        card["needsUpgrade"] = version < SCHEMA_VERSION
        if not card["needsUpgrade"]:
            with closing(Project.open(path, readonly=True)) as project:
                state = compute_workflow_state(project, review_mode=Preferences().snapshot()["reviewMode"])
                card["progress"] = state.progress
                card["task"] = state.task.title
                card["stepsDone"] = list(state.steps_done)
                card["currentStep"] = state.current_step_index
    except (OSError, sqlite3.Error, ValueError) as exc:
        card["error"] = str(exc)
    return card


def recent_cards(limit: int = 12) -> list[dict]:
    return [project_card(path, opened) for path, opened in load_recent_projects(limit)]


def first_page_bytes(path) -> tuple[tuple, bytes] | None:
    """(cache key, image bytes) of a project's first page in reading order, or None if it has none."""
    path = Path(path)
    if path.suffix.lower() != ".comicproj" or not path.is_file():
        raise ValueError("请选择漫画工程文件（.comicproj）。")
    stat = path.stat()
    with _readonly(path) as db:
        if db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
            raise ValueError("这个文件不是漫画工作台工程。")
        version = db.execute("PRAGMA user_version").fetchone()[0]
    if version == SCHEMA_VERSION:
        with closing(Project.open(path, readonly=True)) as project:
            pages = project.pages()
            if not pages:
                return None
            data = project.image_bytes(pages[0].id)
            key = (os.path.normcase(str(path)), stat.st_mtime_ns, stat.st_size, pages[0].id,
                   project.active_version(pages[0].id))
            return key, data
    with _readonly(path) as db:
        row = db.execute("SELECT id, image FROM pages ORDER BY id LIMIT 1").fetchone()
    if row is None:
        return None
    return (os.path.normcase(str(path)), stat.st_mtime_ns, stat.st_size, row[0], 0), bytes(row[1])


def shelf(library_path) -> dict:
    """Books on the shelf with their chapters and where reading stopped."""
    library_path = Path(library_path)
    if not library_path.is_file():
        return {"books": [], "error": None}
    try:
        with closing(LibraryStore(library_path)) as library:
            books = []
            for book in library.books():
                chapters = library.chapters(book.id)
                progress = library.progress(book.id)
                resume = next((c for c in chapters if progress and c.id == progress.chapter_id), None)
                if resume is None:
                    resume = next((c for c in chapters if not c.is_read), chapters[0] if chapters else None)
                books.append({
                    "id": book.id,
                    "title": book.title,
                    "chapterCount": len(chapters),
                    "readCount": sum(c.is_read for c in chapters),
                    "chapters": [{"id": c.id, "title": c.title, "path": str(c.path),
                                  "exists": c.path.is_file(), "isRead": c.is_read} for c in chapters],
                    "resume": None if resume is None else {
                        "chapterId": resume.id, "title": resume.title, "path": str(resume.path),
                        "exists": resume.path.is_file(), "started": progress is not None,
                    },
                })
            return {"books": books, "error": None}
    except (OSError, sqlite3.Error, ValueError) as exc:
        return {"books": [], "error": str(exc)}
