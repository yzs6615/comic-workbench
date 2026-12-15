"""The page tools of the open chapter, as the desktop window's 页面处理 menu does them.

* 裁边与超分 (preprocess_dialog.PreparationDialog → page_edits.store_prepared_page): a suggested or
  typed crop and an optional local 2× FSRCNN upscale, saved as a new processed version of the page.
  Dialogue wholly inside the crop is carried over; the rest stays with the earlier version.
* 切换图片版本 (Workbench.switch_version): the original or any processed version made active.
* Windows 文字识别 · 本页（逐条确认）(Workbench.recognize_page → ocr_review.OcrReviewDialog): the
  whole page read by Windows OCR, every line confirmed before it becomes a dialogue region. Lines
  over an existing region are skipped, as the dialog skipped them.

None of these are in the chapter undo, as in the desktop window: a processed version is undone by
switching back to the earlier one.
"""
from __future__ import annotations

import math
import threading
from dataclasses import replace

from PySide6.QtCore import QRect
from PySide6.QtGui import QImage

from ocr_review import prepare_candidates, reading_order
from page_edits import store_prepared_page
from preprocessing import PreparedPage, suggest_crop, upscale_2x

from .runs import may_stop

PAGE_STALE = "页面版本已在其他地方改变，请重新打开裁边与超分。"
OCR_STALE = "页面版本或识别结果已经变化，请重新识别本页。"
TILE = 256                       # preprocessing.upscale_2x's tile: one cancel check per tile


def version_label(versions: list[int], version: int) -> str:
    number = versions.index(version) if version in versions else 0
    return "原图" if number == 0 else f"处理版 {number}"


class PageTools:
    def __init__(self, host, editor):
        self.host, self.editor = host, editor
        self._lock = threading.Lock()
        self._job: dict | None = None
        self._recognized: dict | None = None

    @property
    def project(self):
        return self.editor.project

    # -- 裁边与超分 (core thread unless noted)

    def source(self, page_id: int, version: int) -> bytes:
        """The page as the dialog was opened on it; refused once its version has changed."""
        self.editor._page(page_id)
        if self.project.active_version(page_id) != version:
            raise ValueError(PAGE_STALE)
        return self.project.image_bytes(page_id)

    @staticmethod
    def suggest(data: bytes) -> dict:
        """PreparationDialog.guess_margins (any thread): suggest_crop as four margins."""
        image = QImage.fromData(data)
        if image.isNull():
            raise ValueError("无法读取这一页的图片。")
        try:
            r = suggest_crop(image)
        except Exception as exc:                 # the dialog went on with typed margins
            return {"found": False, "error": f"边框建议失败，可手动输入四边距离。{exc}",
                    "left": 0, "top": 0, "right": 0, "bottom": 0}
        return {"found": r != image.rect(), "error": "", "left": r.x(), "top": r.y(),
                "right": image.width() - r.x() - r.width(), "bottom": image.height() - r.y() - r.height()}

    def begin(self, page_id: int, scale: int, run: str, open_id: str) -> dict:
        """``run`` is the page's own name for this processing, so 取消 stops this one only. Begun
        before the page is even read, so a 取消 for this run finds it from the first moment."""
        with self._lock:
            if self._job is not None:
                raise RuntimeError("另一页正在处理，完成后再试。")
            self._job = {"pageId": page_id, "scale": scale, "done": 0, "total": 0, "cancel": threading.Event(),
                         "run": run, "openId": open_id, "storing": False}
            return self._job

    def go_on(self, job: dict, *, storing: bool = False):
        """Between the steps (page read, model run, saving): stop here if this run was cancelled.
        Once its result is being saved (``storing``) a 取消 is too late and leaves it alone, so the
        answer to that 取消 (cancelling: false) says what really happens."""
        with self._lock:
            if job["cancel"].is_set():
                raise RuntimeError("已取消超分。" if job["scale"] == 2 else "已取消处理。")
            job["storing"] = storing

    def end(self, job: dict):
        with self._lock:
            if self._job is job:
                self._job = None

    def cancel(self, run: str = "") -> dict:
        """Only the processing the request means: its opening and run (server/runs.py)."""
        with self._lock:
            job = self._job
            if may_stop(self.host, job["openId"] if job else None, job["run"] if job else None, run) \
                    and not job["storing"]:
                job["cancel"].set()
            return self.progress_locked()

    def progress(self) -> dict:
        with self._lock:
            return self.progress_locked()

    def progress_locked(self) -> dict:
        job = self._job
        if job is None:
            return {"running": False}
        return {"running": True, "pageId": job["pageId"], "scale": job["scale"], "done": job["done"],
                "total": job["total"], "cancelling": job["cancel"].is_set(), "run": job["run"]}

    def make(self, job: dict, data: bytes, margins: dict, scale: int) -> PreparedPage:
        """PreparationDialog.apply (a worker thread): the crop, then the cancellable upscale."""
        image = QImage.fromData(data)
        if image.isNull():
            raise ValueError("无法读取这一页的图片。")
        crop = image.rect().adjusted(margins["left"], margins["top"], -margins["right"], -margins["bottom"])
        if crop.isEmpty() or min(margins.values()) < 0:
            raise ValueError("四边的裁剪量过大，请保留至少一个像素。")
        if crop == image.rect() and scale == 1:
            raise ValueError("没有要应用的处理：请裁剪边框或开启超分。")
        output = image if crop == image.rect() else image.copy(crop)
        if output.isNull():
            raise ValueError("可用内存不足，无法生成裁剪结果。")
        if scale == 1:
            return PreparedPage(output, QRect(crop), 1)
        job["total"] = math.ceil(output.width() / TILE) * math.ceil(output.height() / TILE)

        def cancelled():
            if job["cancel"].is_set():
                return True
            job["done"] = min(job["total"], job["done"] + 1)
            return False

        try:
            result = upscale_2x(output, cancelled)
        except InterruptedError:
            raise RuntimeError("已取消超分。") from None
        except (FileNotFoundError, MemoryError) as exc:
            raise ValueError(f"超分失败，可调整设置后重试。{exc}") from None
        job["done"] = job["total"]
        return PreparedPage(result, QRect(crop), 2)

    def store(self, page_id: int, prepared: PreparedPage, version: int) -> str:
        copied, skipped = store_prepared_page(self.project, page_id, prepared, expected_version=version)
        return f"处理版已保存，沿用 {copied} 处对白。裁边涉及的 {skipped} 处保留在上一版本。"

    # -- 切换图片版本

    def use_version(self, page_id: int, version: int) -> str:
        project = self.project
        self.editor._page(page_id)
        versions = project.versions(page_id)
        project.use_version(page_id, version)
        return f"已切换到{version_label(versions, version)}。"

    # -- 本页已人工核对，标记识别完成 (Workbench.mark_page_checked)

    def mark_checked(self, page_id: int) -> str:
        self.editor._page(page_id)
        self.project.mark_scanned(page_id)
        return "本页已标记为人工核对完成。"

    # -- Windows 文字识别 · 本页（逐条确认）

    def page_source(self, page_id: int) -> tuple[bytes, int]:
        self.editor._page(page_id)
        return self.project.image_bytes(page_id), self.project.active_version(page_id)

    @staticmethod
    def read(data: bytes, language: str):
        """Workbench.recognize_page's job (a worker thread): every line Windows OCR finds."""
        from ocr_engine import recognize
        return recognize(QImage.fromData(data), language, None)

    def candidates(self, page_id: int, version: int, lines) -> dict:
        """OcrReviewDialog's list: reading orders both ways, lines over existing regions blocked."""
        project = self.project
        if project.active_version(page_id) != version:
            raise ValueError(OCR_STALE)
        found = prepare_candidates(lines, project.bubbles(page_id))
        self._recognized = {
            "path": str(project.path), "pageId": page_id, "version": version,
            "sources": {tuple(map(tuple, line.points)): line.text.strip() for line in lines},
            "blocked": {tuple(map(tuple, c.points)) for c in found if c.blocked},
        }
        return {
            "pageId": page_id, "version": version,
            "candidates": [{"id": c.id, "points": [list(p) for p in c.points], "text": c.text,
                            "blocked": c.blocked, "checked": c.checked} for c in found],
            "ltr": [c.id for c in reading_order(found, False)],
            "rtl": [c.id for c in reading_order(found, True)],
        }

    def add(self, page_id: int, version: int, lines: list[dict]) -> tuple[str, int | None]:
        """review_lines' answer written as recognize_page wrote it: in the list's order, then scanned."""
        project = self.project
        recognized = self._recognized
        if (recognized is None or recognized["path"] != str(project.path) or recognized["pageId"] != page_id
                or recognized["version"] != version or project.active_version(page_id) != version):
            raise ValueError(OCR_STALE)
        chosen = []
        for line in lines:
            points = [(float(x), float(y)) for x, y in line["points"]]
            key = tuple(points)
            if key not in recognized["sources"] or key in recognized["blocked"]:
                raise ValueError(OCR_STALE)
            text = str(line["text"]).strip()
            if text:
                chosen.append((points, text))
        if not chosen:
            raise ValueError("请至少勾选一条有原文的对白。")
        bubble = None
        with project.transaction():
            for points, text in chosen:
                bubble = project.add_bubble(page_id, points)
                origin = "ocr" if recognized["sources"].get(tuple(points)) == text else "manual"
                project.update_bubble(replace(bubble, source=text, source_origin=origin))
            project.mark_scanned(page_id)
        self._recognized = None
        return f"已添加 {len(chosen)} 处原文。", bubble.id if bubble else None

    def close(self):
        """The chapter is closing: whatever is being processed stops (no request to check)."""
        with self._lock:
            if self._job is not None:
                self._job["cancel"].set()
        self._recognized = None
