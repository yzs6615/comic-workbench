"""UI-independent automatic dialogue detection, safe two-stage refind, and commit services."""
from __future__ import annotations

from dataclasses import dataclass, replace

from auto_dialogue import box_overlap, lettering_pixels, polygon_box


@dataclass(frozen=True)
class RefindPlan:
    page_ids: list[int]
    expected_versions: dict[int, int]
    replaceable_ids: dict[int, list[int]]

    @property
    def replaceable_count(self) -> int:
        return sum(len(ids) for ids in self.replaceable_ids.values())


@dataclass(frozen=True)
class PageCommitResult:
    page_id: int
    version_id: int
    added_ids: list[int]
    removed_count: int
    preserved_on_empty: bool = False
    skipped_stale: bool = False
    delta: dict | None = None


def plan_find(project, page_ids=None) -> tuple[list[int], dict[int, int]]:
    """Capture requested pages and their active versions before launching background OCR."""
    ids = [p.id for p in project.pages()] if page_ids is None else [i for i in page_ids if i is not None]
    existing = {p.id for p in project.pages()}
    ids = [pid for pid in ids if pid in existing]
    versions = {pid: project.active_version(pid) for pid in ids}
    return ids, versions


def plan_refind(project, page_ids=None) -> RefindPlan:
    """Plan a safe refind without deleting any existing dialogue before OCR completes."""
    ids, versions = plan_find(project, page_ids)
    replaceable = {}
    with project.transaction():
        for pid in ids:
            replaceable[pid] = [b.id for b in project.bubbles(pid) if project.is_bubble_replaceable(b)]
    return RefindPlan(ids, versions, replaceable)


def commit_found_dialogue(
    project,
    page_id: int,
    expected_version: int,
    found,
    *,
    mode: str = "find",
    candidate_replace_ids: list[int] | set[int] | None = None,
) -> PageCommitResult:
    """Atomically apply one page's OCR results while protecting all human edits.

    In 'refind' mode:
    - Re-checks `is_bubble_replaceable` on the live DB state so edits made while OCR
      was running in the background are never overwritten.
    - If replaceable regions exist on this page and OCR returned an empty list,
      keeps the existing regions intact (empty-result protection) rather than wiping data.
    """
    existing_pages = {p.id for p in project.pages()}
    if page_id not in existing_pages:
        return PageCommitResult(page_id, expected_version, [], 0, skipped_stale=True)

    with project.transaction():
        if project.active_version(page_id) != expected_version:
            return PageCommitResult(page_id, expected_version, [], 0, skipped_stale=True)

        current_bubbles = project.bubbles(page_id)
        before_order = [b.id for b in current_bubbles]
        before_scan = project.scan_state(page_id, expected_version)

        replace_set = set(candidate_replace_ids or ()) if mode == "refind" else set()
        to_remove = [b.id for b in current_bubbles if b.id in replace_set and project.is_bubble_replaceable(b)]

        if mode == "refind" and to_remove and not found:
            # Empty-result protection: never wipe existing OCR dialogue with an empty anomaly.
            return PageCommitResult(page_id, expected_version, [], 0, preserved_on_empty=True, delta=None)

        remove_set = set(to_remove)
        protected_boxes = [polygon_box(b.points) for b in current_bubbles if b.id not in remove_set]
        fresh = [item for item in found
                 if not any(box_overlap(polygon_box(item.points), box) > 0.4 for box in protected_boxes)]

        if mode == "refind" and to_remove and not fresh:
            # Every candidate fell on protected boxes; do not silently destroy existing regions.
            return PageCommitResult(page_id, expected_version, [], 0, preserved_on_empty=True, delta=None)

        removed_snapshot = project.delete_regions(page_id, to_remove) if to_remove else None
        added_ids = []
        for item in fresh:
            # The translation starts as large as the original lettering; it shrinks only if it must to fit.
            # It also runs the way the original does: vertical originals get columns read right to left.
            # Lettering drawn on the artwork stays as drawn; its translation goes, small, in the box beside it.
            beside = getattr(item, "beside", None)
            size = getattr(item, "caption_size", None) if beside else None
            bubble = project.add_bubble(page_id, item.points, size or lettering_pixels(getattr(item, "glyph", 0.0)),
                                        writing="vertical" if getattr(item, "vertical", False) else "horizontal")
            project.update_bubble(replace(bubble, source=item.text, source_origin="ocr", layout_points=beside))
            project.mark_found(bubble.id)   # as found: a later re-find may still replace it
            added_ids.append(bubble.id)

        project.mark_scanned(page_id, version_id=expected_version)
        after_order = [b.id for b in project.bubbles(page_id)]
        after_scan = project.scan_state(page_id, expected_version)

        changed = bool(to_remove or added_ids or before_scan != after_scan)
        delta = None
        if changed:
            delta = {
                "page": page_id,
                "version": expected_version,
                "removed_snapshot": removed_snapshot,
                "added_ids": added_ids,
                # Also capture the exact result *before* any later user edits. Never
                # delete a newly translated region merely because its id still matches.
                "added_snapshot": project.snapshot_regions(page_id, added_ids) if added_ids else None,
                "before_order": before_order,
                "after_order": after_order,
                "before_scan": before_scan,
                "after_scan": after_scan,
            }
        return PageCommitResult(page_id, expected_version, added_ids, len(to_remove), delta=delta)


def record_scan_failure(project, page_id: int, expected_version: int, error: str):
    """Mark a page version as failed so it is never misclassified as an empty no-dialogue page."""
    if page_id not in {p.id for p in project.pages()}:
        return
    with project.transaction():
        if project.active_version(page_id) != expected_version:
            return
        project.set_scan_state(page_id, "failed", version_id=expected_version, error=error or "识别失败")


def record_scan_cancelled(project, page_ids: list[int], expected_versions: dict[int, int]):
    """Mark unprocessed pages in a cancelled run without overwriting completed pages."""
    existing = {p.id for p in project.pages()}
    with project.transaction():
        for page_id in page_ids:
            if page_id not in existing:
                continue
            ver = expected_versions.get(page_id)
            if ver is None or project.active_version(page_id) != ver:
                continue
            status, _ = project.scan_state(page_id, ver)
            if status in ("unscanned", "scanning"):
                project.set_scan_state(page_id, "cancelled", version_id=ver)
