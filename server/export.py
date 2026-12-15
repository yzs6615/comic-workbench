"""导出整章 for the web UI: export_dialog.ExportDialog's nine formats and export_actions' delivery.

Every file is written by exports.py / export_formats.py — the functions the desktop app calls, and
the same ``render_page_layers`` the canvas previews with — so what the page shows is what the
files contain. This module only answers in the dialog's words: where each format goes, what it
writes, and what the status bar said when it finished. A finished chapter export is recorded on
the session (``ChapterSession.mark_exported``) with the revision it started from, so the step
track's 导出 lights up only while the files still match the chapter.
"""
from __future__ import annotations

from pathlib import Path

from export_dialog import FORMATS, PAGE_FORMATS
from exports import export_chapter, export_effect_layer, export_folder, export_page, export_pages, file_signature

DIRECTIONS = (("auto", "翻页方向 · 根据原文自动判断"), ("rtl", "从右向左翻页"), ("ltr", "从左向右翻页"))
PAGE_FILES = (".png", ".jpg", ".jpeg", ".webp", ".psd")
NO_PAGES = "请先导入漫画，再导出。"


def _formats():
    for heading, options in FORMATS:
        for name, extension, description in options:
            yield heading, name, extension, description


NAMES = {extension: name for _, name, extension, _ in _formats()}


def _absolute(raw: str | None, what: str) -> Path | None:
    if raw is None or not str(raw).strip():
        return None
    path = Path(str(raw).strip().strip('"'))
    if not path.is_absolute():
        raise ValueError(f"请填写{what}的完整路径。")
    return path


class Export:
    def __init__(self, host, editor):
        self.host = host
        self.editor = editor

    @property
    def project(self):
        return self.editor.project

    def _pages(self):
        pages = self.project.pages()
        if not pages:
            raise ValueError(NO_PAGES)
        return pages

    @staticmethod
    def target(folder: Path, extension: str, stem: str) -> Path:
        """ExportDialog.refresh: PNG fills the folder, other image formats get their own subfolder,
        a chapter file is named after the project."""
        if extension in PAGE_FORMATS:
            return folder if extension == ".png" else folder / NAMES[extension]
        return folder / (stem + extension)

    # -- the dialog

    def plan(self, folder: str | None = None) -> dict:
        project = self.project
        count = len(self._pages())
        default = export_folder(project.path)
        base = _absolute(folder, "导出位置") or default
        stem = project.path.stem
        formats = []
        for heading, name, extension, description in _formats():
            target = self.target(base, extension, stem)
            per_page = extension in PAGE_FORMATS
            seen = None if per_page else file_signature(target)
            formats.append({
                "group": heading, "name": name, "extension": extension, "description": description,
                "target": str(target), "perPage": per_page,
                # ``seen``: the file there now; 替换 hands it back, and only that file is replaced.
                "exists": seen is not None, "seen": seen or "",
                "summary": f"每页一份   ·   {count} 个文件" if per_page else "整章合并为 1 个文件",
            })
        session = self.host.session
        last = session.last_output if session is not None else None
        return {
            "folder": str(base), "default": str(default), "stem": stem, "pages": count,
            "heading": f"共 {count} 页   ·   按当前版本和页序",
            "formats": formats,
            "directions": [{"value": value, "label": label} for value, label in DIRECTIONS],
            "lastOutput": str(last) if last is not None and last.is_dir() else None,
        }

    def check(self, extension: str, folder: str | None, replace: bool, seen: str = "") -> tuple[Path, str | None]:
        """Before the job starts: a known format, and a chapter file is replaced only when asked.
        ``seen``: the file the user agreed to replace, as the plan described it when asking; a file
        there now that is not that one (it appeared, or changed since) is never replaced: asked
        again. Returns the file agreed to (None: nothing there), checked once more as it is written."""
        if extension not in NAMES:
            raise ValueError("不支持该导出格式。")
        self._pages()
        base = _absolute(folder, "导出位置") or export_folder(self.project.path)
        target = self.target(base, extension, self.project.path.stem)
        now = None if extension in PAGE_FORMATS else file_signature(target)
        if now is not None and not replace:
            raise RuntimeError(f"「{target.name}」已经存在，要替换它吗？")
        if now is not None and seen != now:
            raise RuntimeError(f"「{target.name}」在询问之后又被改过，没有替换。要替换现在这份吗？")
        return target, now

    def run(self, job, extension: str, target: Path, direction: str = "auto", agreed: str | None = None) -> dict:
        """ExportActions.export_to's perform + done, reporting each page to the job."""
        project = self.project
        if direction not in ("auto", "rtl", "ltr"):
            raise ValueError("阅读方向必须为 auto、rtl 或 ltr。")
        started = project.edit_revision()
        total = len(self._pages())
        job.report("正在导出整章…", done=0, total=total)
        seen = [0]

        def progress(message: str):
            job.report(message.strip(), done=seen[0])
            seen[0] += 1

        if extension in PAGE_FORMATS:
            written = export_pages(project, target, progress, extension=extension)
            folder = written[0].parent
            message = f"已导出 {len(written)} 页到「{folder.name}」。"
            files = [str(path) for path in written]
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            export_chapter(project, target, progress, epub_direction=direction,
                           replace=agreed is not None, expect=agreed)
            folder = target.parent
            message = f"已导出到「{folder.name}」：{target.name}"
            files = [str(target)]
        job.report(message, done=total)
        session = self.host.session
        if session is not None:
            session.mark_exported(folder, started, files)
        return {"folder": str(folder), "files": files, "message": message, "extension": extension,
                "name": NAMES[extension]}

    # -- 打开导出文件夹

    def output(self) -> dict:
        session = self.host.session
        last = session.last_output if session is not None else None
        if last is not None and not last.is_dir():
            # Exported before, and that folder is gone: not "never exported".
            return {"path": None, "message": f"上次导出到「{last.name}」，现在找不到这个文件夹了，可能已被移走或删除。请重新导出。"}
        folder = last or export_folder(self.project.path)
        if not folder.is_dir():
            return {"path": None, "message": f"还没有导出过。导出后会放在工程旁的「{folder.name}」文件夹。"}
        return {"path": str(folder), "message": ""}

    # -- one page, its sound-effect layer, or the chapter book saved elsewhere (…另存到…)

    def file_target(self, kind: str, raw: str, page_id: int | None) -> Path:
        path = _absolute(raw, "文件")
        if path is None:
            raise ValueError("请填写文件的完整路径。")
        if kind == "book":
            self._pages()
            return path if path.suffix else path.with_suffix(".cbz")
        if page_id not in {p.id for p in self._pages()}:
            raise LookupError("找不到这一页，请重新打开工程。")
        if not path.suffix:
            return path.with_suffix(".png")
        if kind == "page" and path.suffix.lower() not in PAGE_FILES:
            raise ValueError("请使用以下扩展名之一：.png, .jpg, .jpeg, .webp, .psd")
        return path

    def suggest(self, kind: str, page_id: int | None) -> dict:
        """The name the desktop dialog proposed, in the export folder when it already exists."""
        project = self.project
        folder = export_folder(project.path)
        start = folder if folder.is_dir() else project.path.parent
        if kind == "book":
            return {"folder": str(start), "name": project.path.stem + ".cbz"}
        page = next((p for p in self._pages() if p.id == page_id), None)
        if page is None:
            raise LookupError("找不到这一页，请重新打开工程。")
        suffix = "-拟声词.png" if kind == "effects" else "-译文.png"
        return {"folder": str(start), "name": Path(page.name).stem + suffix}

    def exists(self, kind: str, raw: str, page_id: int | None) -> dict:
        """Whether the chosen file is there, and what it is now (``seen``): replacing it, once agreed
        to, replaces only that file, never one changed since."""
        target = self.file_target(kind, raw, page_id)
        seen = file_signature(target)
        return {"path": str(target), "exists": seen is not None, "seen": seen or ""}

    def write_file(self, job, kind: str, raw: str, page_id: int | None, seen: str = "") -> dict:
        """ExportActions.start_export: one file, then 「已导出到 …」. ``seen``: the file there that the
        user agreed to replace (exists' answer); without it, nothing that is there is replaced."""
        target = self.file_target(kind, raw, page_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        job.report("正在导出…", done=0, total=1)
        agreed = {"replace": bool(seen), "expect": seen or None}
        if kind == "book":
            export_chapter(self.project, target, **agreed)
        elif kind == "effects":
            export_effect_layer(self.project, page_id, target, **agreed)
        else:
            export_page(self.project, page_id, target, **agreed)
        job.report(done=1)
        return {"path": str(target), "message": f"已导出到 {target}"}
