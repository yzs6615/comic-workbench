"""The chapter open in the web UI: one ``ChapterSession``, used only from the core thread."""
from __future__ import annotations

import time
from dataclasses import asdict
from pathlib import Path

from home_view import remember_recent_project
from page_import import free_project_path
from storage import Project
from workbench_service import ChapterSession

from . import imaging
from .catalog import STEP_NAMES
from .core import MISSING_OPEN
from .prefs import Preferences

_models_checked: tuple[float, bool] | None = None

STALE_OPEN = "工程已经切换（可能在别的窗口打开了其他工程），这次修改没有写入。请回到首页重新打开要改的工程。"


class StaleOpen(RuntimeError):
    """A request made for a chapter that is no longer the open one: refused, never applied elsewhere."""

    def __init__(self, message: str = STALE_OPEN):
        super().__init__(message)


def models_available() -> bool:
    """Whether the offline recognition models are on disk (re-checked at most every 10 s)."""
    global _models_checked
    now = time.monotonic()
    if _models_checked is None or now - _models_checked[0] > 10:
        from auto_dialogue import missing_models
        _models_checked = (now, not missing_models())
    return _models_checked[1]


def workflow_dict(snapshot) -> dict:
    scan = dict(snapshot.scan_summary)
    failed = scan.pop("failed_pages", [])
    return {
        "progress": snapshot.progress,
        "scan": scan,
        "failedPages": [{"page": page, "error": error} for page, error in failed],
        "task": asdict(snapshot.task),
        "steps": [{"name": name, "done": done} for name, done in zip(STEP_NAMES, snapshot.steps_done)],
        "currentStep": snapshot.current_step_index,
        "blankSources": snapshot.blank_sources,
        "exportUpToDate": snapshot.export_up_to_date,
        "actions": list(snapshot.executable_actions),
    }


class SessionHost:
    def __init__(self, core, folders):
        self._core = core
        self.folders = folders
        self.session: ChapterSession | None = None
        # Counts every open and close. The page sends the number it opened with (X-Open-Id), and work
        # meant for an earlier chapter is refused instead of landing in the one open now.
        self.serial = 0
        self._thumbs = imaging.BytesCache(512)
        # Set by the dialogue scan: whether it runs (workflow "正在识别"), and how to stop it.
        self.running = lambda: False
        self.before_close = lambda: None

    def _check_thread(self):
        if not self._core.in_core:
            raise RuntimeError("工程只能在工作台后台线程中访问。")

    @property
    def open_id(self) -> str:
        return str(self.serial) if self.session is not None else ""

    def check_open(self, expected: str, required: bool = False):
        """Core thread: refuse work meant for a chapter other than the one open now, and, where the
        work must name its chapter (``required``), work that does not say which one it is for."""
        if not expected:
            if required:
                raise StaleOpen(MISSING_OPEN)
            return
        if expected != self.open_id:
            raise StaleOpen()

    # -- opening and closing

    def use(self, project: Project) -> dict:
        self._check_thread()
        self.close()
        self.session = ChapterSession(project)
        self.serial += 1
        remember_recent_project(project.path)
        return self.summary()

    def open_path(self, path) -> dict:
        self._check_thread()
        path = Path(path)
        if path.suffix.lower() != ".comicproj":
            raise ValueError("请选择漫画工程文件（.comicproj）。")
        if not path.is_file():
            raise ValueError(f"找不到工程：{path}")
        if self.session and _same(self.session.project.path, path):
            return self.summary()
        return self.use(Project.open(path))

    def create_at(self, path) -> dict:
        self._check_thread()
        path = Path(path)
        if path.suffix.lower() != ".comicproj":
            path = Path(str(path) + ".comicproj")
        if path.exists():
            raise ValueError("这个工程已经存在。请使用其他名称，或通过「打开工程」继续编辑。")
        path.parent.mkdir(parents=True, exist_ok=True)
        return self.use(Project.create(path))

    def create_named(self, name: str = "未命名漫画") -> dict:
        self._check_thread()
        self.folders.projects_home.mkdir(parents=True, exist_ok=True)
        return self.use(Project.create(free_project_path(self.folders.projects_home, name)))

    def practice(self) -> dict:
        self._check_thread()
        from practice import practice_chapter
        summary = self.use(practice_chapter(self.folders.projects_home))
        summary["notice"] = "练习已单独保存。改一改译文，看画面变化，再按 Ctrl+Enter 定稿。"
        return summary

    def close(self):
        self._check_thread()
        if self.session is not None:
            self.before_close()
            session, self.session = self.session, None
            self.serial += 1
            session.close()

    # -- reading

    def summary(self) -> dict | None:
        self._check_thread()
        if self.session is None:
            return None
        project = self.session.project
        overview = project.page_overview(include_scan_status=True)
        pages = [{"id": page.id, "name": page.name, "index": index, **overview.get(page.id, {})}
                 for index, page in enumerate(project.pages(), 1)]
        running = self.running()
        state = self.session.workflow_state(running=running, models_available=models_available(),
                                            review_mode=Preferences().snapshot()["reviewMode"])
        return {
            "path": str(project.path),
            "openId": self.open_id,
            "name": project.path.stem,
            "folder": str(project.path.parent),
            "pages": pages,
            "workflow": workflow_dict(state),
            "modelsAvailable": models_available(),
            "scanning": running,
        }

    def page_thumbnail(self, page_id: int, width: int) -> bytes:
        self._check_thread()
        if self.session is None:
            raise LookupError("没有打开的工程。")
        project = self.session.project
        if page_id not in {p.id for p in project.pages()}:
            raise LookupError("这一页已不在工程中。")
        key = (str(project.path), page_id, project.active_version(page_id), int(width))
        cached = self._thumbs.get(key)
        if cached is not None:
            return cached
        return self._thumbs.put(key, imaging.thumbnail(project.image_bytes(page_id), width))


def _same(a, b) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return False
