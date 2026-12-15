"""Bringing pages in from the start page: the same rules as the desktop window's drop/import.

``read_drop`` decides what a set of paths means (a project to open, pages, a whole series, or
folders that need a raw-scan choice); the plan is re-derived on the server when the import runs,
so the UI only ever sends paths and choices, never file lists of its own.
"""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from import_service import import_pages_into_project, import_series
from page_import import free_project_path, natural_order, project_name, read_drop
from storage import Project

_CHAPTER_STEP = re.compile(r"导入第 (\d+)/\d+ 章.*?正在导入 (\d+)/\d+")


def _paths(raw) -> list[Path]:
    if not isinstance(raw, list) or not raw or len(raw) > 2000:
        raise ValueError("请选择要导入的图片、文件夹或工程。")
    paths = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("路径格式错误。")
        path = Path(item)
        if not path.is_absolute():
            raise ValueError(f"需要完整路径：{item}")
        paths.append(path)
    return paths


def _candidates(candidates) -> list[dict]:
    return [{"source": str(src), "label": src.name, "pages": len(imgs)} for src, imgs in candidates]


def describe(raw_paths, projects_home: Path, current: str | None = None) -> dict:
    """What importing these paths would do, phrased for the confirmation sheet.

    ``current`` names the chapter open in the editor: loose pages then join it (app.py
    ``adds_to_current``) instead of starting a new project.
    """
    drop = read_drop(_paths(raw_paths))
    plan = {
        "kind": "empty", "title": "没有找到可导入的内容",
        "detail": "请选择漫画原图、包含原图的文件夹（例如 original 或「原图」）、多章作品目录，或 .comicproj 工程。",
        "name": drop.name, "seriesName": drop.series_name, "skipped": drop.skipped,
        "project": str(drop.project) if drop.project else None,
        "imageCount": len(drop.images), "candidates": _candidates(drop.candidates),
        "chapters": [{"name": ch.name, "source": str(ch.source), "pages": len(ch.images),
                      "candidates": _candidates(ch.candidates)} for ch in drop.chapters],
        "needsChoice": False, "projectsHome": str(projects_home),
    }
    if drop.project is not None:
        plan.update(kind="project", title=f"打开「{drop.project.stem}」", detail="继续编辑这个工程。")
    elif drop.chapters:
        total = sum(len(ch.images) for ch in drop.chapters)
        plan.update(kind="series", needsChoice=any(ch.candidates for ch in drop.chapters),
                    title=f"导入作品「{drop.series_name}」共 {len(drop.chapters)} 章（{total} 页）",
                    detail=f"每章独立保存为工程到 {projects_home}，并按顺序加入作品书架。")
    elif drop.candidates:
        plan.update(kind="choose", needsChoice=True, title="选择原图文件夹",
                    detail=f"「{drop.name}」里有多个候选目录。选定原图目录后再开始导入。")
    elif drop.images and current:
        plan.update(kind="pages", title=f"把 {len(drop.images)} 张图片加到「{current}」",
                    detail="按文件名顺序排在最后一页之后。", intoCurrent=True)
    elif drop.images:
        plan.update(kind="pages", title=f"新建「{drop.name}」并导入 {len(drop.images)} 张图片",
                    detail=f"图片按文件名顺序排列，工程自动保存在 {projects_home}。")
    if drop.candidates and current:
        plan.update(intoCurrent=True, detail=f"「{drop.name}」里有多个候选目录。选定原图目录后加到「{current}」。")
    return plan


def _counted(job, read):
    def read_and_count():
        data = read()
        job.step()
        return data
    return read_and_count


def add_to_current(host, job, pages: list[tuple[str, object]], *, after: int | None = None) -> dict:
    """app.py import_pages: pages join the open chapter, in order, after ``after`` or at the end."""
    if not pages:
        raise ValueError("没有可导入的图片。")
    session = host.session
    if session is None:
        raise LookupError("没有打开的工程。")
    job.report(f"正在导入 {len(pages)} 张图片…", done=0, total=len(pages))
    added = import_pages_into_project(session.project, [(n, _counted(job, read)) for n, read in pages],
                                      after=after, progress=lambda message: job.report(message))
    summary = host.summary()
    summary["added"] = added
    summary["notice"] = f"已加入 {len(added)} 页。"
    return summary


def bring_in(host, job, pages: list[tuple[str, object]], name: str) -> dict:
    """Create a new project in the projects folder and import pages into it in one transaction."""
    if not pages:
        raise ValueError("没有可导入的图片。")
    folder = host.folders.projects_home
    folder.mkdir(parents=True, exist_ok=True)
    path = free_project_path(folder, name)
    project = Project.create(path)
    job.report(f"正在导入 {len(pages)} 张图片…", done=0, total=len(pages))
    try:
        import_pages_into_project(project, [(n, _counted(job, read)) for n, read in pages],
                                  progress=lambda message: job.report(message))
    except BaseException:
        project.close()
        Path(path).unlink(missing_ok=True)
        raise
    added = [p.id for p in project.pages()]
    summary = host.use(project)
    summary["added"] = added
    summary["notice"] = f"已新建「{path.stem}」，导入 {len(pages)} 页。"
    return summary


def unscanned_pages(host) -> list[int]:
    """The open chapter's pages whose dialogue has never been searched for, in page order."""
    session = host.session
    if session is None:
        return []
    project = session.project
    overview = project.page_overview(include_scan_status=True)
    return [page.id for page in project.pages() if overview.get(page.id, {}).get("scan_status") == "unscanned"]


def run(host, job, raw_paths, *, choice: int | None = None, chapter_choices: dict | None = None,
        into_current: bool = False, after: int | None = None, expect_open: str = "") -> dict:
    """Carry out what ``describe`` proposed. Runs in the core thread as a job.

    ``expect_open``: the chapter the page meant when it said "into the current chapter"; if another
    chapter has been opened since, nothing is imported into it."""
    if into_current and expect_open:
        host.check_open(expect_open)
    drop = read_drop(_paths(raw_paths))
    chapter_choices = {int(k): int(v) for k, v in (chapter_choices or {}).items()}
    if drop.project is not None:
        return host.open_path(drop.project)
    if drop.chapters:
        chapters = list(drop.chapters)
        for index, chapter in enumerate(chapters):
            if chapter.candidates:
                pick = chapter_choices.get(index)
                if pick is None or not 0 <= pick < len(chapter.candidates):
                    raise ValueError(f"请先为「{chapter.name}」选择原图目录。")
                source, images = chapter.candidates[pick]
                chapters[index] = replace(chapter, source=source, images=images, candidates=[])
        counts = [len(ch.images) for ch in chapters]
        job.report(f"正在导入作品「{drop.series_name}」…", done=0, total=sum(counts))

        def progress(message):
            match = _CHAPTER_STEP.search(message)
            done = None
            if match:
                chapter, page = int(match.group(1)), int(match.group(2))
                done = sum(counts[:chapter - 1]) + page
            job.report(message, done=done)

        result = import_series(chapters, drop.series_name, host.folders.projects_home,
                               host.folders.library, progress=progress)
        summary = host.open_path(result.project_paths[0])
        summary["notice"] = (f"已导入「{result.series_name}」共 {len(result.project_paths)} 章"
                             f"（{result.total_pages} 页），已加入作品书架，复用已有章节 {result.reused} 章。")
        # 导入后自动找对白 covers the chapter that opens now: its pages not yet searched. The other
        # chapters are searched when each is opened (the notice says so).
        summary["added"] = unscanned_pages(host)
        summary["series"] = len(result.project_paths)
        return summary
    if drop.candidates:
        if choice is None or not 0 <= int(choice) < len(drop.candidates):
            raise ValueError("请选择原图文件夹。")
        source, images = drop.candidates[int(choice)]
        files, name = list(dict.fromkeys(drop.images + images)), project_name(source)
    elif drop.images:
        files, name = drop.images, drop.name
    else:
        raise ValueError("没有找到可导入的漫画原图或工程。")
    pages = [(p.name, p.read_bytes) for p in sorted(files, key=natural_order)]
    if into_current and host.session is not None:
        return add_to_current(host, job, pages, after=after)
    return bring_in(host, job, pages, name)


def run_pasted(host, job, items: list[tuple[str, bytes]], *, into_current: bool = False,
               expect_open: str = "") -> dict:
    """Pasted screenshots or copied pictures: into the open chapter, else a new project named for today."""
    if into_current and expect_open:
        host.check_open(expect_open)
    stamp = datetime.now()
    pages = [(name, (lambda data=data: data)) for name, data in items]
    if into_current and host.session is not None:
        return add_to_current(host, job, pages)
    return bring_in(host, job, pages, stamp.strftime("截图 %Y-%m-%d"))
