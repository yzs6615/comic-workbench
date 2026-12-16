"""Portable comic projects. One SQLite file contains each page's original bytes and edits."""

import json
import math
import re
import tempfile
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
from itertools import count
from pathlib import Path

from emphasis import validate_ranges

APPLICATION_ID = int.from_bytes(b"CMWB", "big")
SCHEMA_VERSION = 15
WRITINGS = ("horizontal", "vertical")
SCAN_STATUSES = ("unscanned", "scanning", "done", "no_dialogue", "failed", "cancelled", "needs_rescan")

_METADATA_ROWS = {
    "characters": ("name", "voice"),
    "relationships": ("speaker", "listener", "relationship", "address"),
    "glossary": ("source", "target"),
}

_RUN_FIELDS = {
    "created_at", "tier", "model", "target_language", "status", "scope", "target_count",
    "skipped_count", "completed_count", "elapsed_ms", "input_tokens", "output_tokens",
    "requests", "error", "lettered_count", "manual_font_count", "uncovered_font_count",
    "source_check_count",
}


@dataclass(frozen=True)
class Page:
    id: int
    name: str


@dataclass(frozen=True)
class VariantPair:
    full: str
    short: str = ""
    active: str = "full"
    short_manual: bool = False
    full_emphasis: tuple = ()
    short_emphasis: tuple = ()
    short_stale: bool = False
    short_emphasis_manual: bool = False


def variant_short_emphasis(pair, text, *, manual):
    if pair.short and (manual or pair.short_emphasis_manual):
        return _retain_emphasis(pair.short, text, pair.short_emphasis)
    return _retain_emphasis(pair.full, text, pair.full_emphasis)


def _text_snapshot(bubble):
    return dict(text=bubble.translation, state=bubble.translation_state, language=bubble.translation_language,
                marks=bubble.emphasis, mark_source=bubble.emphasis_source)


def _short_basis(bubble, full):
    return [bubble.source, bubble.speaker, bubble.listener, full["text"], full["language"]]


@dataclass(frozen=True)
class SoundEffect:
    id: int
    page_id: int
    version_id: int
    x: float
    y: float
    width: float
    height: float
    text: str = ""
    font_family: str = "Noto Sans CJK SC"
    font_size: int = 50
    color: str = "#151515"
    visible: bool = True

    def __post_init__(self):
        geometry = (self.x, self.y, self.width, self.height)
        if (not all(type(n) in (int, float) and math.isfinite(n) for n in geometry)
                or self.width <= 0 or self.height <= 0):
            raise ValueError("拟声词文字框需要有效坐标和正宽高。")
        if not isinstance(self.text, str) or not isinstance(self.font_family, str) or not self.font_family.strip():
            raise ValueError("请检查拟声词文字和字体名称。")
        if type(self.font_size) is not int or not 1 <= self.font_size <= 1000:
            raise ValueError("拟声词字号须为 1 至 1000 像素。")
        if not isinstance(self.color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", self.color):
            raise ValueError("拟声词颜色应为六位十六进制 RGB 色值。")
        if type(self.visible) is not bool:
            raise ValueError("拟声词显示状态无效。")


def _sound_effect_from_row(row):
    values = dict(row)
    values["visible"] = bool(values["visible"])
    return SoundEffect(**values)


@dataclass
class Bubble:
    id: int
    page_id: int
    points: list[tuple[float, float]]
    source: str = ""
    translation: str = ""
    speaker: str = ""
    listener: str = ""
    font_family: str = "Noto Sans CJK SC"
    font_size: int = 24
    source_origin: str = "manual"
    erase_points: list[tuple[float, float]] | None = None
    layout_points: list[tuple[float, float]] | None = None
    version_id: int = 0
    translation_state: str = "empty"
    translation_language: str = ""
    font_bold: bool = False
    font_source: str = "default"
    font_base_size: int | None = None
    emphasis: tuple[tuple[int, int], ...] = ()
    emphasis_source: str = "default"
    generated_ink: bytes | None = field(default=None, repr=False)
    gen_mode: str = ""
    gen_model: str = ""
    gen_note: str = ""
    # A review edit belongs to the snapshot the caller opened. Ordinary canvas
    # comparisons intentionally ignore independent changes to review metadata.
    review_revision: int = field(default=0, repr=False, compare=False)
    writing: str = "horizontal"     # horizontal lines, or vertical columns read right to left
    writing_manual: bool = False    # chosen by hand, so following the original's direction leaves it alone


def _validate_ink_png(ink: bytes):
    from PySide6.QtGui import QImage

    if (not isinstance(ink, bytes) or not 33 <= len(ink) <= 16 * 1024 * 1024
            or not ink.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")):
        raise ValueError("生成字层须为不超过 16 MiB 的透明 PNG。")
    width = int.from_bytes(ink[16:20])
    height = int.from_bytes(ink[20:24])
    if not (0 < width <= 8192 and 0 < height <= 8192 and width * height <= 16 * 1024 * 1024):
        raise ValueError("生成字层尺寸过大或无效。")
    image = QImage.fromData(ink, "PNG")
    if image.isNull() or not image.hasAlphaChannel():
        raise ValueError("生成字层无法解码或缺少透明通道。")


def _metadata(values):
    if not isinstance(values, dict):
        raise ValueError("章节资料应为一组字段。")
    def string(value):
        if not isinstance(value, str):
            raise ValueError("章节资料必须使用文字。")
        return value.strip()
    data = {key: string(values.get(key, "")) for key in ("synopsis", "chapter_summary", "reference_language")}
    for key, fields in _METADATA_ROWS.items():
        rows = values.get(key, [])
        if not isinstance(rows, list):
            raise ValueError("角色、关系和术语须按行填写。")
        data[key] = []
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("角色、关系和术语行格式错误。")
            entry = {field: string(row.get(field, "")) for field in fields}
            if not any(entry.values()):
                continue
            identity = tuple(entry[f] for f in (fields[:2] if key == "relationships" else fields[:1]))
            if not all(identity) or identity in seen:
                raise ValueError("角色名、关系双方和术语原文须填全，同一项只填写一次。")
            seen.add(identity)
            data[key].append(entry)
    return data


_GENERATED_INPUTS = ("points", "erase_points", "layout_points", "source", "translation", "translation_language",
                     "speaker", "listener", "font_family", "font_size", "font_bold", "emphasis")


def _generated_trigger(columns) -> str:
    """Generated lettering falls back to local lettering once anything it was drawn from changes."""
    changed = " OR ".join(f"NEW.{c} IS NOT OLD.{c}" for c in columns)
    return f"""CREATE TRIGGER invalidate_generated_lettering
            AFTER UPDATE OF {",".join(columns)} ON bubbles
            WHEN OLD.gen_mode='generated' AND ({changed})
            BEGIN
                UPDATE bubbles SET gen_mode='local', generated_ink=NULL,
                    gen_note='对白或排版已修改，当前使用本地嵌字。' WHERE id=NEW.id;
            END"""


def _bubble_from_row(row):
    values = dict(row)
    del values["reading_position"]
    values["font_bold"] = bool(values["font_bold"])
    values["writing_manual"] = bool(values["writing_manual"])
    values["emphasis"] = validate_ranges(values["translation"], json.loads(values["emphasis"]))
    for key in ("points", "erase_points", "layout_points"):
        if values[key] is not None:
            values[key] = _polygon(json.loads(values[key]))
    return Bubble(**values)


def _retain_emphasis(old_text, text, ranges):
    """Only carry words wholly in an unchanged prefix or suffix through a text edit."""
    if not ranges or text == old_text:
        return ranges
    prefix = 0
    limit = min(len(old_text), len(text))
    while prefix < limit and old_text[prefix] == text[prefix]:
        prefix += 1
    suffix = 0
    while suffix < limit and old_text[-1 - suffix] == text[-1 - suffix]:
        suffix += 1
    # When a repeated word is inserted or removed, prefix and suffix matches
    # may identify different occurrences. Keep only the unambiguous portions.
    prefix, suffix = min(prefix, limit - suffix), min(suffix, limit - prefix)
    delta = len(text) - len(old_text)
    retained = []
    for start, end in ranges:
        if end <= prefix:
            candidate = (start, end)
        elif start >= len(old_text) - suffix:
            candidate = (start + delta, end + delta)
        else:
            continue
        # Appending a combining mark to the selected word can change its last
        # grapheme even when all of the original code points are still present.
        try:
            validate_ranges(text, (candidate,))
        except ValueError:
            continue
        retained.append(candidate)
    return tuple(retained)


def _polygon(points):
    """Validate coordinates on both input and load; Qt works in image pixels."""
    try:
        result = [(float(x), float(y)) for x, y in points]
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("气泡轮廓需要有效的坐标点。") from exc
    if len(set(result)) < 3 or not all(
        math.isfinite(x) and math.isfinite(y) for x, y in result
    ):
        raise ValueError("气泡轮廓至少需要三个不同的有效点。")
    return result


class Project:
    def __init__(self, path: Path, connection: sqlite3.Connection):
        self.path = path
        self._connection = connection
        self._savepoints = count()
        self._tx_depth = 0
        self.scanning_page = None  # transient: no stranded scanning state after a crash

    @staticmethod
    def _connect(path: Path, *, readonly=False) -> sqlite3.Connection:
        mode = "ro" if readonly else "rw"
        db = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, isolation_level=None, timeout=10.0)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout = 10000")
        db.execute("PRAGMA foreign_keys = ON")
        return db

    @classmethod
    def create(cls, path: str | Path) -> "Project":
        path = Path(path).expanduser().absolute()
        # Reserve atomically. An existing project or unrelated file must survive.
        with path.open("xb"):
            pass
        path = path.resolve(strict=True)
        db = None
        try:
            db = cls._connect(path)
            project = cls(path, db)
            with project.transaction():
                db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                db.execute("""
                    CREATE TABLE pages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        image BLOB NOT NULL CHECK(length(image) > 0)
                    )
                """)
                db.execute("""
                    CREATE TABLE bubbles (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
                        points TEXT NOT NULL,
                        source TEXT NOT NULL,
                        translation TEXT NOT NULL,
                        speaker TEXT NOT NULL,
                        listener TEXT NOT NULL,
                        font_family TEXT NOT NULL,
                        font_size INTEGER NOT NULL CHECK(font_size > 0)
                    )
                """)
                db.execute("CREATE INDEX bubbles_by_page ON bubbles(page_id)")
                project._add_versions_and_regions()
                project._add_translation_tables()
                project._add_advice_table()
                project._add_model_lettering()
                project._add_emphasis()
                project._add_sound_effects()
                project._add_sound_effect_visibility()
                project._add_generated_lettering()
                project._add_translation_variants()
                project._add_role_queue()
                project._add_source_checks()
                project._add_page_positions()
                project._add_v14_tables()
                project._add_writing()
            return project
        except BaseException:
            if db is not None:
                db.close()
            path.unlink(missing_ok=True)
            raise

    @classmethod
    def open(cls, path: str | Path, *, readonly=False) -> "Project":
        path = Path(path).expanduser().resolve(strict=True)
        db = cls._connect(path, readonly=readonly)
        try:
            if db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
                raise ValueError("这个文件不是漫画工作台工程。")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if not 1 <= version <= SCHEMA_VERSION:
                raise ValueError("当前工作台不支持这个工程版本。")
            # Resolve all required columns without reading any image blobs.
            db.execute("SELECT id, name, image FROM pages LIMIT 0")
            db.execute("""
                SELECT id, page_id, points, source, translation, speaker, listener,
                       font_family, font_size FROM bubbles LIMIT 0
            """)
            if version < SCHEMA_VERSION:
                if readonly:
                    # An unnamed temporary SQLite database can spill large chapters to disk
                    # and is removed automatically when the reader closes its connection.
                    source = db
                    db = sqlite3.connect("", isolation_level=None)
                    try:
                        source.backup(db)
                    finally:
                        source.close()
                    db.row_factory = sqlite3.Row
                    db.execute("PRAGMA foreign_keys = ON")
                # Recheck under a write lock in case a second window has already migrated.
                db.execute("BEGIN IMMEDIATE")
                current_version = db.execute("PRAGMA user_version").fetchone()[0]
                if current_version < SCHEMA_VERSION and not readonly:
                    # BEGIN IMMEDIATE excludes concurrent writers. A second connection
                    # reads the pre-upgrade snapshot, including committed WAL pages.
                    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.v{current_version}.",
                                                     suffix=".bak", delete=False) as handle:
                        backup = Path(handle.name)
                    try:
                        with closing(cls._connect(path, readonly=True)) as source, closing(sqlite3.connect(backup)) as dest:
                            source.backup(dest)
                            if dest.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                                raise ValueError("旧版工程备份未通过完整性检查，已取消升级。")
                    except BaseException:
                        backup.unlink(missing_ok=True)
                        raise
                project = cls(path, db)
                if current_version == 1:
                    project._add_versions_and_regions()
                if current_version in (1, 2):
                    project._add_translation_tables()
                if current_version in (1, 2, 3):
                    project._add_advice_table()
                if current_version in (1, 2, 3, 4):
                    project._add_model_lettering()
                if current_version in (1, 2, 3, 4, 5):
                    project._add_emphasis()
                if 1 <= current_version <= 6:
                    project._add_sound_effects()
                if 1 <= current_version <= 7:
                    project._add_sound_effect_visibility()
                if 1 <= current_version <= 8:
                    project._add_generated_lettering()
                if 1 <= current_version <= 9:
                    project._add_translation_variants()
                if 1 <= current_version <= 10:
                    project._add_role_queue()
                if 1 <= current_version <= 11:
                    project._add_source_checks()
                if 1 <= current_version <= 12:
                    project._add_page_positions()
                if 1 <= current_version <= 13:
                    project._add_v14_tables()
                    # Pre-v14 files did not record hand-drawn outlines or manual order.
                    # Never treat ambiguous old OCR geometry as replaceable.
                    db.execute("""INSERT OR IGNORE INTO bubble_lineage(bubble_id,logical_id,shape_manual)
                                  SELECT id,id,1 FROM bubbles WHERE source_origin='ocr'""")
                if 1 <= current_version <= 14:
                    project._add_writing()
                if current_version < SCHEMA_VERSION:
                    db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                db.commit()
            if readonly:
                db.execute("PRAGMA query_only = ON")
        except sqlite3.DatabaseError as exc:
            if db.in_transaction:
                db.rollback()
            db.close()
            raise ValueError("无法读取工程：文件格式错误或数据库已损坏。") from exc
        except BaseException:
            if db.in_transaction:
                db.rollback()
            db.close()
            raise
        return cls(path, db)

    def close(self):
        self._connection.close()

    def _add_role_queue(self):
        self._connection.execute("""CREATE TABLE IF NOT EXISTS role_retranslation_queue (
            bubble_id INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE)""")
        self._connection.execute("""CREATE TRIGGER IF NOT EXISTS clear_human_role_retranslation
            AFTER UPDATE OF translation,translation_state,source ON bubbles
            WHEN NEW.translation_state IN ('manual','confirmed') OR
                 (NEW.translation_state='empty' AND (NEW.translation<>OLD.translation OR trim(NEW.source)=''))
            BEGIN
                DELETE FROM role_retranslation_queue WHERE bubble_id=NEW.id;
            END""")

    def pending_role_bubbles(self, page_id=None):
        rows = self._connection.execute("""SELECT b.* FROM role_retranslation_queue q
            JOIN bubbles b ON b.id=q.bubble_id
            JOIN pages p ON p.id=b.page_id AND p.active_version=b.version_id
            WHERE (? IS NULL OR p.id=?) ORDER BY p.position,p.id,b.reading_position,b.id""", (page_id, page_id))
        return [_bubble_from_row(row) for row in rows]

    def roles_still_pending(self, ids):
        placeholders = ",".join("?" for _ in ids)
        row = self._connection.execute(
            f"SELECT count(*) FROM role_retranslation_queue WHERE bubble_id IN ({placeholders})", ids).fetchone()
        return row[0] == len(ids)

    def copy_pending_role(self, source_id, target_id):
        self._connection.execute("""INSERT OR IGNORE INTO role_retranslation_queue
            SELECT ? FROM role_retranslation_queue WHERE bubble_id=?""", (target_id, source_id))

    def _queue_reviewed_role(self, bubble):
        if bubble.translation_state not in ("machine", "empty") or not bubble.source.strip():
            return False
        self._connection.execute("INSERT OR IGNORE INTO role_retranslation_queue VALUES (?)", (bubble.id,))
        return True

    def change_reviewed_roles(self, original, speaker, listener):
        """Update attribution only. The existing short draft remains available for review."""
        with self.transaction():
            self._check_active_bubble(original)
            if (speaker, listener) == (original.speaker, original.listener):
                return original
            self._connection.execute("UPDATE bubbles SET speaker=?, listener=? WHERE id=?",
                                     (speaker, listener, original.id))
            row = self._connection.execute("SELECT * FROM bubbles WHERE id=?", (original.id,)).fetchone()
            updated = _bubble_from_row(row)
            self._queue_reviewed_role(updated)
            return updated

    def _add_translation_variants(self):
        self._connection.execute("""CREATE TABLE translation_variants (
            bubble_id INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE,
            active TEXT NOT NULL CHECK(active IN ('full','short')),
            full_data TEXT NOT NULL, short_data TEXT NOT NULL, short_basis TEXT NOT NULL,
            short_manual INTEGER NOT NULL CHECK(short_manual IN (0,1)))""")

    def _variant_data(self, bubble):
        row = self._connection.execute("SELECT * FROM translation_variants WHERE bubble_id=?", (bubble.id,)).fetchone()
        current = _text_snapshot(bubble)
        if row is None:
            short = dict(text="", state="empty", language=bubble.translation_language, marks=(), mark_source="default")
            return VariantPair(bubble.translation, full_emphasis=bubble.emphasis), current, short, []
        full = current if row["active"] == "full" else json.loads(row["full_data"])
        short = json.loads(row["short_data"])
        if row["active"] == "short" and bubble.translation == short["text"]:
            short = current
        basis = json.loads(row["short_basis"])
        pair = VariantPair(full["text"], short["text"], row["active"], bool(row["short_manual"]),
                           validate_ranges(full["text"], full["marks"]), validate_ranges(short["text"], short["marks"]),
                           basis != _short_basis(bubble, full), short["mark_source"] == "manual")
        return pair, full, short, basis

    def translation_variants(self, bubble: Bubble) -> VariantPair:
        return self._variant_data(bubble)[0]

    def _write_variants(self, ident, active, full, short, basis, manual):
        self._connection.execute("""INSERT INTO translation_variants
            (bubble_id,active,full_data,short_data,short_basis,short_manual) VALUES (?,?,?,?,?,?)
            ON CONFLICT(bubble_id) DO UPDATE SET active=excluded.active,full_data=excluded.full_data,
              short_data=excluded.short_data,short_basis=excluded.short_basis,short_manual=excluded.short_manual""",
            (ident, active, json.dumps(full, ensure_ascii=False), json.dumps(short, ensure_ascii=False),
             json.dumps(basis, ensure_ascii=False), manual))

    def _checked_variants(self, original, expected):
        self._check_active_bubble(original)
        data = self._variant_data(original)
        if data[0] != expected:
            raise ValueError("长短译稿已发生变化，请重新打开试排。")
        return data

    def save_short_variant(self, original: Bubble, short: str, *, manual: bool, expected: VariantPair) -> VariantPair:
        if not isinstance(short, str) or not short.strip():
            raise ValueError("请填写精简译文。")
        with self.transaction():
            pair, full, previous, _ = self._checked_variants(original, expected)
            if not full["text"].strip():
                raise ValueError("请先填写完整译文。")
            if not manual and pair.short_manual:
                raise ValueError("精简稿已由人工修改，保留现有内容。")
            marks = variant_short_emphasis(pair, short, manual=manual)
            mark_source = previous["mark_source"] if pair.short and (manual or pair.short_emphasis_manual) else full["mark_source"]
            candidate = dict(text=short, state="manual", language=full["language"], marks=marks, mark_source=mark_source)
            self._write_variants(original.id, pair.active, full, candidate, _short_basis(original, full), manual)
            return self.translation_variants(original)

    def adopt_variant(self, original: Bubble, which: str, *, expected: VariantPair) -> Bubble:
        if which not in ("full", "short"):
            raise ValueError("未知译文版本。")
        with self.transaction():
            pair, full, short, basis = self._checked_variants(original, expected)
            target = full if which == "full" else short
            if not target["text"].strip():
                raise ValueError("所选版本尚无译文。")
            if pair.active == which and original.translation == target["text"]:
                return original
            if pair.active == "full":
                advice = self.get_translation_advice(original)
                if advice is not None:
                    full["advice"] = advice
                    full["context"] = [original.source, original.speaker, original.listener]
            # Store the exact current text state before swapping. Generated ink is
            # versioned with its geometry by the existing invalidation trigger.
            self._write_variants(original.id, which, full, short, basis, pair.short_manual)
            row = self._connection.execute("""UPDATE bubbles SET translation=?,translation_state=?,
                translation_language=?,emphasis=?,emphasis_source=? WHERE id=? RETURNING *""",
                (target["text"], target["state"], target["language"], json.dumps(target["marks"]),
                 target["mark_source"], original.id)).fetchone()
            updated = self._bubble_after_edit(row)
            if which == "full" and full.get("context") == [updated.source, updated.speaker, updated.listener]:
                self.set_translation_advice(updated, full["advice"],
                                            base_font_size=updated.font_base_size or updated.font_size)
            return updated

    def _sync_variants_on_edit(self, bubble, previous_text, *, protect=False, keep_candidate=False):
        pair, full, short, basis = self._variant_data(bubble)
        if not bubble.translation.strip():
            # Clearing translation to retranslate resets active short-variant coupling cleanly.
            if pair.active == "short" or (not pair.short_manual and not keep_candidate):
                self._connection.execute("DELETE FROM translation_variants WHERE bubble_id=?", (bubble.id,))
            return
        if pair.active == "full" and pair.short_stale and not pair.short_manual and not keep_candidate:
            self._connection.execute("DELETE FROM translation_variants WHERE bubble_id=?", (bubble.id,))
        elif pair.active == "short" and bubble.translation != previous_text:
            if pair.short_manual and short["text"] not in (previous_text, bubble.translation):
                raise ValueError("这句另有已保存的人工精简稿。请在长短译文预览中核对后再修改正式短稿。")
            self._write_variants(bubble.id, "short", full, _text_snapshot(bubble), _short_basis(bubble, full), True)
        elif pair.active == "short" and protect and short["text"] == bubble.translation:
            self._write_variants(bubble.id, "short", full, _text_snapshot(bubble), basis, True)

    def copy_translation_variants(self, source: Bubble, target: Bubble):
        """Copy sibling wording when a page version transforms a retained bubble."""
        self._connection.execute("""INSERT INTO translation_variants
            SELECT ?,active,full_data,short_data,short_basis,short_manual FROM translation_variants
            WHERE bubble_id=?""", (target.id, source.id))

    def merge_variant_texts(self, first, second, merged, combine):
        """Join each wording in the same reading order as the adopted dialogue."""
        with self.transaction():
            entries = [self._variant_data(b) for b in (first, second)]
            if not any(pair.short or pair.active == "short" for pair, *_ in entries):
                self.update_bubble(merged, preserve_translation_state=True)
                return
            def snapshot_for(index):
                parts = []
                for bubble, (pair, full, short, _) in zip((first, second), entries):
                    data = short if index == "short" and pair.short.strip() else full
                    parts.append(replace(bubble, translation=data["text"], translation_state=data["state"],
                                         translation_language=data["language"], emphasis=data["marks"],
                                         emphasis_source=data["mark_source"]))
                return _text_snapshot(combine(*parts))
            full, short = snapshot_for("full"), snapshot_for("short")
            active = "short" if any(data[0].active == "short" for data in entries) else "full"
            manual = any(data[0].short_manual for data in entries)
            self._connection.execute("DELETE FROM translation_variants WHERE bubble_id=?", (first.id,))
            self.update_bubble(merged, preserve_translation_state=True)
            self._write_variants(merged.id, active, full, short, _short_basis(merged, full), manual)

    def _add_advice_table(self):
        db = self._connection
        db.execute("ALTER TABLE bubbles ADD COLUMN font_bold INTEGER NOT NULL DEFAULT 0 CHECK(font_bold IN (0,1))")
        db.execute("""CREATE TABLE translation_advice (
            bubble_id INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE,
            speaker TEXT NOT NULL, listener TEXT NOT NULL, tone TEXT NOT NULL,
            style TEXT NOT NULL CHECK(style IN ('dialogue','handwritten','serif','display')),
            weight TEXT NOT NULL CHECK(weight IN ('normal','bold')),
            size_percent INTEGER NOT NULL CHECK(size_percent BETWEEN 80 AND 125),
            base_font_size INTEGER NOT NULL CHECK(base_font_size>0))""")
        # Accepting a previously unknown role suggested by the model keeps the rest
        # of the advice available. Any conflicting correction invalidates it.
        db.execute("""CREATE TRIGGER invalidate_translation_advice
            AFTER UPDATE OF source, translation, translation_language, speaker, listener ON bubbles
            BEGIN
                DELETE FROM translation_advice WHERE bubble_id=NEW.id AND
                    (NEW.source<>OLD.source OR NEW.translation<>OLD.translation
                     OR NEW.translation_language<>OLD.translation_language
                     OR (NEW.speaker<>OLD.speaker AND (trim(OLD.speaker)<>'' OR NEW.speaker<>speaker))
                     OR (NEW.listener<>OLD.listener AND (trim(OLD.listener)<>'' OR NEW.listener<>listener)));
            END""")

    def set_translation_advice(self, bubble: Bubble, details: dict, *, base_font_size: int | None = None):
        """Attach advice to the exact saved translation, leaving editor choices intact."""
        lettering = details["lettering"]
        emphasis = (json.dumps(validate_ranges(bubble.translation, lettering["emphasis"]))
                    if "emphasis" in lettering else None)
        row = self._connection.execute("""
            INSERT INTO translation_advice(bubble_id,speaker,listener,tone,style,weight,size_percent,
                                           family,font_reason,emphasis,base_font_size)
            SELECT id,?,?,?,?,?,?,?,?,?,COALESCE(?,font_base_size,font_size) FROM bubbles
            WHERE id=? AND page_id=? AND version_id=? AND source=? AND translation=? AND translation<>''
              AND translation_language=? AND speaker=? AND listener=?
              AND version_id=(SELECT active_version FROM pages WHERE id=?)
            ON CONFLICT(bubble_id) DO UPDATE SET speaker=excluded.speaker, listener=excluded.listener,
              tone=excluded.tone, style=excluded.style, weight=excluded.weight,
              family=excluded.family, font_reason=excluded.font_reason, emphasis=excluded.emphasis,
              size_percent=excluded.size_percent, base_font_size=excluded.base_font_size
            RETURNING bubble_id""",
            (details["speaker"], details["listener"], lettering["tone"], lettering["style"], lettering["weight"],
             lettering["size_percent"], lettering.get("family"), lettering.get("font_reason"),
             emphasis, base_font_size, bubble.id, bubble.page_id, bubble.version_id, bubble.source,
             bubble.translation, bubble.translation_language, bubble.speaker, bubble.listener, bubble.page_id)).fetchone()
        if row is None:
            raise ValueError("对白或页面版本已经变化，请刷新后查看。")

    def _add_source_checks(self):
        db = self._connection
        # A translation model's doubt about machine-read source text: the stretch it suspects,
        # what it reads there instead, and why. It holds only for the exact text it was about.
        db.execute("""CREATE TABLE IF NOT EXISTS source_checks (
            bubble_id INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE,
            source TEXT NOT NULL, quote TEXT NOT NULL CHECK(quote<>''),
            fix TEXT NOT NULL, reason TEXT NOT NULL)""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS drop_source_check AFTER UPDATE OF source ON bubbles
            WHEN NEW.source<>OLD.source
            BEGIN DELETE FROM source_checks WHERE bubble_id=NEW.id; END""")

    def set_source_check(self, bubble: Bubble, check: dict | None) -> bool:
        """Record the doubt about this bubble's saved source text; None clears it.

        A doubt about source text the person already looked at and kept (dismiss_source_check) is
        not recorded again. check may carry quote_meaning and fix_meaning: what the stretch means as
        read and as corrected. Returns whether a doubt was recorded.
        """
        db = self._connection
        db.execute("DELETE FROM source_checks WHERE bubble_id=?", (bubble.id,))
        if not check:
            return False
        quote, fix, reason = check["quote"], check["fix"], check["reason"]
        if not all(isinstance(v, str) for v in (quote, fix, reason)) or not quote or quote == fix:
            raise ValueError("原文疑点需要可疑片段和不同的建议写法。")
        if self._source_kept(bubble):
            return False
        meanings = tuple(check.get(key) or "" for key in ("quote_meaning", "fix_meaning"))
        columns, values = "", ""
        if any(meanings):
            self._add_check_meanings()
            columns, values = ",quote_meaning,fix_meaning", ",?,?"
        row = db.execute(f"""
            INSERT INTO source_checks(bubble_id,source,quote,fix,reason{columns})
            SELECT id,source,?,?,?{values} FROM bubbles WHERE id=? AND page_id=? AND version_id=? AND source=?
              AND instr(source,?)>0
            RETURNING bubble_id""",
            (quote, fix, reason, *(meanings if columns else ()), bubble.id, bubble.page_id, bubble.version_id,
             bubble.source, quote)).fetchone()
        if row is None:
            raise ValueError("原文已经变化，或可疑片段不在原文里。")
        return True

    def dismiss_source_check(self, bubble: Bubble):
        """忽略: the person read the doubt and keeps the source text as it is. The doubt goes, and no
        new one is recorded for this exact text (retranslating would raise it again) until it changes."""
        db = self._connection
        db.execute("DELETE FROM source_checks WHERE bubble_id=?", (bubble.id,))
        db.execute("""CREATE TABLE IF NOT EXISTS source_checks_kept (
            bubble_id INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE, source TEXT NOT NULL)""")
        db.execute("""INSERT INTO source_checks_kept(bubble_id,source) SELECT id,source FROM bubbles WHERE id=?
            ON CONFLICT(bubble_id) DO UPDATE SET source=excluded.source""", (bubble.id,))

    def _source_kept(self, bubble: Bubble) -> bool:
        db = self._connection
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_checks_kept'").fetchone() is None:
            return False
        return db.execute("""SELECT 1 FROM source_checks_kept k JOIN bubbles b ON b.id=k.bubble_id
            WHERE k.bubble_id=? AND k.source=b.source""", (bubble.id,)).fetchone() is not None

    def _has_check_meanings(self) -> bool:
        return any(row[1] == "quote_meaning" for row in self._connection.execute("PRAGMA table_info(source_checks)"))

    def _add_check_meanings(self):
        """Columns for what each reading means; added on first use, so older files need no new version."""
        if not self._has_check_meanings():
            self._connection.execute("ALTER TABLE source_checks ADD COLUMN quote_meaning TEXT NOT NULL DEFAULT ''")
            self._connection.execute("ALTER TABLE source_checks ADD COLUMN fix_meaning TEXT NOT NULL DEFAULT ''")

    def source_check(self, bubble: Bubble) -> dict | None:
        extra = ",c.quote_meaning,c.fix_meaning" if self._has_check_meanings() else ""
        row = self._connection.execute(f"""
            SELECT c.quote,c.fix,c.reason{extra} FROM source_checks c JOIN bubbles b ON b.id=c.bubble_id
            WHERE b.id=? AND b.version_id=? AND c.source=b.source AND b.source=?""",
            (bubble.id, bubble.version_id, bubble.source)).fetchone()
        if row is None:
            return None
        check = {key: row[key] for key in ("quote", "fix", "reason")}
        if extra:
            check.update({key: row[key] for key in ("quote_meaning", "fix_meaning") if row[key]})
        return check

    def source_check_places(self) -> list[tuple[int, int]]:
        """(page id, bubble id) of every open doubt on the active versions, in reading order."""
        return [(row[0], row[1]) for row in self._connection.execute("""
            SELECT b.page_id,b.id FROM source_checks c
            JOIN bubbles b ON b.id=c.bubble_id AND c.source=b.source
            JOIN pages p ON p.id=b.page_id AND b.version_id=p.active_version
            ORDER BY p.position,p.id,b.reading_position,b.id""")]

    def set_translation_note(self, bubble: Bubble, note: str | None, reader: str | None = None):
        """The model's note on a pun in this bubble's saved translation (what the original says and
        how the joke was carried over); None clears it. reader is the short note for readers, to be
        printed outside the frames when the translation could not carry the whole joke.

        It holds only for the exact translation it was about. The table is made on first use, so
        files written before it need no schema change.
        """
        db = self._connection
        note = note or reader
        if not note:
            if self._has_notes():
                db.execute("DELETE FROM translation_notes WHERE bubble_id=?", (bubble.id,))
            return
        db.execute("""CREATE TABLE IF NOT EXISTS translation_notes (
            bubble_id INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE,
            translation TEXT NOT NULL, note TEXT NOT NULL CHECK(note<>''), reader TEXT NOT NULL DEFAULT '')""")
        if not any(row[1] == "reader" for row in db.execute("PRAGMA table_info(translation_notes)")):
            db.execute("ALTER TABLE translation_notes ADD COLUMN reader TEXT NOT NULL DEFAULT ''")
        row = db.execute("""
            INSERT INTO translation_notes(bubble_id,translation,note,reader)
            SELECT id,translation,?,? FROM bubbles WHERE id=? AND version_id=? AND translation=? AND translation<>''
            ON CONFLICT(bubble_id) DO UPDATE SET translation=excluded.translation, note=excluded.note,
                reader=excluded.reader
            RETURNING bubble_id""", (note, reader or "", bubble.id, bubble.version_id, bubble.translation)).fetchone()
        if row is None:
            raise ValueError("译文已经变化，请刷新后查看。")

    def translation_note(self, bubble: Bubble) -> str | None:
        notes = self.translation_notes(bubble)
        return notes["note"] if notes else None

    def translation_notes(self, bubble: Bubble) -> dict | None:
        """{"note": the model's note, "reader": the note for readers or ""} for this exact translation."""
        if not self._has_notes():
            return None
        db = self._connection
        reader = ",n.reader" if any(row[1] == "reader" for row in db.execute("PRAGMA table_info(translation_notes)")) else ""
        row = db.execute(f"""
            SELECT n.note{reader} FROM translation_notes n JOIN bubbles b ON b.id=n.bubble_id
            WHERE b.id=? AND b.version_id=? AND n.translation=b.translation AND b.translation=?""",
            (bubble.id, bubble.version_id, bubble.translation)).fetchone()
        if row is None:
            return None
        return {"note": row[0], "reader": row[1] if reader else ""}

    def _has_notes(self) -> bool:
        return self._connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='translation_notes'").fetchone() is not None

    def get_translation_advice(self, bubble: Bubble) -> dict | None:
        row = self._connection.execute("""
            SELECT a.speaker,a.listener,a.tone,a.style,a.weight,a.size_percent,a.family,a.font_reason,a.base_font_size,a.emphasis
            FROM translation_advice a JOIN bubbles b ON a.bubble_id=b.id
            WHERE b.id=? AND b.page_id=? AND b.version_id=? AND b.source=? AND b.translation=?
              AND b.translation_language=? AND b.speaker=? AND b.listener=?""",
            (bubble.id, bubble.page_id, bubble.version_id, bubble.source, bubble.translation,
             bubble.translation_language, bubble.speaker, bubble.listener)).fetchone()
        if row is None:
            return None
        lettering = {key: row[key] for key in ("tone", "style", "weight", "size_percent", "family", "font_reason")
                     if row[key] is not None}
        if row["emphasis"] is not None:
            lettering["emphasis"] = validate_ranges(bubble.translation, json.loads(row["emphasis"]))
        return {"speaker": row["speaker"], "listener": row["listener"], "base_font_size": row["base_font_size"],
                "lettering": lettering}

    def _add_model_lettering(self):
        db = self._connection
        db.execute("""ALTER TABLE bubbles ADD COLUMN font_source TEXT NOT NULL DEFAULT 'default'
                      CHECK(font_source IN ('default','model','manual'))""")
        db.execute("ALTER TABLE bubbles ADD COLUMN font_base_size INTEGER CHECK(font_base_size>0)")
        db.execute("ALTER TABLE translation_advice ADD COLUMN family TEXT")
        db.execute("ALTER TABLE translation_advice ADD COLUMN font_reason TEXT")
        # Older files recorded appearances but did not record who selected them.
        db.execute("""UPDATE bubbles SET font_source='manual'
                      WHERE translation_state<>'empty' OR font_family NOT IN ('Microsoft YaHei','Noto Sans CJK SC')
                         OR font_size<>24 OR font_bold<>0""")

    def _add_emphasis(self):
        db = self._connection
        db.execute("ALTER TABLE bubbles ADD COLUMN emphasis TEXT NOT NULL DEFAULT '[]'")
        db.execute("""ALTER TABLE bubbles ADD COLUMN emphasis_source TEXT NOT NULL DEFAULT 'default'
                      CHECK(emphasis_source IN ('default','model','manual'))""")
        db.execute("ALTER TABLE translation_advice ADD COLUMN emphasis TEXT")

    def _add_generated_lettering(self):
        db = self._connection
        db.execute("ALTER TABLE bubbles ADD COLUMN generated_ink BLOB")
        db.execute("""ALTER TABLE bubbles ADD COLUMN gen_mode TEXT NOT NULL DEFAULT ''
                      CHECK(gen_mode IN ('','generated','local'))""")
        db.execute("ALTER TABLE bubbles ADD COLUMN gen_model TEXT NOT NULL DEFAULT ''")
        db.execute("ALTER TABLE bubbles ADD COLUMN gen_note TEXT NOT NULL DEFAULT ''")
        db.execute(_generated_trigger(_GENERATED_INPUTS))

    def set_writing(self, bubble_ids, writing: str) -> list[int]:
        """Set these regions to horizontal lines or vertical columns, as not chosen by hand; the ids that changed."""
        if writing not in WRITINGS:
            raise ValueError("排版方向只能是横排或竖排。")
        changed = []
        with self.transaction():
            for bubble_id in dict.fromkeys(bubble_ids):
                row = self._connection.execute(
                    "UPDATE bubbles SET writing=? WHERE id=? AND writing<>? RETURNING id",
                    (writing, bubble_id, writing)).fetchone()
                if row is not None:
                    changed.append(row[0])
        return changed

    def _add_writing(self):
        db = self._connection
        columns = {row["name"] for row in db.execute("PRAGMA table_info(bubbles)")}
        if "writing" not in columns:
            db.execute("""ALTER TABLE bubbles ADD COLUMN writing TEXT NOT NULL DEFAULT 'horizontal'
                          CHECK(writing IN ('horizontal','vertical'))""")
        if "writing_manual" not in columns:
            db.execute("""ALTER TABLE bubbles ADD COLUMN writing_manual INTEGER NOT NULL DEFAULT 0
                          CHECK(writing_manual IN (0,1))""")
        # Turning generated lettering to columns needs fresh lettering, like any other change of layout.
        db.execute("DROP TRIGGER IF EXISTS invalidate_generated_lettering")
        db.execute(_generated_trigger(_GENERATED_INPUTS + ("writing",)))

    def set_generated_lettering(self, original: Bubble, ink: bytes | None, *, model: str, note: str = "") -> Bubble:
        if not isinstance(model, str) or not isinstance(note, str):
            raise ValueError("生成模型和处理说明须为文字。")
        if ink is not None:
            if not original.translation.strip():
                raise ValueError("请先填写或翻译气泡文字。")
            _validate_ink_png(ink)
        return self._write_generated_lettering(original, ink, "generated" if ink is not None else "local", model, note)

    def clear_generated_lettering(self, original: Bubble) -> Bubble:
        return self._write_generated_lettering(original, None, "", "", "")

    def _write_generated_lettering(self, original, ink, mode, model, note):
        with self.transaction():
            self._check_active_bubble(original)
            row = self._connection.execute("""
                UPDATE bubbles SET generated_ink=?,gen_mode=?,gen_model=?,gen_note=? WHERE id=? RETURNING *
            """, (ink, mode, model, note, original.id)).fetchone()
            return _bubble_from_row(row)

    def _bubble_after_edit(self, row):
        # SQLite RETURNING captures the row before its AFTER UPDATE triggers run.
        if row["gen_mode"] == "generated":
            row = self._connection.execute("SELECT * FROM bubbles WHERE id=?", (row["id"],)).fetchone()
        return _bubble_from_row(row)

    def set_manual_emphasis(self, bubble, spans):
        return self._set_emphasis(bubble, spans, "manual")

    def allow_model_emphasis(self, bubble):
        """Keep the current marks and let the next translation choose new ones."""
        return self._set_emphasis(bubble, bubble.emphasis, "default")

    def apply_model_emphasis(self, bubble, spans):
        return self._set_emphasis(bubble, spans, "model")

    def _set_emphasis(self, bubble, spans, source):
        with self.transaction():
            self._check_active_bubble(bubble)
            if source == "model" and (bubble.emphasis_source == "manual" or bubble.translation_state != "machine"):
                return bubble
            if source == "default" and bubble.emphasis_source != "manual":
                return bubble
            ranges = validate_ranges(bubble.translation, spans)
            row = self._connection.execute(
                "UPDATE bubbles SET emphasis=?,emphasis_source=? WHERE id=? RETURNING *",
                (json.dumps(ranges), source, bubble.id)).fetchone()
            updated = self._bubble_after_edit(row)
            if source == "manual":
                self._sync_variants_on_edit(updated, bubble.translation, protect=True)
            return updated

    def _check_active_bubble(self, original: Bubble):
        row = self._connection.execute("""
            SELECT b.* FROM bubbles b JOIN pages p ON p.id=b.page_id AND p.active_version=b.version_id
            WHERE b.id=?""", (original.id,)).fetchone()
        if row is None or _bubble_from_row(row) != original:
            raise ValueError("对白或排字已经变化，请刷新后重试。")

    def allow_model_lettering(self, original: Bubble) -> Bubble:
        """Release a manual choice for the next translation, leaving this page as drawn."""
        with self.transaction():
            self._check_active_bubble(original)
            if original.font_source != "manual":
                return original
            row = self._connection.execute("""
                UPDATE bubbles SET font_source='default',font_base_size=NULL
                WHERE id=? RETURNING *""", (original.id,)).fetchone()
            return _bubble_from_row(row)

    def apply_model_lettering(self, bubble: Bubble, family: str, bold: bool, size: int) -> Bubble:
        if not isinstance(family, str) or not family.strip() or type(bold) is not bool:
            raise ValueError("模型字体或字重无效。")
        if type(size) is not int or not 1 <= size <= 1000:
            raise ValueError("模型字号须为 1 至 1000 像素。")
        with self.transaction():
            self._check_active_bubble(bubble)
            if bubble.font_source == "manual" or bubble.translation_state != "machine":
                return bubble
            row = self._connection.execute("""
                UPDATE bubbles SET font_family=?,font_bold=?,font_size=?,
                    font_base_size=COALESCE(font_base_size,font_size),font_source='model'
                WHERE id=? RETURNING *""", (family, bold, size, bubble.id)).fetchone()
            return self._bubble_after_edit(row)

    def set_lettering_base(self, bubble: Bubble, base: int) -> dict | None:
        """Base this region's size on the original lettering, keeping the model's relative size.

        A size chosen by hand, and generated lettering, are left alone (None). Otherwise the region's
        size before and after is returned, so restore_lettering_size can put it back.
        """
        if type(base) is not int or not 1 <= base <= 1000:
            raise ValueError("字号须为 1 至 1000 像素。")
        with self.transaction():
            self._check_active_bubble(bubble)
            row = self._connection.execute("""
                SELECT b.font_size,b.font_base_size,b.font_source,b.gen_mode,a.size_percent,a.base_font_size
                FROM bubbles b LEFT JOIN translation_advice a ON a.bubble_id=b.id WHERE b.id=?""",
                (bubble.id,)).fetchone()
            if row["font_source"] == "manual" or row["gen_mode"] == "generated":
                return None
            percent = row["size_percent"] if row["font_source"] == "model" and row["size_percent"] else 100
            size = max(1, min(1000, (base * percent + 50) // 100))
            if size == row["font_size"] and row["font_base_size"] in (None, base):
                return {"size": size, "changed": False}
            self._connection.execute("""
                UPDATE bubbles SET font_size=?,
                    font_base_size=CASE WHEN font_source='model' THEN ? ELSE font_base_size END WHERE id=?""",
                (size, base, bubble.id))
            if row["base_font_size"] is not None:
                self._connection.execute("UPDATE translation_advice SET base_font_size=? WHERE bubble_id=?",
                                         (base, bubble.id))
            return {"size": size, "changed": True, "before": {
                "size": row["font_size"], "base": row["font_base_size"], "adviceBase": row["base_font_size"]}}

    def restore_lettering_size(self, bubble: Bubble, set_size: int, before: dict) -> bool:
        """Undo set_lettering_base, unless the region's size has been changed again since."""
        with self.transaction():
            self._check_active_bubble(bubble)
            row = self._connection.execute("SELECT font_size,font_source FROM bubbles WHERE id=?",
                                           (bubble.id,)).fetchone()
            if row["font_size"] != set_size or row["font_source"] == "manual":
                return False
            self._connection.execute("UPDATE bubbles SET font_size=?,font_base_size=? WHERE id=?",
                                     (before["size"], before["base"], bubble.id))
            if before.get("adviceBase") is not None:
                self._connection.execute("UPDATE translation_advice SET base_font_size=? WHERE bubble_id=?",
                                         (before["adviceBase"], bubble.id))
            return True

    def apply_translation_advice(self, original: Bubble, edited: Bubble, advice: dict):
        """Save a reviewed edit only while both the dialogue and suggestion are current."""
        with self.transaction():
            self._check_active_bubble(original)
            if edited.id != original.id or self.get_translation_advice(original) != advice or advice is None:
                raise ValueError("对白或建议已发生变化，请刷新后重新核对。")
            self.update_bubble(edited)

    def _add_translation_tables(self):
        db = self._connection
        db.execute("""ALTER TABLE bubbles ADD COLUMN translation_state TEXT NOT NULL DEFAULT 'empty'
                      CHECK(translation_state IN ('empty','machine','manual','confirmed'))""")
        db.execute("ALTER TABLE bubbles ADD COLUMN translation_language TEXT NOT NULL DEFAULT ''")
        # Match the editor's Unicode whitespace rules for old multiline text.
        db.create_function("has_translation", 1, lambda value: bool(value and value.strip()))
        try:
            db.execute("UPDATE bubbles SET translation_state='manual' WHERE has_translation(translation)")
        finally:
            db.create_function("has_translation", 1, None)
        db.execute("""CREATE TABLE translation_metadata (
            id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)""")
        db.execute("CREATE TABLE translation_runs (id INTEGER PRIMARY KEY, data TEXT NOT NULL)")

    def translation_metadata(self) -> dict:
        row = self._connection.execute("SELECT data FROM translation_metadata WHERE id=1").fetchone()
        return _metadata(json.loads(row[0]) if row else {})

    def save_translation_metadata(self, values: dict):
        self._connection.execute("""INSERT INTO translation_metadata(id,data) VALUES(1,?)
            ON CONFLICT(id) DO UPDATE SET data=excluded.data""",
            (json.dumps(_metadata(values), ensure_ascii=False),))

    def record_translation_run(self, record: dict):
        # Only scalar statistics and the caller's sanitized error message belong in history.
        values = {key: value for key, value in record.items() if key in _RUN_FIELDS}
        if any(not isinstance(value, (str, int, float, type(None))) for value in values.values()):
            raise ValueError("运行记录只接受任务统计字段。")
        self._connection.execute("INSERT INTO translation_runs(data) VALUES(?)",
                                 (json.dumps(values, ensure_ascii=False, allow_nan=False),))

    def translation_runs(self) -> list[dict]:
        return [json.loads(row[0]) for row in self._connection.execute(
            "SELECT data FROM translation_runs ORDER BY id DESC")]

    def _add_versions_and_regions(self):
        db = self._connection
        db.execute("ALTER TABLE pages ADD COLUMN active_version INTEGER NOT NULL DEFAULT 0")
        db.execute("""CREATE TABLE page_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
            image BLOB NOT NULL CHECK(length(image)>0))""")
        db.execute("ALTER TABLE bubbles ADD COLUMN version_id INTEGER NOT NULL DEFAULT 0")
        db.execute("ALTER TABLE bubbles ADD COLUMN source_origin TEXT NOT NULL DEFAULT 'manual'")
        db.execute("ALTER TABLE bubbles ADD COLUMN erase_points TEXT")
        db.execute("ALTER TABLE bubbles ADD COLUMN layout_points TEXT")
        db.execute("ALTER TABLE bubbles ADD COLUMN reading_position INTEGER NOT NULL DEFAULT 0")
        db.execute("UPDATE bubbles SET reading_position=id")

    def active_version(self, page_id: int) -> int:
        row = self._connection.execute("SELECT active_version FROM pages WHERE id=?", (page_id,)).fetchone()
        if row is None:
            raise KeyError(f"找不到页面 {page_id}。")
        return row[0]

    def _add_sound_effects(self):
        self._connection.execute("""CREATE TABLE sound_effects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
            version_id INTEGER NOT NULL,
            x REAL NOT NULL, y REAL NOT NULL,
            width REAL NOT NULL CHECK(width > 0), height REAL NOT NULL CHECK(height > 0),
            text TEXT NOT NULL, font_family TEXT NOT NULL,
            font_size INTEGER NOT NULL CHECK(font_size BETWEEN 1 AND 1000),
            color TEXT NOT NULL, visible INTEGER NOT NULL CHECK(visible IN (0,1))
        )""")
        self._connection.execute("CREATE INDEX sound_effects_by_page ON sound_effects(page_id,version_id,id)")

    def sound_effects(self, page_id: int) -> list[SoundEffect]:
        return [_sound_effect_from_row(row) for row in self._connection.execute("""
            SELECT s.* FROM sound_effects s JOIN pages p ON p.id=s.page_id AND p.active_version=s.version_id
            WHERE p.id=? ORDER BY s.id""", (page_id,))]

    def _add_sound_effect_visibility(self):
        # Versions without an explicit override show their sound-effect layer.
        self._connection.execute("""CREATE TABLE hidden_sound_effect_layers (
            page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
            version_id INTEGER NOT NULL,
            PRIMARY KEY(page_id,version_id)
        ) WITHOUT ROWID""")

    def sound_effect_layer_visible(self, page_id: int) -> bool:
        row = self._connection.execute("""
            SELECT NOT EXISTS (SELECT 1 FROM hidden_sound_effect_layers h
                WHERE h.page_id=p.id AND h.version_id=p.active_version) FROM pages p WHERE p.id=?
            """, (page_id,)).fetchone()
        if row is None:
            raise KeyError(f"找不到页面 {page_id}。")
        return bool(row[0])

    def set_sound_effect_layer_visible(self, page_id: int, visible: bool, *, expected_version=None):
        if type(visible) is not bool:
            raise ValueError("拟声词图层显示状态无效。")
        with self.transaction():
            version = self.active_version(page_id)
            if expected_version is not None and version != expected_version:
                raise ValueError("页面版本已经变化，请刷新后重试。")
            if visible:
                self._connection.execute("DELETE FROM hidden_sound_effect_layers WHERE page_id=? AND version_id=?",
                                         (page_id, version))
            else:
                self._connection.execute("INSERT OR IGNORE INTO hidden_sound_effect_layers VALUES(?,?)",
                                         (page_id, version))

    def add_sound_effect(self, page_id, x, y, width, height, *, text="", font_family="Noto Sans CJK SC",
                         font_size=50, color="#151515", visible=True, expected_version=None) -> SoundEffect:
        with self.transaction():
            version = self.active_version(page_id)
            if expected_version is not None and expected_version != version:
                raise ValueError("页面版本已经变化，请重新打开拟声词图层。")
            effect = SoundEffect(0, page_id, version, x, y, width, height, text, font_family, font_size, color, visible)
            row = self._connection.execute("""
                INSERT INTO sound_effects(page_id,version_id,x,y,width,height,text,font_family,font_size,color,visible)
                VALUES(:page_id,:version_id,:x,:y,:width,:height,:text,:font_family,:font_size,:color,:visible)
                RETURNING *""", vars(effect)).fetchone()
            return _sound_effect_from_row(row)

    def _check_active_effect(self, original):
        row = self._connection.execute("""
            SELECT s.* FROM sound_effects s JOIN pages p ON p.id=s.page_id AND p.active_version=s.version_id
            WHERE s.id=?""", (original.id,)).fetchone()
        if row is None or _sound_effect_from_row(row) != original:
            raise ValueError("拟声词或页面版本已经变化，请刷新后重试。")

    def update_sound_effect(self, original: SoundEffect, replacement: SoundEffect) -> SoundEffect:
        if (original.id, original.page_id, original.version_id) != (
                replacement.id, replacement.page_id, replacement.version_id):
            raise ValueError("修改拟声词时不能更换所属页面或版本。")
        with self.transaction():
            self._check_active_effect(original)
            row = self._connection.execute("""
                UPDATE sound_effects SET x=:x,y=:y,width=:width,height=:height,text=:text,
                    font_family=:font_family,font_size=:font_size,color=:color,visible=:visible
                WHERE id=:id RETURNING *""", vars(replacement)).fetchone()
            return _sound_effect_from_row(row)

    def delete_sound_effect(self, original: SoundEffect):
        with self.transaction():
            self._check_active_effect(original)
            self._connection.execute("DELETE FROM sound_effects WHERE id=?", (original.id,))

    def versions(self, page_id: int) -> list[int]:
        return [0] + [r[0] for r in self._connection.execute(
            "SELECT id FROM page_versions WHERE page_id=? ORDER BY id", (page_id,))]

    def use_version(self, page_id: int, version_id: int):
        if version_id not in self.versions(page_id):
            raise ValueError("所选处理版本不属于这页。")
        with self.transaction():
            if not self._connection.execute("UPDATE pages SET active_version=? WHERE id=?", (version_id, page_id)).rowcount:
                raise KeyError(f"找不到页面 {page_id}。")
            status, _ = self.scan_state(page_id, version_id)
            self._connection.execute("UPDATE pages SET scanned=? WHERE id=?",
                                     (1 if status in ("done", "no_dialogue") else 0, page_id))

    def add_version(self, page_id: int, data: bytes) -> int:
        with self.transaction():
            version = self._connection.execute(
                "INSERT INTO page_versions(page_id,image) VALUES (?,?)", (page_id, data)).lastrowid
            self.use_version(page_id, version)
        return version

    @contextmanager
    def transaction(self):
        """Commit all enclosed writes together; nested scopes roll back independently."""
        name = f"edit_{next(self._savepoints)}"
        db = self._connection
        outer = self._tx_depth == 0
        db.execute(f"SAVEPOINT {name}")
        self._tx_depth += 1
        try:
            yield
            db.execute(f"RELEASE SAVEPOINT {name}")
        except BaseException:
            if db.in_transaction:
                if outer:
                    # Outermost ROLLBACK always releases locks even if RELEASE SAVEPOINT hit SQLITE_BUSY.
                    db.execute("ROLLBACK")
                else:
                    db.execute(f"ROLLBACK TO SAVEPOINT {name}")
                    db.execute(f"RELEASE SAVEPOINT {name}")
            raise
        finally:
            self._tx_depth -= 1

    def pages(self) -> list[Page]:
        return [
            Page(row["id"], row["name"])
            for row in self._connection.execute("SELECT id, name FROM pages ORDER BY position, id")
        ]

    def add_page(self, name: str, data: bytes) -> Page:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("页面名称不能为空。")
        if not isinstance(data, bytes) or not data:
            raise ValueError("页面图像为空或格式错误。")
        cursor = self._connection.execute(
            "INSERT INTO pages(name, image, position) SELECT ?, ?, COALESCE(MAX(position), 0) + 1 FROM pages",
            (name, data)
        )
        return Page(cursor.lastrowid, name)

    def _add_page_positions(self):
        columns = {row["name"] for row in self._connection.execute("PRAGMA table_info(pages)")}
        if "position" not in columns:
            self._connection.execute("ALTER TABLE pages ADD COLUMN position INTEGER")
        if "scanned" not in columns:
            self._connection.execute("ALTER TABLE pages ADD COLUMN scanned INTEGER NOT NULL DEFAULT 0")
        self._connection.execute("UPDATE pages SET position=id WHERE position IS NULL")

    def _add_v14_tables(self):
        db = self._connection
        db.execute("""CREATE TABLE IF NOT EXISTS bubble_lineage (
            bubble_id INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE,
            logical_id INTEGER NOT NULL,
            parent_bubble_id INTEGER,
            shape_manual INTEGER NOT NULL DEFAULT 0 CHECK(shape_manual IN (0,1)))""")
        db.execute("CREATE INDEX IF NOT EXISTS bubble_lineage_logical ON bubble_lineage(logical_id)")
        db.execute("""CREATE TABLE IF NOT EXISTS page_scan_states (
            page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
            version_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'unscanned'
                CHECK(status IN ('unscanned','scanning','done','no_dialogue','failed','cancelled','needs_rescan')),
            error TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(page_id, version_id)
        ) WITHOUT ROWID""")
        db.execute("""CREATE TABLE IF NOT EXISTS review_rules (
            line INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE,
            phrase TEXT NOT NULL, wording TEXT NOT NULL, by_role INTEGER NOT NULL,
            speaker TEXT NOT NULL, listener TEXT NOT NULL, language TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS review_pairs (
            anchor INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE,
            reveal INTEGER NOT NULL, secret TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS review_revisions (
            bubble_id INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE,
            revision INTEGER NOT NULL DEFAULT 0)""")
        db.execute("""INSERT OR IGNORE INTO page_scan_states(page_id, version_id, status, error)
            SELECT p.id, p.active_version,
                   CASE WHEN EXISTS (SELECT 1 FROM bubbles b WHERE b.page_id=p.id AND b.version_id=p.active_version)
                        THEN 'done' ELSE 'no_dialogue' END,
                   ''
            FROM pages p WHERE p.scanned <> 0""")

    def logical_bubble_id(self, bubble_id: int) -> int:
        row = self._connection.execute(
            "SELECT logical_id FROM bubble_lineage WHERE bubble_id=?", (bubble_id,)).fetchone()
        return row[0] if row is not None else bubble_id

    def link_bubble_lineage(self, source_bubble_id: int, target_bubble_id: int):
        logical_id = self.logical_bubble_id(source_bubble_id)
        manual = 1 if self.is_shape_manual(source_bubble_id) else 0
        self._connection.execute("""INSERT INTO bubble_lineage(bubble_id, logical_id, parent_bubble_id, shape_manual)
            VALUES (?,?,?,?) ON CONFLICT(bubble_id) DO UPDATE SET
              logical_id=excluded.logical_id, parent_bubble_id=excluded.parent_bubble_id,
              shape_manual=excluded.shape_manual""", (target_bubble_id, logical_id, source_bubble_id, manual))

    def resolve_active_bubble_id(self, bubble_id: int) -> int | None:
        """Resolve a bubble ID to its active-version counterpart via logical identity, if present."""
        row = self._connection.execute("""
            SELECT b.id, b.page_id, b.version_id, p.active_version, COALESCE(l.logical_id, b.id) AS logical_id
            FROM bubbles b JOIN pages p ON p.id=b.page_id
            LEFT JOIN bubble_lineage l ON l.bubble_id=b.id
            WHERE b.id=?""", (bubble_id,)).fetchone()
        if row is None:
            return None
        if row["version_id"] == row["active_version"]:
            return row["id"]
        mapped = self._connection.execute("""
            SELECT b.id FROM bubbles b LEFT JOIN bubble_lineage l ON l.bubble_id=b.id
            WHERE b.page_id=? AND b.version_id=? AND COALESCE(l.logical_id, b.id)=?
            ORDER BY b.id DESC LIMIT 1""", (row["page_id"], row["active_version"], row["logical_id"])).fetchone()
        return mapped[0] if mapped is not None else None

    def is_shape_manual(self, bubble_id: int) -> bool:
        row = self._connection.execute(
            "SELECT shape_manual FROM bubble_lineage WHERE bubble_id=?", (bubble_id,)).fetchone()
        return bool(row and row[0])

    def set_shape_manual(self, bubble_id: int, manual: bool = True):
        logical_id = self.logical_bubble_id(bubble_id)
        self._connection.execute("""INSERT INTO bubble_lineage(bubble_id, logical_id, shape_manual)
            VALUES (?,?,?) ON CONFLICT(bubble_id) DO UPDATE SET shape_manual=excluded.shape_manual""",
            (bubble_id, logical_id, 1 if manual else 0))

    def copy_source_check(self, source: Bubble, target: Bubble):
        check = self.source_check(source)
        if check is not None and check["quote"] in target.source:
            self.set_source_check(target, check)

    def copy_review_metadata(self, bubble_map: dict[int, int]):
        """Copy per-version review rules and cross-page links for retained bubbles only."""
        if not bubble_map:
            return
        db = self._connection
        for old_id, new_id in bubble_map.items():
            rule = db.execute("SELECT * FROM review_rules WHERE line=?", (old_id,)).fetchone()
            if rule is not None:
                db.execute("""INSERT OR REPLACE INTO review_rules
                    (line, phrase, wording, by_role, speaker, listener, language)
                    VALUES (?,?,?,?,?,?,?)""",
                    (new_id, rule["phrase"], rule["wording"], rule["by_role"],
                     rule["speaker"], rule["listener"], rule["language"]))
            pair = db.execute("SELECT reveal, secret FROM review_pairs WHERE anchor=?", (old_id,)).fetchone()
            if pair is not None:
                mapped_reveal = bubble_map.get(pair["reveal"], pair["reveal"])
                db.execute("INSERT OR REPLACE INTO review_pairs(anchor, reveal, secret) VALUES (?,?,?)",
                           (new_id, mapped_reveal, pair["secret"]))

    def mark_found(self, bubble_id: int):
        """The dialogue scan made this region: remember how it left it — the starting size it gave (the
        original lettering's), the writing direction, and the box beside lettering drawn on the artwork —
        so re-find and undo can still tell the region is untouched. A table of its own without a foreign
        key, so undo snapshots of regions keep their shape; region ids are never reused."""
        with self.transaction():
            db = self._connection
            db.execute("""CREATE TABLE IF NOT EXISTS found_regions (
                bubble_id INTEGER PRIMARY KEY, font_size INTEGER NOT NULL,
                writing TEXT NOT NULL, layout_points TEXT)""")
            db.execute("""INSERT OR REPLACE INTO found_regions(bubble_id, font_size, writing, layout_points)
                SELECT id, font_size, writing, layout_points FROM bubbles WHERE id=?""", (bubble_id,))

    def _as_found(self, bubble_id: int) -> bool | None:
        """Whether the region's size, direction and beside-box are still what the scan gave it; None
        for a region the scan did not record (made before mark_found, or by hand)."""
        db = self._connection
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='found_regions'").fetchone() is None:
            return None
        row = db.execute("""SELECT f.font_size=b.font_size AND f.writing=b.writing
                AND f.layout_points IS b.layout_points
            FROM found_regions f JOIN bubbles b ON b.id=f.bubble_id WHERE f.bubble_id=?""", (bubble_id,)).fetchone()
        return None if row is None else bool(row[0])

    def is_bubble_replaceable(self, bubble: Bubble) -> bool:
        """True only for untouched machine OCR regions with zero human edits or attached review data."""
        if (bubble.source_origin != "ocr" or bubble.translation.strip()
                or bubble.translation_state != "empty" or bubble.translation_language
                or bubble.speaker.strip() or bubble.listener.strip()
                or bubble.erase_points is not None or bubble.writing_manual
                or bubble.font_source != "default" or bubble.font_family != "Noto Sans CJK SC"
                or bubble.font_bold or bubble.font_base_size is not None
                or bubble.emphasis or bubble.emphasis_source != "default"
                or bubble.gen_mode or bubble.generated_ink is not None):
            return False
        # Size, direction and the box beside drawn lettering: as the scan left them; a region it did not
        # record must still have the plain defaults.
        found = self._as_found(bubble.id)
        if found is False or (found is None and (bubble.font_size != 24 or bubble.layout_points is not None)):
            return False
        if self.is_shape_manual(bubble.id):
            return False
        db = self._connection
        checks = (
            ("translation_variants", "bubble_id"),
            ("translation_advice", "bubble_id"),
            ("source_checks", "bubble_id"),
            ("role_retranslation_queue", "bubble_id"),
            ("review_rules", "line"),
            ("review_pairs", "anchor"),
            ("review_pairs", "reveal"),
        )
        for table, column in checks:
            if db.execute(f"SELECT 1 FROM {table} WHERE {column}=? LIMIT 1", (bubble.id,)).fetchone():
                return False
        return True

    def review_revision(self, bubble_id: int) -> int:
        row = self._connection.execute(
            "SELECT revision FROM review_revisions WHERE bubble_id=?", (bubble_id,)).fetchone()
        return row[0] if row is not None else 0

    def check_review_revision(self, bubble: Bubble):
        if self.review_revision(bubble.id) != bubble.review_revision:
            raise ValueError("该对白的校对设置已在其他窗口变更，请重新载入后再保存。")

    def bump_review_revision(self, bubble_id: int) -> int:
        row = self._connection.execute("""INSERT INTO review_revisions(bubble_id, revision) VALUES (?, 1)
            ON CONFLICT(bubble_id) DO UPDATE SET revision=revision+1 RETURNING revision""", (bubble_id,)).fetchone()
        return row[0]

    def scan_state(self, page_id: int, version_id: int | None = None) -> tuple[str, str]:
        """Effective (status, error) for a specific page version."""
        ver = self.active_version(page_id) if version_id is None else version_id
        row = self._connection.execute(
            "SELECT status, error FROM page_scan_states WHERE page_id=? AND version_id=?",
            (page_id, ver)).fetchone()
        has_bubbles = self._connection.execute(
            "SELECT 1 FROM bubbles WHERE page_id=? AND version_id=? LIMIT 1", (page_id, ver)).fetchone() is not None
        if row is not None:
            status, error = row["status"], row["error"]
            if status == "unscanned" and has_bubbles:
                return "done", ""
            return status, error
        return ("done" if has_bubbles else "unscanned"), ""

    def set_scan_state(self, page_id: int, status: str, *, version_id: int | None = None, error: str = ""):
        if status not in SCAN_STATUSES:
            raise ValueError(f"未知识别状态：{status}")
        ver = self.active_version(page_id) if version_id is None else version_id
        with self.transaction():
            self._connection.execute("""INSERT INTO page_scan_states(page_id, version_id, status, error)
                VALUES (?,?,?,?) ON CONFLICT(page_id, version_id) DO UPDATE SET
                  status=excluded.status, error=excluded.error""", (page_id, ver, status, error or ""))
            if ver == self.active_version(page_id):
                self._connection.execute("UPDATE pages SET scanned=? WHERE id=?",
                                         (1 if status in ("done", "no_dialogue") else 0, page_id))

    def mark_scanned(self, page_id: int, *, version_id: int | None = None):
        """Dialogue has been looked for on this page version, found or not."""
        ver = self.active_version(page_id) if version_id is None else version_id
        has_bubbles = self._connection.execute(
            "SELECT 1 FROM bubbles WHERE page_id=? AND version_id=? LIMIT 1", (page_id, ver)).fetchone() is not None
        self.set_scan_state(page_id, "done" if has_bubbles else "no_dialogue", version_id=ver, error="")

    def _effective_page_scan_rows(self):
        return self._connection.execute("""
            SELECT p.id, p.active_version,
                   COALESCE(
                       CASE WHEN s.status = 'unscanned' AND EXISTS (
                                SELECT 1 FROM bubbles b WHERE b.page_id=p.id AND b.version_id=p.active_version)
                            THEN 'done' ELSE s.status END,
                       CASE WHEN EXISTS (
                                SELECT 1 FROM bubbles b WHERE b.page_id=p.id AND b.version_id=p.active_version)
                            THEN 'done' ELSE 'unscanned' END
                   ) AS status,
                   COALESCE(s.error, '') AS error
            FROM pages p
            LEFT JOIN page_scan_states s ON s.page_id=p.id AND s.version_id=p.active_version
            ORDER BY p.position, p.id""").fetchall()

    def unscanned_pages(self) -> list[int]:
        """Pages whose active version still needs dialogue scanning, in reading order."""
        return [row["id"] for row in self._effective_page_scan_rows()
                if row["status"] not in ("done", "no_dialogue")]

    def scan_summary(self) -> dict:
        counts = {key: 0 for key in SCAN_STATUSES}
        failed_pages = []
        for row in self._effective_page_scan_rows():
            if self.scanning_page == (row["id"], row["active_version"]):
                counts["scanning"] += 1
                continue
            counts[row["status"]] += 1
            if row["status"] == "failed":
                failed_pages.append((row["id"], row["error"]))
        counts["failed_pages"] = failed_pages
        return counts

    def review_places(self) -> list[tuple[int, int]]:
        """(page id, bubble id) of every machine draft not yet confirmed, in reading order."""
        return [(row[0], row[1]) for row in self._connection.execute("""
            SELECT b.page_id, b.id FROM bubbles b
            JOIN pages p ON p.id=b.page_id AND b.version_id=p.active_version
            WHERE trim(b.translation)<>'' AND b.translation_state NOT IN ('manual','confirmed')
            ORDER BY p.position, p.id, b.reading_position, b.id""")]

    def find_lines(self, text: str, limit: int = 30) -> list[tuple[int, int, str, str]]:
        """(page id, bubble id, source, translation) of dialogue holding text, in reading order."""
        pattern = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        return [(r[0], r[1], r[2], r[3]) for r in self._connection.execute("""
            SELECT b.page_id, b.id, b.source, b.translation FROM bubbles b
            JOIN pages p ON p.id=b.page_id AND b.version_id=p.active_version
            WHERE b.source LIKE ? ESCAPE '\\' OR b.translation LIKE ? ESCAPE '\\'
            ORDER BY p.position, p.id, b.reading_position, b.id LIMIT ?""", (pattern, pattern, limit))]

    def edit_revision(self):
        """Local writes plus commits from other connections, valid for this session only."""
        return self._connection.total_changes, self._connection.execute("PRAGMA data_version").fetchone()[0]

    def empty_sources(self):
        """Untranslated regions that cannot yet be sent for translation."""
        return [(row[0], row[1]) for row in self._connection.execute("""
            SELECT b.page_id, b.id FROM bubbles b
            JOIN pages p ON p.id=b.page_id AND b.version_id=p.active_version
            WHERE trim(b.translation)='' AND trim(b.source)=''
            ORDER BY p.position, p.id, b.reading_position, b.id""")]

    def progress(self) -> dict:
        """How far the chapter has come, for the steps in the window's header."""
        db = self._connection
        pages = db.execute("SELECT count(*) FROM pages").fetchone()[0]
        row = db.execute("""
            SELECT count(b.id),
                   COALESCE(SUM(trim(b.translation)<>''), 0),
                   COALESCE(SUM(trim(b.translation)<>'' AND b.translation_state IN ('manual','confirmed')), 0)
            FROM bubbles b JOIN pages p ON p.id=b.page_id AND b.version_id=p.active_version""").fetchone()
        scanned = sum(1 for r in self._effective_page_scan_rows() if r["status"] in ("done", "no_dialogue"))
        return {"pages": pages, "scanned": scanned, "regions": row[0], "translated": row[1], "final": row[2],
                "doubts": len(self.source_check_places())}

    def page_overview(self, *, include_scan_status: bool = False) -> dict[int, dict]:
        """Per page: the image version shown and how far its dialogue has come, for the page list."""
        doubts = {}
        for page_id, _ in self.source_check_places():
            doubts[page_id] = doubts.get(page_id, 0) + 1
        explicit_scan = {
            row["id"]: (row["status"], row["error"])
            for row in self._connection.execute("""
                SELECT p.id, s.status, s.error FROM pages p
                JOIN page_scan_states s ON s.page_id=p.id AND s.version_id=p.active_version""")
        }
        result = {}
        for row in self._connection.execute("""
            SELECT p.id, p.active_version, count(b.id),
                   COALESCE(SUM(trim(b.translation)<>''), 0),
                   COALESCE(SUM(trim(b.translation)<>'' AND b.translation_state IN ('manual','confirmed')), 0)
            FROM pages p LEFT JOIN bubbles b ON b.page_id=p.id AND b.version_id=p.active_version
            GROUP BY p.id"""):
            raw = explicit_scan.get(row[0])
            explicit_scanned = bool(raw is not None and raw[0] in ("done", "no_dialogue"))
            entry = {
                "version": row[1],
                "scanned": explicit_scanned,
                "regions": row[2],
                "translated": row[3],
                "final": row[4],
                "doubts": doubts.get(row[0], 0),
            }
            if include_scan_status:
                eff_status = raw[0] if raw is not None else ("done" if row[2] else "unscanned")
                if eff_status == "unscanned" and row[2]:
                    eff_status = "done"
                entry["scan_status"] = "scanning" if self.scanning_page == (row[0], row[1]) else eff_status
                entry["scan_error"] = raw[1] if raw is not None else ""
            result[row[0]] = entry
        return result

    def line_order(self) -> list[tuple[int, int, bool]]:
        """(page id, bubble id, final) of every dialogue on the active versions, in reading order."""
        return [(row[0], row[1], bool(row[2])) for row in self._connection.execute("""
            SELECT b.page_id, b.id, trim(b.translation)<>'' AND b.translation_state IN ('manual','confirmed')
            FROM bubbles b JOIN pages p ON p.id=b.page_id AND b.version_id=p.active_version
            ORDER BY p.position, p.id, b.reading_position, b.id""")]

    def restore_translation_states(self, states) -> int:
        """Take back confirmations: (bubble id, state, language, text) for lines still confirmed with that text."""
        restored = 0
        with self.transaction():
            for bubble_id, state, language, text in states:
                cursor = self._connection.execute("""UPDATE bubbles SET translation_state=?, translation_language=?
                    WHERE id=? AND translation_state='confirmed' AND translation=?""",
                    (state, language, bubble_id, text))
                restored += cursor.rowcount
        return restored

    def rename_page(self, page_id: int, name: str):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("页面名称不能为空。")
        if self._connection.execute("UPDATE pages SET name=? WHERE id=?", (name.strip(), page_id)).rowcount != 1:
            raise KeyError(f"找不到页面 {page_id}。")

    def set_page_order(self, ids: list[int]):
        """Put the pages in this order; ids must name every page once."""
        current = [page.id for page in self.pages()]
        if sorted(ids) != sorted(current) or len(set(ids)) != len(ids):
            raise ValueError("页面顺序必须恰好包含工程里的每一页。")
        with self.transaction():
            for position, page_id in enumerate(ids, 1):
                self._connection.execute("UPDATE pages SET position=? WHERE id=?", (position, page_id))

    def _dependent_tables(self, root) -> list[tuple[str, str, str, str]]:
        """(table, column, parent table, parent column) for dependent rows, parents first."""
        tables = [row[0] for row in self._connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        links = {t: [(r[2], r[3], r[4]) for r in self._connection.execute(f"PRAGMA foreign_key_list('{t}')")]
                 for t in tables}
        found, order, frontier = {root}, [], [root]
        while frontier:
            parent = frontier.pop(0)
            for table in tables:
                for parent_table, column, parent_column in links[table]:
                    if parent_table == parent and table not in found:
                        found.add(table)
                        order.append((table, column, parent, parent_column))
                        frontier.append(table)
        return order

    def delete_page(self, page_id: int) -> dict:
        """Remove a page with everything on it; returns what restore_page needs to put it all back."""
        with self.transaction():
            page = self._connection.execute("SELECT * FROM pages WHERE id=?", (page_id,)).fetchone()
            if page is None:
                raise KeyError(f"找不到页面 {page_id}。")
            snapshot = self._snapshot("pages", [dict(page)])
            self._connection.execute("DELETE FROM pages WHERE id=?", (page_id,))
            return snapshot

    def snapshot_regions(self, page_id: int, ids: list[int], *, version_id: int | None = None) -> dict:
        """Capture complete rows and cascading child tables for regions without deleting them."""
        version = self.active_version(page_id) if version_id is None else version_id
        rows = []
        for ident in ids:
            row = self._connection.execute(
                "SELECT * FROM bubbles WHERE page_id=? AND version_id=? AND id=?",
                (page_id, version, ident)).fetchone()
            if row is None:
                raise KeyError(f"当前版本找不到对白 {ident}。")
            rows.append(dict(row))
        return self._snapshot("bubbles", rows)

    def delete_regions(self, page_id: int, ids: list[int]) -> dict:
        """Capture original IDs, ink and all cascading records together for undo."""
        with self.transaction():
            snapshot = self.snapshot_regions(page_id, ids)
            for ident in ids:
                self.delete_bubble(ident)
            return snapshot

    def _snapshot(self, root, records):
        rows = {root: records}
        tables = self._dependent_tables(root)
        for table, column, parent, parent_column in tables:
            keys = [row[parent_column] for row in rows[parent]]
            rows[table] = []
            for start in range(0, len(keys), 500):
                chunk = keys[start:start + 500]
                marks = ",".join("?" * len(chunk))
                rows[table] += [dict(r) for r in self._connection.execute(
                    f"SELECT * FROM {table} WHERE {column} IN ({marks})", chunk)]
        return {"order": [root, *(t[0] for t in tables)], "rows": rows}

    def restore_page(self, snapshot: dict):
        """Put back a page removed by delete_page, under the same ids."""
        self._restore_snapshot(snapshot)

    def restore_regions(self, page_id: int, snapshot: dict):
        """Restore deleted regions to their original version without renumbering existing IDs."""
        with self.transaction():
            version = self.active_version(page_id)
            if any(row["page_id"] != page_id or row["version_id"] != version
                   for row in snapshot["rows"]["bubbles"]):
                raise ValueError("撤销记录与当前页面版本不一致。")
            self._restore_snapshot(snapshot)

    def restore_reading_positions(self, page_id: int, order: list[int], *, version_id: int | None = None):
        """Restore exact reading_position sequence for existing bubbles on a page version."""
        ver = self.active_version(page_id) if version_id is None else version_id
        with self.transaction():
            present = {r[0] for r in self._connection.execute(
                "SELECT id FROM bubbles WHERE page_id=? AND version_id=?", (page_id, ver))}
            ordered = [bid for bid in order if bid in present]
            remaining = [bid for bid in sorted(present) if bid not in set(ordered)]
            self._connection.executemany(
                "UPDATE bubbles SET reading_position=? WHERE id=?",
                enumerate(ordered + remaining, 1))

    def _restore_snapshot(self, snapshot):
        with self.transaction():
            for table in snapshot["order"]:
                for row in snapshot["rows"].get(table, []):
                    names = list(row)
                    self._connection.execute(
                        f"INSERT INTO {table}({','.join(names)}) VALUES ({','.join('?' * len(names))})",
                        [row[n] for n in names])

    def image_bytes(self, page_id: int, *, original: bool = False) -> bytes:
        row = self._connection.execute(
            """SELECT CASE WHEN ? OR p.active_version=0 THEN p.image ELSE v.image END AS image
               FROM pages p LEFT JOIN page_versions v ON v.id=p.active_version AND v.page_id=p.id
               WHERE p.id=?""", (original, page_id)
        ).fetchone()
        if row is None:
            raise KeyError(f"找不到页面 {page_id}。")
        return row["image"]

    def picture_marks(self) -> dict[int, tuple]:
        """Each page's pictures, told apart cheaply (length, first and last 4 KiB): the imported one,
        never changed once imported, and the version shown now. Tells this project's file from
        another put in its place, even another version of the same import; choosing another
        version of a page tells, too."""
        return {row[0]: tuple(row[1:]) for row in self._connection.execute("""
            SELECT p.id, length(p.image), substr(p.image, 1, 4096), substr(p.image, -4096), p.active_version,
                   length(v.image), substr(v.image, 1, 4096), substr(v.image, -4096)
            FROM pages p LEFT JOIN page_versions v ON v.id=p.active_version AND v.page_id=p.id""")}

    def bubbles(self, page_id: int) -> list[Bubble]:
        rows = self._connection.execute(
            """SELECT b.*, COALESCE(r.revision, 0) AS review_revision
               FROM bubbles b LEFT JOIN review_revisions r ON r.bubble_id=b.id
               WHERE b.page_id=? AND b.version_id=? ORDER BY b.reading_position,b.id""",
            (page_id, self.active_version(page_id))
        ).fetchall()
        return [_bubble_from_row(row) for row in rows]

    def add_bubble(self, page_id: int, points: list[tuple[float, float]], font_size: int | None = None,
                   writing: str = "horizontal") -> Bubble:
        """A new empty region. font_size: its starting size (still the default, not a manual choice)."""
        points = _polygon(points)
        try:
            version = self.active_version(page_id)
        except KeyError as exc:
            raise sqlite3.IntegrityError("找不到气泡所属页面。") from exc
        bubble = Bubble(0, page_id, points, version_id=version)
        if font_size is not None:
            if type(font_size) is not int or not 1 <= font_size <= 1000:
                raise ValueError("字号必须是 1 到 1000 之间的整数。")
            bubble.font_size = font_size
        if writing not in WRITINGS:
            raise ValueError("排版方向只能是横排或竖排。")
        bubble.writing = writing
        with self.transaction():
            cursor = self._connection.execute("""
                INSERT INTO bubbles(page_id, points, source, translation, speaker, listener,
                                    font_family, font_size, writing, version_id, reading_position)
                SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, COALESCE(MAX(reading_position),0)+1
                FROM bubbles WHERE page_id=? AND version_id=?
                """, (page_id, json.dumps(bubble.points), bubble.source, bubble.translation,
                      bubble.speaker, bubble.listener, bubble.font_family, bubble.font_size, bubble.writing,
                      version, page_id, version))
            bubble.id = cursor.lastrowid
            row = self._connection.execute(
                "SELECT status FROM page_scan_states WHERE page_id=? AND version_id=?",
                (page_id, version)).fetchone()
            if row is not None and row["status"] == "no_dialogue":
                self._connection.execute(
                    "UPDATE page_scan_states SET status='done', error='' WHERE page_id=? AND version_id=?",
                    (page_id, version))
        return bubble

    def set_reading_order(self, page_id: int, ids: list[int]):
        with self.transaction():
            current = [r.id for r in self.bubbles(page_id)]
            if sorted(ids) != sorted(current):
                raise ValueError("本页对白已变化，请刷新后再排顺序。")
            self._connection.executemany("UPDATE bubbles SET reading_position=? WHERE id=?", enumerate(ids, 1))
            # Preserve manual geometry/order together: re-detection creates fresh IDs
            # at the end of the page, so the whole relative ordering matters.
            if ids != current:
                for ident in ids:
                    self.set_shape_manual(ident, True)

    def update_bubble(self, bubble: Bubble, *, preserve_translation_state: bool = False, expected: Bubble | None = None):
        points = _polygon(bubble.points)
        if type(bubble.font_size) is not int or bubble.font_size <= 0:
            raise ValueError("字号必须为正整数。")
        if bubble.source_origin not in ("ocr", "manual"):
            raise ValueError("未知原文来源。")
        if bubble.writing not in WRITINGS:
            raise ValueError("排版方向只能是横排或竖排。")
        masks = [json.dumps(_polygon(p)) if p is not None else None
                 for p in (bubble.erase_points, bubble.layout_points)]
        if preserve_translation_state:
            if (bubble.translation_state not in ("empty", "machine", "manual", "confirmed")
                    or bool(bubble.translation.strip()) != (bubble.translation_state != "empty")):
                raise ValueError("复制的译文与状态不一致。")
        state = bubble.translation_state if preserve_translation_state else None
        language = bubble.translation_language if preserve_translation_state else None
        manual_state = "manual" if bubble.translation.strip() else "empty"
        appearance = (bubble.font_family, bubble.font_size, bubble.font_bold)
        identity = (bubble.id, bubble.page_id, bubble.version_id)
        with self.transaction():
            if expected is not None:
                if (expected.id, expected.page_id, expected.version_id) != identity:
                    raise ValueError("保存的对白不属于当前区域。")
                self._check_active_bubble(expected)
            saved = self._connection.execute("""
                SELECT points,font_family,font_size,font_bold,font_source,font_base_size,translation,emphasis,emphasis_source,
                       source,speaker,listener,translation_language FROM bubbles
                WHERE id=? AND page_id=? AND version_id=?""", identity).fetchone()
            if saved is None:
                raise KeyError(f"找不到该页的气泡 {bubble.id}。")
            font_source, base = saved["font_source"], saved["font_base_size"]
            if preserve_translation_state:
                font_source, base = bubble.font_source, bubble.font_base_size
            elif bubble.font_source == "manual" or appearance != (saved["font_family"], saved["font_size"], saved["font_bold"]):
                font_source, base = "manual", None
            if preserve_translation_state:
                ranges = validate_ranges(bubble.translation, bubble.emphasis)
                emphasis_source = bubble.emphasis_source
            else:
                before = saved["translation"]
                ranges = _retain_emphasis(before, bubble.translation, validate_ranges(before, json.loads(saved["emphasis"])))
                emphasis_source = saved["emphasis_source"]
            points_json = json.dumps(points)
            row = self._connection.execute("""
                UPDATE bubbles SET points=?, source=?, translation=?, speaker=?, listener=?,
                                   font_family=?, font_size=?, font_bold=?, font_source=?, font_base_size=?,
                                   emphasis=?, emphasis_source=?, writing=?, writing_manual=?,
                                   source_origin=?, erase_points=?, layout_points=?,
                                   translation_state=COALESCE(?,CASE WHEN translation<>? THEN ? ELSE translation_state END),
                                   translation_language=CASE WHEN ?='empty' THEN '' ELSE COALESCE(?,translation_language) END
                WHERE id=? AND page_id=? AND version_id=?
                RETURNING translation_state,translation_language
                """, (points_json, bubble.source, bubble.translation, bubble.speaker,
                      bubble.listener, *appearance, font_source, base, json.dumps(ranges), emphasis_source, bubble.writing, int(bool(bubble.writing_manual)), bubble.source_origin, *masks,
                      state, bubble.translation, manual_state, manual_state, language, *identity)).fetchone()
            if not preserve_translation_state and points_json != saved["points"]:
                self.set_shape_manual(bubble.id, True)
            bubble.translation_state, bubble.translation_language = row
            bubble.font_source, bubble.font_base_size = font_source, base
            bubble.emphasis, bubble.emphasis_source = ranges, emphasis_source
            bubble.generated_ink, bubble.gen_mode, bubble.gen_model, bubble.gen_note = self._connection.execute(
                "SELECT generated_ink,gen_mode,gen_model,gen_note FROM bubbles WHERE id=?", (bubble.id,)).fetchone()
            if any(getattr(bubble, key) != saved[key] for key in ("translation", "source", "speaker", "listener", "translation_language")):
                changed_roles = [role for role in ("speaker", "listener")
                                 if getattr(bubble, role).strip() != saved[role].strip()]
                # Typing the initial cast for an untranslated line is not a correction.
                # Clearing/replacing a known name is, as is adding a role to machine text.
                role_correction = (not preserve_translation_state and changed_roles
                                   and saved["translation"] == bubble.translation
                                   and (bubble.translation_state == "machine" or any(saved[r].strip() for r in changed_roles)))
                keep_candidate = bool(role_correction and self._queue_reviewed_role(bubble))
                self._sync_variants_on_edit(bubble, saved["translation"], keep_candidate=keep_candidate)

    def set_translation(self, bubble: Bubble, text: str, state: str, language: str) -> Bubble:
        """Write against the same active-version dialogue snapshot used for translation."""
        if not isinstance(text, str) or not isinstance(language, str):
            raise ValueError("译文和目标语言必须为文字。")
        if state not in ("empty", "machine", "manual", "confirmed") or bool(text.strip()) != (state != "empty"):
            raise ValueError("译文与译文状态不一致。")
        if state == "machine" and bubble.translation_state in ("manual", "confirmed"):
            raise ValueError("这条译文已经由人工编辑或确认。")
        if state == "machine" and not language.strip():
            raise ValueError("机器翻译需要目标语言。")
        language = "" if state == "empty" else language.strip()
        with self.transaction():
            # A reader can change just the emphasis while the model is running.
            # Rebase those latest marks on the new text under the same transaction.
            current = self._connection.execute(
                "SELECT emphasis FROM bubbles WHERE id=? AND translation=?", (bubble.id, bubble.translation)).fetchone()
            if current is None:
                raise ValueError("页面版本、对白、角色或译文已变更，请重新载入后再试。")
            ranges = _retain_emphasis(bubble.translation, text,
                                      validate_ranges(bubble.translation, json.loads(current["emphasis"])))
            row = self._connection.execute("""
                UPDATE bubbles SET translation=?, translation_state=?, translation_language=?, emphasis=?
                WHERE id=? AND page_id=? AND version_id=(SELECT active_version FROM pages WHERE id=?)
                  AND version_id=? AND source=? AND speaker=? AND listener=?
                  AND translation=? AND translation_state=? AND translation_language=?
                RETURNING *
            """, (text, state, language, json.dumps(ranges), bubble.id, bubble.page_id, bubble.page_id, bubble.version_id,
                  bubble.source, bubble.speaker, bubble.listener, bubble.translation, bubble.translation_state,
                  bubble.translation_language)).fetchone()
            if row is None:
                raise ValueError("页面版本、对白、角色或译文已变更，请重新载入后再试。")
            updated = self._bubble_after_edit(row)
            if bubble.translation != text or bubble.translation_language != language or state in ("manual", "confirmed"):
                pending = self._connection.execute("SELECT 1 FROM role_retranslation_queue WHERE bubble_id=?",
                                                   (bubble.id,)).fetchone()
                self._sync_variants_on_edit(updated, bubble.translation, protect=state in ("manual", "confirmed"),
                                            keep_candidate=bool(pending))
            self._connection.execute("DELETE FROM role_retranslation_queue WHERE bubble_id=?", (bubble.id,))
            return updated

    def delete_bubble(self, bubble_id: int):
        cursor = self._connection.execute("DELETE FROM bubbles WHERE id = ?", (bubble_id,))
        if not cursor.rowcount:
            raise KeyError(f"找不到气泡 {bubble_id}。")
