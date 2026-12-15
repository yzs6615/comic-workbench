"""Durable, spill-to-disk undo and redo history for comic projects.

Heavy snapshots (deleted pages, generated ink PNGs, 100-page recognition batches)
are stored compressed inside a private unnamed temporary SQLite database so RAM
usage stays small while keeping single-step undo/redo atomic and consistent.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import pickle
import sqlite3
import zlib


class StaleUndoError(ValueError):
    """Raised when an undo/redo step targets a permanently missing page or bubble."""


@dataclass(frozen=True)
class UndoOutcome:
    kind: str
    label: str
    page_id: int | None
    selected_id: int | None = None
    switched_version: bool = False
    reload_pages: bool = False
    affected_pages: tuple[int, ...] = ()
    skipped_pages: tuple[int, ...] = ()


def _pack(value) -> bytes:
    return zlib.compress(pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL), level=1)


def _unpack(blob: bytes):
    return pickle.loads(zlib.decompress(blob))


class UndoManager:
    """Project-scoped undo/redo stack with atomic batch support."""

    def __init__(self, max_steps: int = 200):
        self.max_steps = max(1, int(max_steps))
        self._db: sqlite3.Connection | None = None
        self._undo_ids: list[int] = []
        self._redo_ids: list[int] = []
        self._open_batches: dict[int, dict] = {}
        self._reset_db()

    def _reset_db(self):
        if self._db is not None:
            try:
                self._db.close()
            except sqlite3.Error:
                pass
        # Unnamed temporary database: SQLite spills to disk automatically when large
        # and deletes the backing file immediately on close.
        db = sqlite3.connect("", isolation_level=None)
        db.execute("PRAGMA temp_store = FILE")
        db.execute("""CREATE TABLE steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            label TEXT NOT NULL,
            payload BLOB NOT NULL
        )""")
        db.execute("""CREATE TABLE batch_items (
            step_id INTEGER NOT NULL,
            seq INTEGER NOT NULL,
            payload BLOB NOT NULL,
            PRIMARY KEY (step_id, seq)
        )""")
        self._db = db
        self._undo_ids.clear()
        self._redo_ids.clear()
        self._open_batches.clear()

    def close(self):
        if self._db is not None:
            try:
                self._db.close()
            except sqlite3.Error:
                pass
            self._db = None
        self._undo_ids.clear()
        self._redo_ids.clear()
        self._open_batches.clear()

    def clear(self):
        self._reset_db()

    def __len__(self) -> int:
        return len(self._undo_ids)

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_ids) and not self._open_batches

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_ids) and not self._open_batches

    @property
    def undo_count(self) -> int:
        return len(self._undo_ids)

    @property
    def redo_count(self) -> int:
        return len(self._redo_ids)

    def _delete_step_rows(self, step_ids: list[int]):
        if not step_ids or self._db is None:
            return
        marks = ",".join("?" * len(step_ids))
        self._db.execute(f"DELETE FROM batch_items WHERE step_id IN ({marks})", step_ids)
        self._db.execute(f"DELETE FROM steps WHERE id IN ({marks})", step_ids)

    def _clear_redo(self):
        if self._redo_ids:
            self._delete_step_rows(self._redo_ids)
            self._redo_ids.clear()

    def _prune_old(self):
        # Do not evict a running OCR batch when the user edits other pages.
        count = len(self._undo_ids) - self.max_steps
        if count > 0:
            overflow = [step for step in self._undo_ids if step not in self._open_batches][:count]
            self._undo_ids = [step for step in self._undo_ids if step not in overflow]
            self._delete_step_rows(overflow)

    def push(self, entry: dict) -> int:
        """Record one undoable user action."""
        if self._db is None:
            self._reset_db()
        self._clear_redo()
        kind = entry["kind"]
        label = entry.get("label", kind)
        step_id = self._db.execute(
            "INSERT INTO steps(kind, label, payload) VALUES (?,?,?)",
            (kind, label, _pack(entry)),
        ).lastrowid
        self._undo_ids.append(step_id)
        self._prune_old()
        return step_id

    def begin_batch(self, label: str, *, kind: str = "batch_regions", meta: dict | None = None) -> int:
        """Start a multi-page logical undo unit that streams deltas to temp SQLite."""
        if self._db is None:
            self._reset_db()
        payload = {"kind": kind, "label": label, **(meta or {})}
        step_id = self._db.execute(
            "INSERT INTO steps(kind, label, payload) VALUES (?,?,?)",
            (kind, label, _pack(payload)),
        ).lastrowid
        self._open_batches[step_id] = {"seq": 0, "committed": False, "kind": kind, "label": label}
        return step_id

    def append_batch_item(self, batch_id: int, item: dict):
        """Attach one committed page delta to an open batch and push batch onto undo stack on first item."""
        info = self._open_batches.get(batch_id)
        if info is None or self._db is None:
            raise ValueError("识别批次已结束，不能添加新的撤销记录。")
        seq = info["seq"]
        self._db.execute(
            "INSERT INTO batch_items(step_id, seq, payload) VALUES (?,?,?)",
            (batch_id, seq, _pack(item)),
        )
        info["seq"] += 1
        if not info["committed"]:
            self._clear_redo()
            self._undo_ids.append(batch_id)
            self._prune_old()
            info["committed"] = True

    def update_batch_label(self, batch_id: int, label: str):
        info = self._open_batches.get(batch_id)
        if info is None or self._db is None:
            return
        info["label"] = label
        row = self._db.execute("SELECT payload FROM steps WHERE id=?", (batch_id,)).fetchone()
        if row is not None:
            data = _unpack(row[0])
            data["label"] = label
            self._db.execute("UPDATE steps SET label=?, payload=? WHERE id=?", (label, _pack(data), batch_id))

    def finish_batch(self, batch_id: int):
        """Finalize an open batch; discard it automatically if no page changed."""
        info = self._open_batches.pop(batch_id, None)
        if info is None or self._db is None:
            return
        if not info["committed"]:
            self._delete_step_rows([batch_id])

    def _load_step(self, step_id: int) -> tuple[str, str, dict]:
        row = self._db.execute("SELECT kind, label, payload FROM steps WHERE id=?", (step_id,)).fetchone()
        if row is None:
            raise ValueError("撤销记录已失效。")
        return row[0], row[1], _unpack(row[2])

    def _save_step_payload(self, step_id: int, data: dict):
        self._db.execute("UPDATE steps SET payload=? WHERE id=?", (_pack(data), step_id))

    def undo(self, project) -> UndoOutcome | None:
        if not self.can_undo or self._db is None:
            return None
        step_id = self._undo_ids[-1]
        kind, label, entry = self._load_step(step_id)
        try:
            outcome = self._apply(project, step_id, kind, label, entry, reverse=True)
        except StaleUndoError:
            self._undo_ids.pop()
            self._delete_step_rows([step_id])
            raise
        self._undo_ids.pop()
        if outcome.skipped_pages and not outcome.affected_pages:
            self._delete_step_rows([step_id])
        else:
            self._redo_ids.append(step_id)
        return outcome

    def redo(self, project) -> UndoOutcome | None:
        if not self.can_redo or self._db is None:
            return None
        step_id = self._redo_ids[-1]
        kind, label, entry = self._load_step(step_id)
        try:
            outcome = self._apply(project, step_id, kind, label, entry, reverse=False)
        except StaleUndoError:
            self._redo_ids.pop()
            self._delete_step_rows([step_id])
            raise
        self._redo_ids.pop()
        if outcome.skipped_pages and not outcome.affected_pages:
            self._delete_step_rows([step_id])
        else:
            self._undo_ids.append(step_id)
        return outcome

    def _apply(self, project, step_id: int, kind: str, label: str, entry: dict, *, reverse: bool) -> UndoOutcome:
        if kind.startswith("page_"):
            return self._apply_page_step(project, step_id, kind, label, entry, reverse=reverse)
        if kind == "batch_regions":
            return self._apply_batch_step(project, step_id, label, reverse=reverse)
        return self._apply_region_step(project, step_id, kind, label, entry, reverse=reverse)

    def _apply_page_step(self, project, step_id: int, kind: str, label: str, entry: dict, *, reverse: bool) -> UndoOutcome:
        with project.transaction():
            if kind == "page_delete":
                if reverse:
                    project.restore_page(entry["snapshot"])
                    existing = {p.id for p in project.pages()}
                    order = [i for i in entry["order"] if i in existing]
                    missing = [p.id for p in project.pages() if p.id not in set(order)]
                    project.set_page_order(order + missing)
                    return UndoOutcome(kind, label, entry["page"], None, reload_pages=True, affected_pages=(entry["page"],))
                else:
                    entry["order"] = [p.id for p in project.pages()]
                    entry["snapshot"] = project.delete_page(entry["page"])
                    self._save_step_payload(step_id, entry)
                    rest = [i for i in entry["order"] if i != entry["page"]]
                    next_page = rest[min(entry["order"].index(entry["page"]), len(rest) - 1)] if rest else None
                    return UndoOutcome(kind, label, next_page, None, reload_pages=True, affected_pages=(entry["page"],))
            if kind == "page_order":
                current_order = [p.id for p in project.pages()]
                target_order = entry["order"] if reverse else entry["after_order"]
                if reverse:
                    entry["after_order"] = current_order
                    self._save_step_payload(step_id, entry)
                else:
                    entry["order"] = current_order
                    self._save_step_payload(step_id, entry)
                project.set_page_order(target_order)
                return UndoOutcome(kind, label, entry["page"], None, reload_pages=True)
            if kind == "page_rename":
                current_name = next((p.name for p in project.pages() if p.id == entry["page"]), None)
                if current_name is None:
                    raise StaleUndoError("该页已不存在，无法撤销。")
                target_name = entry["name"] if reverse else entry["after_name"]
                if reverse:
                    entry["after_name"] = current_name
                    self._save_step_payload(step_id, entry)
                else:
                    entry["name"] = current_name
                    self._save_step_payload(step_id, entry)
                project.rename_page(entry["page"], target_name)
                return UndoOutcome(kind, label, entry["page"], None, reload_pages=True, affected_pages=(entry["page"],))
        raise ValueError(f"未知的页面撤销类型：{kind}")

    def _apply_region_step(self, project, step_id: int, kind: str, label: str, entry: dict, *, reverse: bool) -> UndoOutcome:
        page_id = entry["page"]
        existing_pages = {p.id for p in project.pages()}
        if page_id not in existing_pages:
            raise StaleUndoError("该页已不存在，无法撤销。")
        version = entry["version"]
        if version not in project.versions(page_id):
            raise StaleUndoError("该页面版本已不存在，无法撤销。")
        switched = False
        selected = None
        with project.transaction():
            switched = project.active_version(page_id) != version
            if switched:
                project.use_version(page_id, version)
            current = {b.id: b for b in project.bubbles(page_id)}
            if kind == "shape":
                bid = entry["id"]
                if bid not in current:
                    raise StaleUndoError("该对白已被拆分、合并或删除，无法撤销这一步。")
                cur = current[bid]
                cur_state = (list(cur.points), cur.erase_points, cur.layout_points, project.is_shape_manual(bid))
                if reverse:
                    entry["after_shape"] = cur_state
                    pts, erase, layout = entry["points"], entry["erase"], entry["layout"]
                    manual = entry.get("shape_manual", False)
                else:
                    pts, erase, layout, manual = entry["after_shape"]
                self._save_step_payload(step_id, entry)
                project.update_bubble(
                    replace(cur, points=pts, erase_points=erase, layout_points=layout),
                    preserve_translation_state=True,
                )
                project.set_shape_manual(bid, manual)
                selected = bid
            elif kind == "confirm":
                if reverse:
                    after_states = []
                    for bid, _old_state, _old_lang, text in entry["states"]:
                        if bid in current and current[bid].translation == text:
                            # With the source it was final against: a redo needs both still as they are.
                            after_states.append((bid, current[bid].translation_state, current[bid].translation_language,
                                                 text, current[bid].source))
                    entry["after_states"] = after_states
                    self._save_step_payload(step_id, entry)
                    restored = project.restore_translation_states(entry["states"])
                    if restored == 0:
                        raise StaleUndoError("该定稿记录已因后续修改而失效。")
                else:
                    # Made final again only as a whole, and only where the source and translation are
                    # still the pair that was final: one changed since (a new source under the old
                    # translation, say) is looked over again, not made final unseen.
                    states = entry.get("after_states", [])
                    for item in states:
                        bid, text = item[0], item[3]
                        source = item[4] if len(item) > 4 else None
                        if bid not in current or current[bid].translation != text or (
                                source is not None and current[bid].source != source):
                            raise StaleUndoError(
                                "撤销之后这句的原文或译文改过，没有重新定稿。请看过现在的原文和译文，再按 Ctrl+Enter 定稿。")
                    for bid, state, lang, text, *_ in states:
                        project.set_translation(current[bid], text, state, lang)
                selected = entry.get("id")
            elif kind == "create":
                if reverse:
                    present_ids = [bid for bid in entry["ids"] if bid in current]
                    entry["redo_snapshot"] = project.snapshot_regions(page_id, present_ids, version_id=version) if present_ids else None
                    entry["after_order"] = [b.id for b in project.bubbles(page_id)]
                    self._save_step_payload(step_id, entry)
                    for bid in present_ids:
                        project.delete_bubble(bid)
                    if entry.get("before_order"):
                        project.restore_reading_positions(page_id, entry["before_order"], version_id=version)
                    selected = None
                else:
                    snap = entry.get("redo_snapshot")
                    if snap and snap["rows"]["bubbles"]:
                        project.restore_regions(page_id, snap)
                        if entry.get("after_order"):
                            project.restore_reading_positions(page_id, entry["after_order"], version_id=version)
                        selected = snap["rows"]["bubbles"][-1]["id"]
            elif kind == "delete":
                if reverse:
                    project.restore_regions(page_id, entry["snapshot"])
                    if entry.get("before_order"):
                        project.restore_reading_positions(page_id, entry["before_order"], version_id=version)
                    selected = entry["snapshot"]["rows"]["bubbles"][-1]["id"]
                else:
                    ids = [row["id"] for row in entry["snapshot"]["rows"]["bubbles"] if row["id"] in current]
                    if ids:
                        entry["snapshot"] = project.delete_regions(page_id, ids)
                        self._save_step_payload(step_id, entry)
                    selected = None
            elif kind == "group_edit":
                if reverse:
                    after_ids = entry["after_ids"]
                    if any(bid not in current for bid in after_ids):
                        raise StaleUndoError("拆分或合并后的对白已变动，无法安全撤销这一步。")
                    entry["after_snapshot"] = project.snapshot_regions(page_id, after_ids, version_id=version)
                    entry["after_order"] = [b.id for b in project.bubbles(page_id)]
                    self._save_step_payload(step_id, entry)
                    for bid in after_ids:
                        project.delete_bubble(bid)
                    project.restore_regions(page_id, entry["before_snapshot"])
                    project.restore_reading_positions(page_id, entry["before_order"], version_id=version)
                    selected = entry.get("before_selected")
                else:
                    before_ids = [row["id"] for row in entry["before_snapshot"]["rows"]["bubbles"]]
                    if any(bid not in current for bid in before_ids):
                        raise StaleUndoError("对白已变动，无法安全重做这一步。")
                    entry["before_snapshot"] = project.snapshot_regions(page_id, before_ids, version_id=version)
                    entry["before_order"] = [b.id for b in project.bubbles(page_id)]
                    self._save_step_payload(step_id, entry)
                    for bid in before_ids:
                        project.delete_bubble(bid)
                    project.restore_regions(page_id, entry["after_snapshot"])
                    project.restore_reading_positions(page_id, entry["after_order"], version_id=version)
                    selected = entry.get("after_selected")
            elif kind == "reading_order":
                order = entry["before_order"] if reverse else entry["after_order"]
                project.restore_reading_positions(page_id, order, version_id=version)
                selected = entry.get("selected")
            else:
                raise ValueError(f"未知的撤销类型：{kind}")
        return UndoOutcome(kind, label, page_id, selected, switched_version=switched, affected_pages=(page_id,))

    def _apply_batch_step(self, project, step_id: int, label: str, *, reverse: bool) -> UndoOutcome:
        order_sql = "DESC" if reverse else "ASC"
        seqs = [r[0] for r in self._db.execute(
            f"SELECT seq FROM batch_items WHERE step_id=? ORDER BY seq {order_sql}", (step_id,))]
        if not seqs:
            raise ValueError("批量撤销记录为空。")
        affected, skipped, skipped_seqs = [], [], []
        switched_any = False
        with project.transaction():
            existing_pages = {p.id for p in project.pages()}
            for seq in seqs:
                blob = self._db.execute(
                    "SELECT payload FROM batch_items WHERE step_id=? AND seq=?", (step_id, seq)).fetchone()[0]
                item = _unpack(blob)
                page_id, version = item["page"], item["version"]
                if page_id not in existing_pages or version not in project.versions(page_id):
                    skipped.append(page_id)
                    skipped_seqs.append((step_id, seq))
                    continue

                previous = project.active_version(page_id)
                if version != previous:
                    project.use_version(page_id, version)
                current = project.bubbles(page_id)
                expected_order = item["after_order" if reverse else "before_order"]
                remove = item["added_snapshot" if reverse else "removed_snapshot"]
                restore = item["removed_snapshot" if reverse else "added_snapshot"]
                ids = [r["id"] for r in remove["rows"]["bubbles"]] if remove else []
                # Text, advice, shape and role changes do not necessarily create
                # history steps. Incoming links can also live on another page.
                if ([b.id for b in current] != expected_order
                        or (ids and project.snapshot_regions(page_id, ids) != remove)
                        or any(not project.is_bubble_replaceable(b) for b in current if b.id in ids)):
                    if version != previous:
                        project.use_version(page_id, previous)
                    skipped.append(page_id)
                    skipped_seqs.append((step_id, seq))
                    continue

                for bid in ids:
                    project.delete_bubble(bid)
                if restore:
                    # OCR never renumbers untouched rows. Restoring the original
                    # reading_position values preserves gaps across undo/redo.
                    project.restore_regions(page_id, restore)
                scan = item.get("before_scan" if reverse else "after_scan")
                if scan is not None:
                    st, err = scan
                    project.set_scan_state(page_id, st, version_id=version, error=err)
                affected.append(page_id)
                switched_any |= version != previous

        # Only invert pages which actually changed. A deleted page or a later
        # manual edit must not invalidate the rest of a chapter's history.
        if skipped_seqs:
            self._db.executemany("DELETE FROM batch_items WHERE step_id=? AND seq=?", skipped_seqs)
        return UndoOutcome("batch_regions", label, affected[-1] if affected else None,
                           switched_version=switched_any, reload_pages=bool(skipped),
                           affected_pages=tuple(dict.fromkeys(affected)), skipped_pages=tuple(skipped))
