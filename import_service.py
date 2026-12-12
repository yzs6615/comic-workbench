"""UI-independent chapter & multi-chapter series import orchestration."""
from __future__ import annotations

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
    safe_series = _UNSAFE.sub("", series_name).strip(" .") or DEFAULT_NAME
    series_dir = Path(projects_root) / safe_series
    series_dir.mkdir(parents=True, exist_ok=True)

    created_paths: list[Path] = []
    total_pages = 0
    total_chapters = len(chapters)
    try:
        for ch_idx, chapter in enumerate(chapters, 1):
            target = free_project_path(series_dir, chapter.name)
            project = Project.create(target)
            try:
                ordered_images = sorted(chapter.images, key=natural_order)
                pages = [(p.name, p.read_bytes) for p in ordered_images]
                def ch_progress(msg, idx=ch_idx, cname=chapter.name):
                    if progress:
                        progress(f"导入第 {idx}/{total_chapters} 章「{cname}」 · {msg}")
                import_pages_into_project(project, pages, progress=ch_progress)
                total_pages += len(pages)
            except BaseException:
                project.close()
                target.unlink(missing_ok=True)
                raise
            else:
                project.close()
                created_paths.append(target)
    except BaseException:
        for path in created_paths:
            path.unlink(missing_ok=True)
        raise

    book_id = None
    if library_path is not None:
        with closing(LibraryStore(library_path)) as shelf:
            existing = next((b for b in shelf.books() if b.title == safe_series), None)
            book = existing or shelf.create_book(safe_series)
            shelf.add_chapters(book.id, created_paths)
            book_id = book.id

    return SeriesImportResult(safe_series, book_id, created_paths, total_pages)
