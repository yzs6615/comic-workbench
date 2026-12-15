"""Editing the open chapter for the web canvas. Core thread only.

Every mutation mirrors a ``Workbench`` method in ``app.py``: the same storage call, the same undo
entry and the same message. Lettering pixels come from ``canvas._render_overlay`` — the function
the desktop canvas and ``render_page_layers`` (every export) use — one transparent PNG per
dialogue, positioned in page pixels. The browser only stacks them over the page, so what the
canvas shows is what the exports contain.
"""
from __future__ import annotations

import hashlib
import sqlite3
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, replace
from math import isfinite

from PySide6.QtCore import QPointF, QRectF, QSettings
from PySide6.QtGui import QFontDatabase, QImage

from canvas import (
    STATUS_ORDER, _area, _mask_paths, _outline, _render_overlay, _sound_effect_overlay, caption_path,
    caption_room, region_status, reshape_points,
)
from emphasis import python_offset, qt_offset
from lettering_fonts import FONT_MENU, project_family, qt_family
from margin_notes import decode_gray, note_size, note_text, place_note
from review_data import secret_violations
from storage import Bubble
from undo_store import StaleUndoError

from . import imaging

SHAPE_LABELS = {"points": "重画气泡轮廓", "erase_points": "画原文擦除区", "layout_points": "画译文排版区"}
STATE_LABELS = {"empty": "", "machine": "机器草稿", "manual": "人工编辑", "confirmed": "已定稿"}


@dataclass
class Result:
    """What a mutation did: the dialogue to select afterwards and a status-bar message."""
    selected: int | None = None
    message: str = ""
    changed: bool = True
    extra: dict | None = None


NOTE_FAMILY = "Noto Sans CJK SC"     # a plain face for translator's notes


def _bounds(points) -> tuple[float, float, float, float]:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def _notes(notes: dict | None) -> dict:
    """The model's word on a pun, and the note for readers it would print outside the frames."""
    return {"punNote": notes["note"] if notes else None, "readerNote": (notes or {}).get("reader") or None}


class Notice(Exception):
    """A refusal that is not an error: the desktop window shows these in its status bar."""


class EditConflict(ValueError):
    """A typed change made over text that has changed since (another window, another tool): nothing
    is saved, and the page is told what the line holds now, to show both versions."""

    def __init__(self, theirs: dict):
        super().__init__("这句在别处改过了，你的修改没有保存，还留在输入框里。")
        self.theirs = theirs


_TEXT_FIELDS = ("source", "translation", "speaker", "listener")
MISSING_WORDING = "请求没有说明要处理的是哪一版译文，没有执行。请刷新页面后再试。"
CHANGED_WORDING = "这句的译文已经变了（没有保存成功，或在别处改过），没有执行。请先处理保存提示，再试一次。"


def _same_wording(region, body):
    """Making a line final or marking words in it acts on the wording the page showed: refused when
    the request names none, or one the line no longer holds."""
    shown = body.get("text")
    if not isinstance(shown, str):
        raise ValueError(MISSING_WORDING)
    if shown != region.translation:
        raise ValueError(CHANGED_WORDING)


MISSING_SOURCE = "请求没有说明审阅的是哪一版原文，没有定稿。请刷新页面后再试。"
CHANGED_SOURCE = "这句的原文已经在别处改过，现在的译文对应的可能不是你看到的原文，没有定稿。请看过现在的原文和译文再定稿。"


def _same_source(region, body):
    """Making a line final acts on the source and translation reviewed together: refused when the
    request names no source, or one the line no longer holds (changed elsewhere, translation kept)."""
    shown = body.get("source")
    if not isinstance(shown, str):
        raise ValueError(MISSING_SOURCE)
    if shown != region.source:
        raise ValueError(CHANGED_SOURCE)


MISSING_CHECK = "没有说明采用的是哪一条原文疑点建议，没有改动原文。请刷新页面后再试。"
CHANGED_CHECK = ("这条原文疑点已经变了（原文在别处改过，或有了新的建议），没有采用。"
                 "页面已更新，请看过现在的建议再选。")
MISSING_DISMISS = "没有说明忽略的是哪一条原文疑点，没有忽略。请刷新页面后再试。"
CHANGED_DISMISS = ("这条原文疑点已经变了（原文在别处改过，或有了新的建议），没有忽略。"
                   "页面已更新，请看过现在的建议再选。")
MISSING_DRAFTS = "没有说明要定稿的是哪些机器草稿，没有定稿。请刷新页面后再试。"
CHANGED_DRAFTS = ("本页的机器草稿已经变了（有新的译文写入，或在别处改过），没有定稿。"
                  "页面已更新，请看过现在的译文再定稿。")


MISSING_EXPECT = ("这次修改没有说明改之前的内容，无法确认会不会覆盖别处的修改，没有保存。"
                  "请刷新页面后再试。")


def _room(rect) -> list[list[float]] | None:
    """A caption's rectangle as the outline the canvas draws round it."""
    if rect is None:
        return None
    left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
    return [[left, top], [right, top], [right, bottom], [left, bottom]]


def _points(raw, *, minimum: int = 3) -> list[tuple[float, float]]:
    if not isinstance(raw, list) or not minimum <= len(raw) <= 5000:
        raise ValueError("区域轮廓无效，请重新圈选。")
    points = []
    for item in raw:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError("区域轮廓无效，请重新圈选。")
        x, y = float(item[0]), float(item[1])
        if not (isfinite(x) and isfinite(y)):
            raise ValueError("区域轮廓无效，请重新圈选。")
        points.append((x, y))
    return points


def _pairs(points):
    return [[round(x, 2), round(y, 2)] for x, y in points] if points else None


def translation_language() -> str:
    return str(QSettings("ComicWorkbench", "Translation").value("language", "zh-Hans") or "zh-Hans")


def _language_name(tag: str) -> str:
    from translation_notes_dialog import language_name
    return language_name(tag)


def _undo_label(manager, ids) -> str:
    if not ids or manager._db is None:
        return ""
    row = manager._db.execute("SELECT label FROM steps WHERE id=?", (ids[-1],)).fetchone()
    return row[0] if row else ""


# Bumped when the lettering engine draws differently, so no window keeps showing the older picture.
INK_STYLE = "even-weight"


def adopt_source_checks(project) -> int:
    """全按建议: each open 原文疑点 takes the model's suggested reading, as 采用 does for one line
    (the source is corrected, the translation already follows it). Returns how many lines changed."""
    open_lines: dict[int, set[int]] = {}
    for page_id, bubble_id in project.source_check_places():
        open_lines.setdefault(page_id, set()).add(bubble_id)
    count = 0
    with project.transaction():
        for page_id, ids in open_lines.items():
            for bubble in project.bubbles(page_id):
                check = project.source_check(bubble) if bubble.id in ids else None
                if not check or check["quote"] not in bubble.source:
                    continue
                fixed = bubble.source.replace(check["quote"], check["fix"], 1)
                project.update_bubble(replace(bubble, source=fixed, source_origin="manual"), expected=bubble)
                count += 1
    return count


class Editor:
    """Page detail, lettering layers and every canvas/inspector edit of the open chapter."""

    def __init__(self, host):
        self.host = host
        self._ink: OrderedDict = OrderedDict()       # (path, bubble id, key) -> (x, y, png bytes, fit)
        self._effects: OrderedDict = OrderedDict()   # (path, page id, key) -> (x, y, png bytes)
        self._images: OrderedDict = OrderedDict()    # (path, page id, version) -> QImage
        self._clipboard: Bubble | None = None
        self.scanning = lambda: False               # set by the dialogue scan runner

    # -- access

    @property
    def session(self):
        if not self.host._core.in_core:
            raise RuntimeError("工程只能在工作台后台线程中访问。")
        if self.host.session is None:
            raise LookupError("没有打开的工程。")
        return self.host.session

    @property
    def project(self):
        return self.session.project

    def _page(self, page_id: int):
        pages = self.project.pages()
        for index, page in enumerate(pages, 1):
            if page.id == page_id:
                return index, page, len(pages)
        raise LookupError("这一页已不在工程中。")

    def _bubble(self, page_id: int, bubble_id) -> Bubble:
        bubble = next((b for b in self.project.bubbles(page_id) if b.id == bubble_id), None)
        if bubble is None:
            raise LookupError("这处对白已不存在，可能已被撤销、拆分或删除。")
        return bubble

    def _remember(self, entry: dict):
        if not entry["kind"].startswith("page_") and "version" not in entry:
            entry["version"] = self.project.active_version(entry["page"])
        self.session.undo_manager.push(entry)

    def _remember_shape(self, region: Bubble, label: str, *, shape_manual: bool = False):
        self._remember({"kind": "shape", "page": region.page_id, "id": region.id, "label": label,
                        "points": list(region.points), "erase": region.erase_points,
                        "layout": region.layout_points, "shape_manual": shape_manual})

    # -- page pixels

    def image(self, page_id: int) -> QImage:
        project = self.project
        version = project.active_version(page_id)
        key = (str(project.path), page_id, version)
        image = self._images.get(key)
        if image is None:
            image = QImage.fromData(project.image_bytes(page_id))
            if image.isNull():
                raise ValueError("无法读取这一页的图片。")
            self._images[key] = image
            while len(self._images) > 3:
                self._images.popitem(last=False)
        else:
            self._images.move_to_end(key)
        return image

    def image_bytes(self, page_id: int, version: int | None = None) -> tuple[bytes, str]:
        project = self.project
        self._page(page_id)
        if version is not None and version != project.active_version(page_id):
            raise LookupError("这一页的图片版本已更换。")
        data = project.image_bytes(page_id)
        kind = _media_type(data)
        if kind == "application/octet-stream":
            # A format the browser cannot show (TIFF and the like): hand over the decoded pixels.
            return imaging.encode(self.image(page_id)), "image/png"
        return data, kind

    @staticmethod
    def _signature(bubble: Bubble, version: int) -> str:
        parts = (tuple(map(tuple, bubble.points)), bubble.translation, bubble.font_family, bubble.font_size,
                 bubble.font_bold, tuple(map(tuple, bubble.emphasis)), bubble.gen_mode,
                 tuple(map(tuple, bubble.erase_points or ())), tuple(map(tuple, bubble.layout_points or ())),
                 version, INK_STYLE, bubble.writing)
        digest = hashlib.sha1(repr(parts).encode("utf-8"))
        if bubble.generated_ink:
            digest.update(bubble.generated_ink)
        return digest.hexdigest()[:16]

    def _ink_for(self, bubble: Bubble, image: QImage, version: int):
        """(x, y, png, fit) of this dialogue's lettering, or None when it letters nothing."""
        key = (str(self.project.path), bubble.id, self._signature(bubble, version))
        if key in self._ink:
            self._ink.move_to_end(key)
            return key[2], self._ink[key]
        path = _outline(bubble.points)
        layer = _render_overlay(bubble, path, image.rect(), _mask_paths(bubble, path), image)
        entry = None
        if layer:
            position, picture, fit = layer
            entry = (position.x(), position.y(), picture.width(), picture.height(), imaging.encode(picture), fit)
        self._ink[key] = entry
        while len(self._ink) > 1500:
            self._ink.popitem(last=False)
        return key[2], entry

    def ink_png(self, page_id: int, bubble_id: int) -> bytes:
        bubble = self._bubble(page_id, bubble_id)
        _key, entry = self._ink_for(bubble, self.image(page_id), self.project.active_version(page_id))
        if entry is None:
            raise LookupError("这处对白没有嵌字。")
        return entry[4]

    def _effects_for(self, page_id: int, image: QImage):
        project = self.project
        effects = project.sound_effects(page_id)
        visible = project.sound_effect_layer_visible(page_id)
        shown = [e for e in effects if e.visible and e.text.strip()] if visible else []
        return {"visible": visible, "count": len(effects), "layer": self.effects_layer(page_id, image, shown)}

    def effects_layer(self, page_id: int, image: QImage, shown) -> dict | None:
        """The transparent layer of these sound effects (the page's own, or a draft being edited)."""
        if not shown:
            return None
        digest = hashlib.sha1(repr([(e.id, e.text, e.x, e.y, e.width, e.height, e.font_family, e.font_size,
                                     e.color) for e in shown]).encode("utf-8")).hexdigest()[:16]
        key = (str(self.project.path), page_id, digest)
        entry = self._effects.get(key)
        if entry is None:
            overlay = _sound_effect_overlay(shown, image.rect())
            entry = None if overlay is None else (overlay[0].x(), overlay[0].y(), overlay[1].width(),
                                                    overlay[1].height(), imaging.encode(overlay[1]))
            self._effects[key] = entry
            while len(self._effects) > 64:
                self._effects.popitem(last=False)
        else:
            self._effects.move_to_end(key)
        return None if entry is None else {"x": entry[0], "y": entry[1], "w": entry[2], "h": entry[3], "key": digest}

    def effects_png(self, page_id: int, key: str) -> bytes:
        self._effects_for(page_id, self.image(page_id))
        entry = self._effects.get((str(self.project.path), page_id, key))
        if entry is None:
            raise LookupError("拟声词图层已更新，请重新载入本页。")
        return entry[4]

    # -- reading

    def page_detail(self, page_id: int) -> dict:
        project = self.project
        index, page, count = self._page(page_id)
        version = project.active_version(page_id)
        image = self.image(page_id)
        doubts = {bubble for pid, bubble in project.source_check_places() if pid == page_id}
        bubbles = []
        counts = {key: [] for key in STATUS_ORDER}
        for number, bubble in enumerate(project.bubbles(page_id), 1):
            key, entry = self._ink_for(bubble, image, version)
            fit = entry[5] if entry else None
            status = region_status(bubble, bubble.id in doubts, fit)
            counts[status].append(bubble.id)
            check = project.source_check(bubble) if bubble.id in doubts else None
            bubbles.append({
                "id": bubble.id,
                "index": number,
                "points": _pairs(bubble.points),
                "erase": _pairs(bubble.erase_points),
                "layout": _pairs(bubble.layout_points),
                "beside": caption_path(bubble) is not None,
                "caption": _room(caption_room(bubble)),
                "source": bubble.source,
                "translation": bubble.translation,
                "speaker": bubble.speaker,
                "listener": bubble.listener,
                "sourceOrigin": bubble.source_origin,
                "state": bubble.translation_state,
                "stateLabel": STATE_LABELS.get(bubble.translation_state, ""),
                "language": bubble.translation_language,
                "languageName": _language_name(bubble.translation_language),
                "font": {"family": bubble.font_family, "label": qt_family(bubble.font_family) or bubble.font_family,
                         "size": bubble.font_size, "bold": bubble.font_bold, "source": bubble.font_source},
                "emphasis": [[qt_offset(bubble.translation, a), qt_offset(bubble.translation, b)]
                             for a, b in bubble.emphasis],
                "emphasisSource": bubble.emphasis_source,
                "writing": bubble.writing,
                "writingManual": bubble.writing_manual,
                "gen": {"mode": bubble.gen_mode, "model": bubble.gen_model, "note": bubble.gen_note},
                "status": status,
                "fit": None if fit is None else {"pixels": fit.pixels, "lines": fit.lines, "complete": fit.complete,
                                                 "columns": fit.columns},
                "ink": None if entry is None else {"x": entry[0], "y": entry[1], "w": entry[2], "h": entry[3],
                                                   "key": key},
                "check": None if not check else {"quote": check["quote"], "fix": check["fix"],
                                                 "reason": check.get("reason", ""),
                                                 "quoteMeaning": check.get("quote_meaning", ""),
                                                 "fixMeaning": check.get("fix_meaning", "")},
                "hasAdvice": bool(project.get_translation_advice(bubble)),
                **_notes(project.translation_notes(bubble)),
            })
        return {
            "page": {"id": page.id, "name": page.name, "index": index, "count": count, "version": version,
                     "versions": project.versions(page_id), "width": image.width(), "height": image.height()},
            "bubbles": bubbles,
            "counts": counts,
            "effects": self._effects_for(page_id, image),
        }

    def lines(self) -> dict:
        project = self.project
        return {
            "lines": [[p, b, final] for p, b, final in project.line_order()],
            "doubts": [list(place) for place in project.source_check_places()],
            "review": [list(place) for place in project.review_places()],
            "emptySources": [list(place) for place in project.empty_sources()],
        }

    def names(self) -> list[str]:
        """Every speaker and listener named in this chapter, for the role fields' suggestions."""
        project = self.project
        seen: dict[str, None] = {}
        for page in project.pages():
            for bubble in project.bubbles(page.id):
                for name in (bubble.speaker.strip(), bubble.listener.strip()):
                    if name:
                        seen.setdefault(name, None)
        return list(seen)

    def undo_state(self) -> dict:
        manager = self.session.undo_manager
        return {"canUndo": manager.can_undo, "canRedo": manager.can_redo,
                "undoLabel": _undo_label(manager, manager._undo_ids),
                "redoLabel": _undo_label(manager, manager._redo_ids)}

    # -- edits on one page

    def mutate(self, page_id: int, op: str, body: dict) -> Result:
        self._page(page_id)
        handler = getattr(self, f"_op_{op}", None)
        if handler is None:
            raise ValueError(f"未知的编辑操作：{op}")
        try:
            return handler(page_id, body)
        except Notice as notice:
            return Result(selected=body.get("id"), message=str(notice), changed=False)
        except KeyError as exc:  # storage reports a vanished row this way
            raise LookupError(exc.args[0] if exc.args and isinstance(exc.args[0], str)
                              else "这处对白已不存在。") from None
        except sqlite3.Error as exc:
            raise ValueError(f"保存失败：{exc}") from None

    def _op_update(self, page_id, body) -> Result:
        """save_region: the inspector's text, role and font fields, saved as typed."""
        old = self._bubble(page_id, body.get("id"))
        fields = body.get("fields") or {}
        # Every change of a line's words names what it replaces (what the page showed): a field
        # changed since, in another window or by another tool, is not overwritten. A change that
        # names nothing is refused, so no way of writing words can skip the check.
        expect = body.get("expect")
        typed = [name for name in _TEXT_FIELDS if name in fields]
        if typed and (not isinstance(expect, dict) or not all(isinstance(expect.get(n), str) for n in typed)):
            raise ValueError(MISSING_EXPECT)
        theirs = {}
        for name in typed:
            seen = expect[name]
            if name in ("speaker", "listener"):
                seen = seen.strip()            # saved stripped, so compared stripped
            if seen != getattr(old, name):
                theirs[name] = getattr(old, name)
        if theirs:
            raise EditConflict(theirs)
        changes: dict = {}
        if "source" in fields:
            source = str(fields["source"])
            origin = fields.get("sourceOrigin")
            if origin not in (None, "ocr", "manual"):
                raise ValueError("未知原文来源。")
            changes["source"] = source
            changes["source_origin"] = origin or ("manual" if source != old.source else old.source_origin)
        if "translation" in fields:
            changes["translation"] = str(fields["translation"])
        for name in ("speaker", "listener"):
            if name in fields:
                changes[name] = str(fields[name]).strip()
        font = {}
        if "fontFamily" in fields:
            family = str(fields["fontFamily"]).strip()
            if not family:
                raise ValueError("请选择字体。")
            font["font_family"] = project_family(family)
        if "fontSize" in fields:
            size = fields["fontSize"]
            if type(size) is not int or not 1 <= size <= 1000:
                raise ValueError("字号须为 1–1000 的整数（原图像素）。")
            font["font_size"] = size
        if "fontBold" in fields:
            font["font_bold"] = bool(fields["fontBold"])
        if font:
            font["font_source"] = "manual"
        if "writing" in fields:
            if fields["writing"] not in ("horizontal", "vertical"):
                raise ValueError("排版方向只能是横排或竖排。")
            changes["writing"] = fields["writing"]
            changes["writing_manual"] = True        # following the original's direction leaves it alone
        region = replace(old, **changes, **font)
        with self.project.transaction():
            if region.translation != old.translation:
                violations = secret_violations(self.project, {region.id: region.translation})
                if violations:
                    # Rejected before it reaches storage, exactly like the desktop editor.
                    raise ValueError(f"未保存这次修改。铺垫句出现了谜底「{violations[0][1]}」，"
                                     "请改写译文或调整整章校对中的检查词。")
            self.project.update_bubble(region, expected=old)
        return Result(region.id, "已自动保存")

    def _op_create(self, page_id, body) -> Result:
        """create_region with nothing chosen to reshape: a new dialogue region."""
        points = _points(body.get("points"))
        if _area(points) < 4:
            raise Notice("圈得太小了，请沿对白区域重新圈选。")
        before_order = [b.id for b in self.project.bubbles(page_id)]
        bubble = self.project.add_bubble(page_id, points)
        self._remember({"kind": "create", "page": page_id, "ids": [bubble.id],
                        "before_order": before_order, "label": "圈选新对白"})
        return Result(bubble.id, "区域已保存，可以填写对白。")

    def _op_shape(self, page_id, body) -> Result:
        """create_region with a target: cut, add, or redraw the outline, erase or layout area."""
        region = self._bubble(page_id, body.get("id"))
        key = body.get("target")
        stroke = _points(body.get("stroke"))
        if key not in ("cut", "add", "points", "erase_points", "layout_points"):
            raise ValueError("未知的区域编辑方式。")
        if key != "points" and _outline(region.points).intersected(_outline(stroke)).isEmpty():
            raise ValueError("圈出的范围要和这个对白区域有重叠。")
        before_manual = self.project.is_shape_manual(region.id)
        if key in ("cut", "add"):
            shaped = reshape_points(region.points, stroke, key)
            if shaped is None:
                raise Notice("轮廓没有变化：请圈住轮廓边缘要切掉或补上的部分。")
            self.project.update_bubble(replace(region, points=shaped), expected=region)
            self._remember_shape(region, "切掉多余部分" if key == "cut" else "补上一块", shape_manual=before_manual)
            return Result(region.id, ("已切掉圈出的部分" if key == "cut" else "已补上圈出的部分") + "。Ctrl+Z 可撤销。")
        self.project.update_bubble(replace(region, **{key: stroke}), expected=region)
        self._remember_shape(region, SHAPE_LABELS[key], shape_manual=before_manual)
        return Result(region.id, f"已{SHAPE_LABELS[key]}。Ctrl+Z 可撤销。")

    def _op_reshape(self, page_id, body) -> Result:
        """reshape_region: a vertex of the selected outline was dragged."""
        region = self._bubble(page_id, body.get("id"))
        points = _points(body.get("points"))
        if len(set(points)) < 3 or _area(points) < 4:
            raise Notice("轮廓太小，已保持原样。")
        before_manual = self.project.is_shape_manual(region.id)
        self.project.update_bubble(replace(region, points=points), expected=region)
        self._remember_shape(region, "拖动轮廓顶点", shape_manual=before_manual)
        return Result(region.id, "")

    def _op_resetMasks(self, page_id, body) -> Result:
        region = self._bubble(page_id, body.get("id"))
        before_manual = self.project.is_shape_manual(region.id)
        self.project.update_bubble(replace(region, erase_points=None, layout_points=None), expected=region)
        self._remember_shape(region, "恢复擦除与排版", shape_manual=before_manual)
        return Result(region.id, "擦除区与排版区已恢复为气泡轮廓。Ctrl+Z 可撤销。")

    def _op_moveCaption(self, page_id, body) -> Result:
        """Lettering on the artwork: its translation's box, dragged elsewhere beside it on the page."""
        region = self._bubble(page_id, body.get("id"))
        if caption_path(region) is None:
            raise Notice("这处对白的译文排在框里，没有单独的译文框可挪。")
        dx, dy = body.get("dx"), body.get("dy")
        if not all(type(n) in (int, float) and isfinite(n) for n in (dx, dy)):
            raise ValueError("挪动距离无效。")
        image = self.image(page_id)
        xs = [x for x, _ in region.layout_points]
        ys = [y for _, y in region.layout_points]
        # The box stays on the page.
        dx = min(max(dx, -min(xs)), image.width() - max(xs))
        dy = min(max(dy, -min(ys)), image.height() - max(ys))
        moved = replace(region, layout_points=[(x + dx, y + dy) for x, y in region.layout_points])
        if caption_path(moved) is None:
            raise Notice("译文框不能压在原字上，已留在原处。")
        before_manual = self.project.is_shape_manual(region.id)
        self.project.update_bubble(moved, expected=region)
        self._remember_shape(region, "挪动画面字的译文", shape_manual=before_manual)
        return Result(region.id, "")

    def _op_cutCircled(self, page_id, body) -> Result:
        """cut_where_circled: take what was circled off the region it eats into most."""
        stroke = _points(body.get("stroke"))
        best, removed = None, 0.0
        for region in self.project.bubbles(page_id):
            shaped = reshape_points(region.points, stroke, "cut")
            if shaped is not None and _area(region.points) - _area(shaped) > removed:
                best, removed = (region, shaped), _area(region.points) - _area(shaped)
        if best is None:
            raise Notice("没有切到任何区域：请圈住气泡溢出到画面上的部分。")
        region, shaped = best
        before_manual = self.project.is_shape_manual(region.id)
        self.project.update_bubble(replace(region, points=shaped), expected=region)
        self._remember_shape(region, "切掉溢出部分", shape_manual=before_manual)
        return Result(region.id, "已切掉。可以继续圈下一处，Esc 退出切割模式，Ctrl+Z 撤回。")

    def _op_delete(self, page_id, body) -> Result:
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids or not all(type(i) is int for i in ids):
            raise ValueError("请选择要删除的对白。")
        present = {b.id for b in self.project.bubbles(page_id)}
        ids = [i for i in ids if i in present]
        if not ids:
            raise LookupError("这处对白已不存在。")
        self.session.delete_regions(page_id, ids)
        return Result(None, "已删除这处对白。Ctrl+Z 可撤回。" if len(ids) == 1 else f"已删除 {len(ids)} 处对白。Ctrl+Z 可撤回。")

    def _op_move(self, page_id, body) -> Result:
        """move_region: one place earlier or later in reading order."""
        bubble_id, step = body.get("id"), body.get("step")
        if step not in (-1, 1):
            raise ValueError("阅读顺序只能前后移动一位。")
        before_order = [b.id for b in self.project.bubbles(page_id)]
        if bubble_id not in before_order:
            raise LookupError("这处对白已不存在。")
        ids = list(before_order)
        index = ids.index(bubble_id)
        target = index + step
        if not 0 <= target < len(ids):
            raise Notice("已经是本页第一处对白。" if step < 0 else "已经是本页最后一处对白。")
        ids[index], ids[target] = ids[target], ids[index]
        self.project.set_reading_order(page_id, ids)
        self._remember({"kind": "reading_order", "page": page_id, "selected": bubble_id,
                        "before_order": before_order, "after_order": ids, "label": "调整阅读顺序"})
        return Result(bubble_id, f"已移到本页第 {target + 1} 处。Ctrl+Z 可撤回。")

    def _confirm_lines(self, page_id, bubbles, label, selected) -> int:
        """confirm_lines: mark these lines final in one undoable step; how many changed."""
        language = translation_language()
        changed = []
        with self.project.transaction():
            for bubble in bubbles:
                if not bubble.translation.strip() or bubble.translation_state == "confirmed":
                    continue
                self.project.set_translation(bubble, bubble.translation, "confirmed",
                                             bubble.translation_language or language)
                changed.append((bubble.id, bubble.translation_state, bubble.translation_language,
                                bubble.translation))
        if changed:
            self._remember({"kind": "confirm", "page": page_id, "id": selected, "label": label, "states": changed})
        return len(changed)

    def _op_confirm(self, page_id, body) -> Result:
        region = self._bubble(page_id, body.get("id"))
        # The page says which wording it is making final: if that is not the saved one (its save
        # was refused or has not landed, or it changed elsewhere), nothing is made final.
        if isinstance(body.get("text"), str) and body["text"] != region.translation:
            raise ValueError("这句的新译文还没有保存成功，没有定稿。请先处理保存提示，再按 Ctrl+Enter。")
        _same_wording(region, body)
        _same_source(region, body)
        if not region.translation.strip():
            raise Notice("这句还没有译文，写好后再定稿。")
        count = self._confirm_lines(page_id, [region], "定稿", region.id)
        return Result(region.id, "", changed=bool(count), extra={"confirmed": count})

    def _op_confirmPage(self, page_id, body) -> Result:
        """本页机器草稿全部定稿: the page names the machine drafts it showed (id → wording); when the
        page now holds any other set or wording (a translation landed meanwhile, a line changed
        elsewhere), nothing is made final, so no wording is made final unseen."""
        shown = body.get("drafts")
        sources = body.get("sources")
        if (not isinstance(shown, dict) or not all(isinstance(text, str) for text in shown.values())
                or not isinstance(sources, dict) or not all(isinstance(text, str) for text in sources.values())):
            raise ValueError(MISSING_DRAFTS)
        drafts = [b for b in self.project.bubbles(page_id) if b.translation.strip() and b.translation_state == "machine"]
        if {str(b.id): b.translation for b in drafts} != {str(key): text for key, text in shown.items()}:
            raise ValueError(CHANGED_DRAFTS)
        # Each draft with the source it was read against: one whose source changed elsewhere (its
        # translation kept) is not made final unseen.
        if {str(b.id): b.source for b in drafts} != {str(key): text for key, text in sources.items()}:
            raise ValueError(CHANGED_DRAFTS)
        count = self._confirm_lines(page_id, drafts, "本页全部定稿", body.get("id")) if drafts else 0
        return Result(body.get("id"), f"本页 {count} 句机器草稿已定稿。Ctrl+Z 可撤回。" if count
                      else "本页没有待定稿的机器草稿。", changed=bool(count))

    def _op_confirmAs(self, page_id, body) -> Result:
        """confirm_translation (定稿并指定语言…): final, in the language named; undone like 定稿."""
        region = self._bubble(page_id, body.get("id"))
        _same_wording(region, body)
        _same_source(region, body)
        if not region.translation.strip():
            raise Notice("这句还没有译文，写好后再定稿。")
        language = str(body.get("language") or "").strip()
        if not language or len(language) > 40:
            raise Notice("请选择或输入译文语言。")
        name = _language_name(language) or language
        if region.translation_state == "confirmed" and region.translation_language == language:
            return Result(region.id, f"这句已按{name}定稿。", changed=False)
        self.project.set_translation(region, region.translation, "confirmed", language)
        self._remember({"kind": "confirm", "page": page_id, "id": region.id, "label": "定稿并指定语言",
                        "states": [(region.id, region.translation_state, region.translation_language,
                                    region.translation)]})
        return Result(region.id, f"已定稿，译文语言为{name}。Ctrl+Z 可撤回。")

    def _op_localInk(self, page_id, body) -> Result:
        """fallback_ink (所选生成字层改用本地嵌字): not in the undo history, as in the desktop window."""
        region = self._bubble(page_id, body.get("id"))
        if region.gen_mode != "generated":
            raise Notice("这句没有生成字层，已在使用本地嵌字。")
        self.project.set_generated_lettering(region, None, model=region.gen_model, note="已手动切换为本地嵌字。")
        return Result(region.id, "已改用本地嵌字。")

    def _shown_check(self, region, body, missing: str, changed: str) -> dict:
        """The 原文疑点 the page names (the source and the suggestion it showed), if it is still the
        line's: one whose source changed, or that a newer check replaced, is not acted on."""
        shown = [body.get(key) for key in ("source", "quote", "fix")]
        if not all(isinstance(value, str) for value in shown):
            raise ValueError(missing)
        check = self.project.source_check(region)
        if not check:
            raise Notice("这条原文疑点已处理。")
        if shown != [region.source, check["quote"], check["fix"]]:
            raise ValueError(changed)
        return check

    def _op_adoptCheck(self, page_id, body) -> Result:
        """采用原文疑点建议: only the suggestion that was shown (_shown_check)."""
        region = self._bubble(page_id, body.get("id"))
        check = self._shown_check(region, body, MISSING_CHECK, CHANGED_CHECK)
        fixed = region.source.replace(check["quote"], check["fix"], 1)
        self.project.update_bubble(replace(region, source=fixed, source_origin="manual"), expected=region)
        return Result(region.id, f"原文已改为「{check['fix']}」，译文未变。")

    def _op_adoptAllChecks(self, page_id, body) -> Result:
        """全按建议: every open 原文疑点 in the chapter takes the suggested reading at once."""
        count = adopt_source_checks(self.project)
        if not count:
            raise Notice("整章没有待处理的原文疑点。")
        return Result(body.get("id"), f"已按建议改正 {count} 处原文，译文未变。")

    def _op_dismissCheck(self, page_id, body) -> Result:
        """忽略原文疑点: only the one that was shown (_shown_check). Dismissing keeps this source from
        being doubted again, so an old window must not dismiss a doubt raised about a newer source."""
        with self.project.transaction():
            region = self._bubble(page_id, body.get("id"))
            self._shown_check(region, body, MISSING_DISMISS, CHANGED_DISMISS)
            self.project.dismiss_source_check(region)
        return Result(region.id, "已忽略这条原文疑点，原文保持不变；这句原文不再提示疑点。")

    def _op_noteOut(self, page_id, body) -> Result:
        """The pun's note for readers, printed small on the paper outside the frames (a text of the
        sound-effect layer, so it is moved, edited and exported like one)."""
        project = self.project
        region = self._bubble(page_id, body.get("id"))
        notes = project.translation_notes(region)
        note = notes and (notes["reader"] or notes["note"])
        if not note:
            raise Notice("这句没有梗的说明，没有可放的译注。")
        text = note_text(note)
        with project.transaction():
            version = project.active_version(page_id)
            effects = project.sound_effects(page_id)
            bubbles = project.bubbles(page_id)
            visible = project.sound_effect_layer_visible(page_id)
        if any(effect.text == text for effect in effects):
            raise Notice("这条译注已经在本页了，可在拟声词图层里移动或修改。")
        avoid = [_bounds(b.points) for b in bubbles] + [(e.x, e.y, e.width, e.height) for e in effects]
        left, top, width, height = _bounds(region.points)
        box = place_note(decode_gray(project.image_bytes(page_id)), (left, top, left + width, top + height), text,
                         note_size([b.font_size for b in bubbles if b.translation.strip()]), avoid)
        if box is None:
            raise Notice("这页没有足够的空白放译注，可以在拟声词图层里圈一个位置手动添加。")
        project.add_sound_effect(page_id, box.x, box.y, box.width, box.height, text=text,
                                 font_family=NOTE_FAMILY, font_size=box.size, expected_version=version)
        where = "画框外的空白处" if box.outside else "画面里的空白处（画框外放不下）"
        hidden = "" if visible else "拟声词图层现在是隐藏的，显示后才看得到，导出时也才包含。"
        return Result(region.id, f"译注已放到{where}，可在拟声词图层里移动、改字或删除。{hidden}")

    def _op_emphasis(self, page_id, body) -> Result:
        """change_emphasis: spans in UTF-16 positions (as typed in the field), or null to unlock."""
        region = self._bubble(page_id, body.get("id"))
        spans = body.get("spans")
        if spans is None:
            self.project.allow_model_emphasis(region)
            return Result(region.id, "下次翻译将重新选择强调词")
        if not isinstance(spans, list):
            raise ValueError("强调选区须为列表。")
        # The spans were chosen in the wording the field showed: on any other they mark other words.
        _same_wording(region, body)
        text = region.translation
        ranges = []
        for pair in spans:
            if not isinstance(pair, list) or len(pair) != 2 or not all(type(v) is int for v in pair):
                raise ValueError("每个强调选区需要起点和终点。")
            ranges.append((python_offset(text, pair[0]), python_offset(text, pair[1])))
        self.project.set_manual_emphasis(region, tuple(sorted(ranges)))
        return Result(region.id, "已保存人工强调")

    def _op_autoFont(self, page_id, body) -> Result:
        region = self._bubble(page_id, body.get("id"))
        self.project.allow_model_lettering(region)
        return Result(region.id, "下次翻译允许自动选字。")

    def _split_parts(self, region, body):
        raw = body.get("parts")
        if not isinstance(raw, list) or not 1 <= len(raw) <= 2:
            raise ValueError("拆分需要两个新的对白区域。")
        return [_points(part) for part in raw]

    def _op_splitCheck(self, page_id, body) -> Result:
        from region_groups import _validate_part
        region = self._bubble(page_id, body.get("id"))
        parts = self._split_parts(region, body)
        for index, part in enumerate(parts):
            _validate_part(region, parts[:index], part)
        return Result(region.id, "两个区域已圈好，可以确认拆分。" if len(parts) == 2 else "请圈选第二条对白。",
                      changed=False)

    def _op_split(self, page_id, body) -> Result:
        region = self._bubble(page_id, body.get("id"))
        parts = self._split_parts(region, body)
        if len(parts) != 2:
            raise ValueError("拆分需要两个新的对白区域。")
        selected = self.session.split_region(region, parts)
        return Result(selected, "已拆分为两处对白。Ctrl+Z 可撤回。")

    def _op_mergeCheck(self, page_id, body) -> Result:
        from region_groups import _merged_bubble
        region = self._bubble(page_id, body.get("id"))
        other = self._bubble(page_id, body.get("other"))
        if other.id == region.id:
            raise Notice("请选择另一条对白。")
        _merged_bubble(region, other)
        return Result(region.id, "可合并，原图中两区域以外的部分会保留。", changed=False)

    def _op_merge(self, page_id, body) -> Result:
        region = self._bubble(page_id, body.get("id"))
        other = self._bubble(page_id, body.get("other"))
        if other.id == region.id:
            raise ValueError("请选择另一条对白。")
        selected = self.session.merge_regions(region, other.id)
        return Result(selected, "已合并两处对白。Ctrl+Z 可撤回。")

    def _op_copy(self, page_id, body) -> Result:
        """copy_bubble: an independent snapshot; the system clipboard gets its plain text."""
        bubble = self._bubble(page_id, body.get("id"))
        self._clipboard = deepcopy(bubble)
        return Result(bubble.id, "已复制对白和排版。将鼠标移到目标位置，按 Ctrl+V 粘贴。", changed=False,
                      extra={"text": bubble.translation or bubble.source})

    def _op_duplicate(self, page_id, body) -> Result:
        return self._insert_copy(page_id, deepcopy(self._bubble(page_id, body.get("id"))), None, "创建对白副本")

    def _op_paste(self, page_id, body) -> Result:
        if self._clipboard is None:
            raise Notice("剪贴板里没有复制的对白。先选中对白按 Ctrl+C。")
        at = body.get("at")
        target = None
        if isinstance(at, list) and len(at) == 2:
            image = self.image(page_id)
            point = QPointF(float(at[0]), float(at[1]))
            if QRectF(image.rect()).contains(point):
                target = point
        return self._insert_copy(page_id, self._clipboard, target, "粘贴对白")

    def has_clipboard(self) -> bool:
        return self._clipboard is not None

    def _insert_copy(self, page_id, source: Bubble, target, label) -> Result:
        """BubbleClipboard._insert_copy: a copy with its own identity, never sharing review links."""
        from bubble_clipboard import _place
        project = self.project
        image = self.image(page_id)
        with project.transaction():
            current = project.bubbles(page_id)
            positioned = _place(source, QRectF(image.rect()), current, target)
            new = project.add_bubble(page_id, positioned.points)
            bubble = replace(positioned, id=new.id, page_id=new.page_id, version_id=new.version_id,
                             review_revision=0)
            project.update_bubble(bubble, preserve_translation_state=True)
            project.set_shape_manual(bubble.id)
            if source.gen_mode:
                project.set_generated_lettering(bubble, source.generated_ink, model=source.gen_model,
                                                note=source.gen_note)
        self._remember({"kind": "create", "page": new.page_id, "version": new.version_id,
                        "ids": [new.id], "before_order": [b.id for b in current], "label": label})
        return Result(new.id, "已创建独立对白。双击可编辑译文，按 Ctrl+Z 撤销。")

    # -- pages

    def rename_page(self, page_id: int, name: str) -> str:
        name = (name or "").strip()
        _index, page, _count = self._page(page_id)
        if not name:
            raise ValueError("页面名称不能为空。")
        if len(name) > 200:
            raise ValueError("页面名称太长。")
        if name == page.name:
            return ""
        self.session.rename_page(page_id, name)
        return f"已重命名为「{name}」。Ctrl+Z 可撤回。"

    def order_pages(self, ids, current: int | None, label: str) -> str:
        if self.scanning():
            raise RuntimeError("正在找对白，完成后再调整页序。")
        existing = [p.id for p in self.project.pages()]
        if not isinstance(ids, list) or sorted(ids) != sorted(existing):
            raise ValueError("页序与工程中的页面不一致，请刷新后重试。")
        if not self.session.set_page_order(ids, current_page=current, label=label):
            return ""
        return f"已移到第 {ids.index(current) + 1} 页。Ctrl+Z 可撤回。" if current in ids and label == "调整页序" \
            else "页序已调整。Ctrl+Z 可撤回。"

    def delete_page(self, page_id: int) -> tuple[str, int | None]:
        if self.scanning():
            raise RuntimeError("正在找对白，完成后再删除页面。")
        index, page, _count = self._page(page_id)
        ids = [p.id for p in self.project.pages()]
        self.session.delete_page(page_id)
        rest = [i for i in ids if i != page_id]
        follow = rest[min(index - 1, len(rest) - 1)] if rest else None
        return f"已删除第 {index} 页「{page.name}」。Ctrl+Z 可撤回。", follow

    # -- history

    def history(self, *, reverse: bool) -> dict:
        """_apply_history: undo or redo the last logical edit, with the desktop window's messages."""
        if self.scanning():
            raise RuntimeError("正在找对白，请先停止或等待识别结束，再撤销或重做。")
        manager = self.session.undo_manager
        if reverse and not manager.can_undo:
            return {"pageId": None, "selected": None, "message": "没有可撤销的修改。", "changed": False}
        if not reverse and not manager.can_redo:
            return {"pageId": None, "selected": None, "message": "没有可重做的修改。", "changed": False}
        try:
            outcome = self.session.undo() if reverse else self.session.redo()
        except StaleUndoError as exc:
            raise ValueError(str(exc)) from None
        if outcome is None:
            return {"pageId": None, "selected": None, "message": "", "changed": False}
        prefix = "已切回操作时的页面版本，" if outcome.switched_version else ""
        verb = "已撤销" if reverse else "已重做"
        if outcome.skipped_pages:
            count = len(outcome.affected_pages)
            result = f"{verb} {count} 页" if count else "未改动任何页面"
            message = f"{prefix}{result}，跳过 {len(outcome.skipped_pages)} 页（已有后续编辑或页面已移除）。"
        else:
            message = f"{prefix}{verb}：{outcome.label}"
        page_id = outcome.page_id
        if page_id is not None and page_id not in {p.id for p in self.project.pages()}:
            page_id = None
        return {"pageId": page_id, "selected": outcome.selected_id, "message": message, "changed": True,
                "reloadPages": outcome.reload_pages}


def fonts() -> dict:
    """The bundled lettering faces grouped as the desktop menu has them, then this PC's own."""
    from lettering_fonts import register_fonts
    available = register_fonts()
    bundled = set()
    menu = []
    for group, choices in FONT_MENU.items():
        items = []
        for label, family in choices:
            bundled.add(family)
            items.append({"label": label, "family": family, "available": family in available})
        menu.append({"group": group, "items": items})
    system = sorted({f for f in QFontDatabase.families() if f not in bundled and not f.startswith("@")},
                    key=str.casefold)
    return {"menu": menu, "system": system}


def _media_type(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:2] == b"BM":
        return "image/bmp"
    if data[:4] in (b"GIF8",):
        return "image/gif"
    return "application/octet-stream"
