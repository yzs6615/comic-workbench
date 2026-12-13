"""UI-independent chapter & multi-chapter series import orchestration."""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtGui import QImage

from library_store import LibraryStore
from page_import import ChapterSource, free_project_path, natural_order, _UNSAFE, DEFAULT_NAME
from storage import Project


@dataclass(frozen=True)
class SeriesImportResult:
    series_name: str
    book_id: int | None
    project_paths: list[Path]
    total_pages: int
    reused: int = 0


def import_pages_into_project(project: Project, pages, *, after: int | None = None, progress=None) -> list[int]:
    """Validate and add a batch of (name, read_bytes) pages atomically to an open project."""
    added = []
    with project.transaction():
        for i, (name, read) in enumerate(pages, 1):
            if progress:
                progress(f"正在导入 {i}/{len(pages)}　{name}")
            data = read()
            if QImage.fromData(data).isNull():
                raise ValueError(f"无法读取图片：{name}。本批导入已取消。")
            added.append(project.add_page(name, data).id)
        if added and after is not None:
            ids = [p.id for p in project.pages() if p.id not in added]
            at = ids.index(after) + 1 if after in ids else len(ids)
            project.set_page_order(ids[:at] + added + ids[at:])
    return added


def _matching_project(folder, name, images, used):
    """Reuse unchanged source pages, never overwrite edits, and never merge by title alone."""
    stem = _UNSAFE.sub("", name).strip(" .") or DEFAULT_NAME
    pattern = re.compile(re.escape(stem) + r"(?: \(\d+\))?\.comicproj", re.IGNORECASE)
    for path in sorted(folder.glob("*.comicproj"), key=natural_order):
        if path in used or not pattern.fullmatch(path.name) or path.is_symlink():
            continue
        try:
            with closing(Project.open(path, readonly=True)) as project:
                # Original bytes, in insertion order. Reordering, crop/scale variants,
                # lettering, reading progress and translations must survive re-import.
                if len(project.pages()) != len(images):
                    continue
                rows = project._connection.execute("SELECT name, image FROM pages ORDER BY id")
                if all(row[0] == src.name and row[1] == src.read_bytes()
                       for row, src in zip(rows, images, strict=True)):
                    return path
        except (OSError, sqlite3.Error, ValueError):
            continue
    return None


def import_series(
    chapters: list[ChapterSource],
    series_name: str,
    projects_root: Path,
    library_path: Path | None = None,
    *,
    progress=None,
) -> SeriesImportResult:
    """Create one independent .comicproj per chapter and register them in order on the shelf."""
    if not chapters:
        raise ValueError("没有找到可导入的章节。")
    for chapter in chapters:
        if chapter.candidates or not chapter.images:
            raise ValueError(f"请先为「{chapter.name}」选择原图目录。")
    safe_series = _UNSAFE.sub("", series_name).strip(" .") or DEFAULT_NAME
    series_dir = Path(projects_root) / safe_series
    series_dir.mkdir(parents=True, exist_ok=True)

    created_paths: list[Path] = []
    paths = []
    book_id = None
    total_pages = 0
    total_chapters = len(chapters)
    try:
        for ch_idx, chapter in enumerate(chapters, 1):
            images = sorted(chapter.images, key=natural_order)
            total_pages += len(images)
            existing = _matching_project(series_dir, chapter.name, images, paths)
            if existing:
                paths.append(existing)
                continue
            target = free_project_path(series_dir, chapter.name)
            with closing(Project.create(target)) as project:
                created_paths.append(target)
                pages = [(p.name, p.read_bytes) for p in images]

                def ch_progress(msg, idx=ch_idx, cname=chapter.name):
                    if progress:
                        progress(f"导入第 {idx}/{total_chapters} 章「{cname}」 · {msg}")
                import_pages_into_project(project, pages, progress=ch_progress)
            paths.append(target)
        if library_path is not None:
            with closing(LibraryStore(library_path)) as shelf:
                book_id = shelf.register_series(safe_series, paths)
    except BaseException:
        for path in created_paths:
            path.unlink(missing_ok=True)
        raise
    return SeriesImportResult(safe_series, book_id, paths, total_pages, len(paths) - len(created_paths))
