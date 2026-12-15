"""UI-agnostic application session facade for Comic Workbench.

A redesigned UI (PySide6, QML, or any other frontend) can instantiate ChapterSession
to orchestrate project state, undo/redo, workflow status, safe OCR refind, split/merge,
and export freshness without touching Workbench window internals.
"""
from __future__ import annotations

from pathlib import Path

from dialogue_service import (
    PageCommitResult, RefindPlan, commit_found_dialogue, plan_find, plan_refind,
    record_scan_cancelled, record_scan_failure,
)
from region_groups import merge_regions_with_undo, split_region_with_undo
from storage import Bubble, Project
from undo_store import UndoManager, UndoOutcome
from workflow_service import PendingContinuation, WorkflowSnapshot, compute_workflow_state, output_signature


class ChapterSession:
    """Self-contained, widget-free controller for one open chapter project."""

    def __init__(self, project: Project, *, max_undo_steps: int = 200):
        self.project = project
        self.undo_manager = UndoManager(max_steps=max_undo_steps)
        self.continuation = PendingContinuation()
        self.last_output: Path | None = None
        # The files the last export wrote, each with its signature: if one is gone or another file
        # stands in its place, the chapter is no longer 已导出.
        self.output_files: tuple[tuple[Path, str | None], ...] = ()
        self.output_revision: tuple[int, int] | None = None
        self._active_batch_id: int | None = None

    def close(self):
        self.continuation.cancel()
        if self._active_batch_id is not None:
            self.undo_manager.finish_batch(self._active_batch_id)
            self._active_batch_id = None
        self.undo_manager.close()
        self.project.close()

    def workflow_state(
        self,
        *,
        running: bool = False,
        models_available: bool = True,
        selected_bubble: Bubble | None = None,
        review_mode: str = "every",
    ) -> WorkflowSnapshot:
        return compute_workflow_state(
            self.project,
            running=running,
            models_available=models_available,
            selected_bubble=selected_bubble,
            last_output=self.last_output,
            output_revision=self.output_revision,
            output_files=self.output_files,
            review_mode=review_mode,
        )

    def mark_exported(self, output_folder: Path, revision: tuple[int, int] | None = None, files=()):
        self.last_output = Path(output_folder)
        self.output_revision = self.project.edit_revision() if revision is None else revision
        self.output_files = tuple((Path(f), output_signature(f)) for f in files)

    def undo(self) -> UndoOutcome | None:
        return self.undo_manager.undo(self.project)

    def redo(self) -> UndoOutcome | None:
        return self.undo_manager.redo(self.project)

    def split_region(self, region: Bubble, parts) -> int:
        primary_id, entry = split_region_with_undo(self.project, region, parts)
        self.undo_manager.push(entry)
        return primary_id

    def merge_regions(self, region: Bubble, other_id: int) -> int:
        primary_id, entry = merge_regions_with_undo(self.project, region, other_id)
        self.undo_manager.push(entry)
        return primary_id

    def delete_regions(self, page_id: int, ids: list[int], *, label: str = "删除对白") -> dict:
        version = self.project.active_version(page_id)
        before_order = [b.id for b in self.project.bubbles(page_id)]
        snapshot = self.project.delete_regions(page_id, ids)
        self.undo_manager.push({
            "kind": "delete", "page": page_id, "version": version,
            "snapshot": snapshot, "before_order": before_order, "label": label,
        })
        return snapshot

    def delete_page(self, page_id: int) -> dict:
        order = [p.id for p in self.project.pages()]
        snapshot = self.project.delete_page(page_id)
        self.undo_manager.push({
            "kind": "page_delete", "page": page_id, "snapshot": snapshot,
            "order": order, "label": "删除页面",
        })
        return snapshot

    def rename_page(self, page_id: int, new_name: str):
        old_name = next(p.name for p in self.project.pages() if p.id == page_id)
        self.project.rename_page(page_id, new_name)
        self.undo_manager.push({
            "kind": "page_rename", "page": page_id, "name": old_name, "label": "重命名页面",
        })

    def set_page_order(self, ids: list[int], *, current_page: int | None = None, label: str = "调整页序"):
        old_order = [p.id for p in self.project.pages()]
        if ids == old_order:
            return False
        self.project.set_page_order(ids)
        self.undo_manager.push({
            "kind": "page_order", "page": current_page or ids[0], "order": old_order, "label": label,
        })
        return True

    def plan_find(self, page_ids=None) -> tuple[list[int], dict[int, int]]:
        return plan_find(self.project, page_ids)

    def plan_refind(self, page_ids=None) -> RefindPlan:
        return plan_refind(self.project, page_ids)

    def begin_ocr_batch(self, label: str = "自动找对白") -> int:
        if self._active_batch_id is not None:
            self.undo_manager.finish_batch(self._active_batch_id)
        self._active_batch_id = self.undo_manager.begin_batch(label)
        return self._active_batch_id

    def commit_ocr_page(
        self,
        page_id: int,
        expected_version: int,
        found,
        *,
        mode: str = "find",
        candidate_replace_ids=None,
    ) -> PageCommitResult:
        result = commit_found_dialogue(
            self.project, page_id, expected_version, found,
            mode=mode, candidate_replace_ids=candidate_replace_ids,
        )
        if result.delta is not None and self._active_batch_id is not None:
            self.undo_manager.append_batch_item(self._active_batch_id, result.delta)
        return result

    def record_ocr_failure(self, page_id: int, expected_version: int, error: str):
        record_scan_failure(self.project, page_id, expected_version, error)

    def record_ocr_cancelled(self, page_ids: list[int], expected_versions: dict[int, int]):
        record_scan_cancelled(self.project, page_ids, expected_versions)

    def finish_ocr_batch(self, label: str | None = None):
        if self._active_batch_id is not None:
            if label:
                self.undo_manager.update_batch_label(self._active_batch_id, label)
            self.undo_manager.finish_batch(self._active_batch_id)
            self._active_batch_id = None
