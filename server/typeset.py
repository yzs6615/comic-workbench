"""Lettering detail work of the open chapter, as the desktop dialogs do it.

* 长短译文试排 (variant_dialog.VariantDialog): the full and the short translation lettered in the
  same bubble, a short candidate from a model or a WorkBuddy reply, saved or adopted on purpose.
* 字太小 · 章节校对 (size_review + variant_fit.scan_chapter): every lettered line measured with the
  exporter's own geometry, the ones that read too small listed for comparison.
* 拟声词图层 (sound_effect_dialog.SoundEffectControls / SoundEffectDialog): the page's sound
  effects added, edited, moved, hidden and deleted, with the edited one previewed on the page.

Generating a candidate never changes the chapter (variant_model.build_short_request); every save
is checked against the snapshot the page was shown with, as the dialogs checked theirs.
"""
from __future__ import annotations

import hashlib
from dataclasses import replace

from PySide6.QtCore import QRectF

from canvas import _outline, caption_path
from lettering_fonts import FONT_MENU, register_fonts
from storage import WRITINGS, SoundEffect, variant_short_emphasis
from translation_provider import ModelConfig, validate_config
from variant_fit import preview_bubble, scan_chapter, scan_page
from variant_model import build_short_request, parse_short, review_short
from workbuddy_exchange import render_prompt

VARIANTS_STALE = "长短译稿已发生变化，请重新打开试排。"
CONTEXT_CHANGED = "章节资料或对白上下文已经变化，请重新生成候选。"
EFFECT_STALE = "拟声词或页面版本已经变化，请刷新后重试。"
STATES = {"machine": "机器草稿", "manual": "人工编辑", "confirmed": "已确认"}


def _digest(value) -> str:
    return hashlib.sha1(repr(value).encode("utf-8")).hexdigest()[:16]


def _fit_text(fit) -> str:
    if fit is None:
        return "—"
    return f"{fit.pixels} px · {fit.lines} 行" if fit.complete else "未能完整排入"


def _effect(effect: SoundEffect) -> dict:
    return {"id": effect.id, "text": effect.text, "x": effect.x, "y": effect.y, "width": effect.width,
            "height": effect.height, "family": effect.font_family, "size": effect.font_size,
            "color": effect.color, "visible": effect.visible}


def _effect_fields(raw: dict) -> dict:
    """The dialog's fields, in SoundEffect's own names (validated by SoundEffect itself)."""
    fields = {}
    for name, key in (("text", "text"), ("font_family", "family"), ("font_size", "size"), ("color", "color"),
                      ("visible", "visible"), ("x", "x"), ("y", "y"), ("width", "width"), ("height", "height")):
        if key in raw:
            fields[name] = raw[key]
    return fields


class Typeset:
    def __init__(self, host, editor, translation):
        self.host, self.editor, self.translation = host, editor, translation
        # The variant dialog's own model config: it starts from the window's (the last chapter
        # translation's) and lives as long as the dialog (variant_dialog._api_config).
        self.config: ModelConfig | None = None

    @property
    def project(self):
        return self.editor.project

    # -- 长短译文试排

    def _pair(self, bubble):
        return self.project.translation_variants(bubble)

    def _base(self, bubble, pair) -> str:
        return _digest((bubble, pair))

    def _current(self, page_id: int, bubble_id: int, base: str):
        project = self.project
        with project.transaction():
            bubble = self.editor._bubble(page_id, bubble_id)
            pair = self._pair(bubble)
        if self._base(bubble, pair) != base:
            raise ValueError(VARIANTS_STALE)
        return bubble, pair

    def service(self) -> dict:
        config = self.config or self.translation.session_text
        if config is None:
            return {"endpoint": "", "model": "", "hasKey": False}
        return {"endpoint": config.base_url, "model": config.model, "hasKey": bool(config.api_key)}

    def variants(self, page_id: int, bubble_id: int, *, opening: bool = False) -> dict:
        project = self.project
        if opening:
            self.config = None
        with project.transaction():
            bubbles = project.bubbles(page_id)
            order, bubble = next(((n, b) for n, b in enumerate(bubbles, 1) if b.id == bubble_id), (0, None))
            if bubble is None:
                raise LookupError("这处对白已不存在，可能已被撤销、拆分或删除。")
            if not bubble.translation.strip():
                raise ValueError("这句还没有译文，先翻译或填写后再试排。")
            pair = self._pair(bubble)
            image = self.editor.image(page_id)
        focus = _outline(bubble.points).boundingRect()
        x, y = max(18.0, focus.width() * 0.2), max(24.0, focus.height() * 0.65)
        crop = focus.adjusted(-x, -y, x, y).intersected(QRectF(image.rect()))
        parties = " → ".join(name for name in (bubble.speaker, bubble.listener) if name)
        return {
            "pageId": page_id, "bubbleId": bubble.id, "order": order,
            "full": pair.full, "short": pair.short, "active": pair.active,
            "shortManual": pair.short_manual, "shortStale": pair.short_stale,
            "translation": bubble.translation, "state": STATES.get(bubble.translation_state, ""),
            "generated": bubble.gen_mode == "generated",
            "source": bubble.source, "parties": parties,
            "crop": {"x": crop.x(), "y": crop.y(), "w": crop.width(), "h": crop.height()},
            "base": self._base(bubble, pair), "service": self.service(),
        }

    def _marks(self, pair, text: str, manual: bool):
        return pair.short_emphasis if text == pair.short else variant_short_emphasis(pair, text, manual=manual)

    def variant_draft(self, page_id: int, bubble_id: int, short: str, manual: bool) -> dict:
        """VariantDialog.refresh: both versions lettered in the bubble, and the short one checked."""
        project = self.project
        with project.transaction():
            bubble = self.editor._bubble(page_id, bubble_id)
            pair = self._pair(bubble)
            metadata = project.translation_metadata()
            version = project.active_version(page_id)
        image = self.editor.image(page_id)
        out = {}
        for which, text, marks in (("full", pair.full, pair.full_emphasis),
                                   ("short", short, self._marks(pair, short, manual))):
            if not text.strip():
                out[which] = {"ink": None, "fit": "—", "overflow": False}
                continue
            shown = preview_bubble(bubble, text, marks)
            key, entry = self.editor._ink_for(shown, image, version)
            fit = entry[5] if entry else None
            out[which] = {
                "ink": None if entry is None else {"x": entry[0], "y": entry[1], "w": entry[2], "h": entry[3], "key": key},
                "fit": _fit_text(fit), "overflow": bool(fit and not fit.complete),
            }
        risks = review_short(pair.full, short, bubble, metadata) if short.strip() else []
        return {**out, "risks": risks}

    def save_short(self, page_id: int, bubble_id: int, text: str, manual: bool, base: str) -> dict:
        project = self.project
        with project.transaction():
            bubble, pair = self._current(page_id, bubble_id, base)
            project.save_short_variant(bubble, text, manual=manual, expected=pair)
        return {**self.variants(page_id, bubble_id), "message": "精简候选已保存。"}

    def adopt(self, page_id: int, bubble_id: int, which: str, text: str, manual: bool, base: str) -> str:
        project = self.project
        with project.transaction():
            bubble, expected = self._current(page_id, bubble_id, base)
            if which == "short" and text != expected.short:
                expected = project.save_short_variant(bubble, text, manual=manual, expected=expected)
            project.adopt_variant(bubble, which, expected=expected)
        return "已采用精简译文。" if which == "short" else "已采用完整译文。"

    def _request(self, page_id: int, bubble_id: int, base: str):
        bubble, pair = self._current(page_id, bubble_id, base)
        if pair.short_manual:
            raise ValueError("精简稿已由人工修改，保留现有内容。")
        return build_short_request(self.project, bubble, pair.full)

    def short_prompt(self, page_id: int, bubble_id: int, base: str) -> dict:
        messages = self._request(page_id, bubble_id, base)
        return {"prompt": render_prompt(messages), "basis": _digest(messages)}

    def ask(self, page_id: int, bubble_id: int, endpoint: str, model: str, key: str, base: str):
        """_api_config + request_candidate: the messages and the config the request goes with."""
        messages = self._request(page_id, bubble_id, base)
        endpoint = endpoint.strip()
        if not key:
            for known in (self.config, self.translation.session_text):
                if known is not None and known.base_url == endpoint:
                    key = known.api_key
                    break
        config = ModelConfig(endpoint, model.strip(), key.strip())
        validate_config(config)
        self.config = config
        return config, messages

    def received(self, page_id: int, bubble_id: int, base: str, basis: str, text: str) -> dict:
        """receive_candidate: kept only if nothing it was asked about has changed since."""
        short = parse_short(text)
        project = self.project
        with project.transaction():
            bubble, pair = self._current(page_id, bubble_id, base)
            if _digest(build_short_request(project, bubble, pair.full)) != basis:
                raise ValueError(CONTEXT_CHANGED)
        return {"short": short, "same": short == pair.full}

    # -- 字太小 · 章节校对

    @staticmethod
    def _size_row(row) -> dict:
        fit = row.fit
        return {
            "pageId": row.page_id, "versionId": row.version_id, "bubbleId": row.bubble_id,
            "page": row.page_number, "order": row.order, "speaker": row.speaker,
            "text": " ".join(row.text.split()), "requested": row.requested,
            "fit": None if fit is None else {"pixels": fit.pixels, "lines": fit.lines, "complete": fit.complete},
        }

    def sizes(self) -> dict:
        rows = scan_chapter(self.project, lambda _message: None)
        return {"rows": [self._size_row(r) for r in rows]}

    def size_page(self, page_id: int) -> dict:
        index, _page, _count = self.editor._page(page_id)
        with self.project.transaction():
            rows = scan_page(self.project, page_id, index)
        return {"pageId": page_id, "rows": [self._size_row(r) for r in rows]}

    # -- 按原文定字号

    def original_inputs(self, page_id: int) -> tuple[int, bytes, dict]:
        """What measuring a page needs, read on the core thread: its version, image and region outlines."""
        self.editor._page(page_id)
        project = self.project
        with project.transaction():
            version = project.active_version(page_id)
            data = project.image_bytes(page_id)
            outlines = {b.id: b.points for b in project.bubbles(page_id)}
        return version, data, outlines

    def apply_original_sizes(self, page_id: int, version: int, sizes: dict[int, int]) -> dict:
        """Set each measured region's size; hand-set sizes and generated lettering stay as they are."""
        project = self.project
        index, _page, _count = self.editor._page(page_id)
        changed, kept, missed, same = [], 0, 0, 0
        with project.transaction():
            if project.active_version(page_id) != version:
                raise ValueError("这一页在量字号时被修改了，请重新开始。")
            for bubble in project.bubbles(page_id):
                if not bubble.translation.strip():
                    continue
                # A caption beside lettering on the artwork stays small, whatever the size of that lettering.
                if bubble.font_source == "manual" or bubble.gen_mode == "generated" or caption_path(bubble) is not None:
                    kept += 1
                    continue
                if bubble.id not in sizes:
                    missed += 1
                    continue
                result = project.set_lettering_base(bubble, sizes[bubble.id])
                if result is None:
                    kept += 1
                elif not result["changed"]:
                    same += 1
                else:
                    changed.append({"pageId": page_id, "bubbleId": bubble.id, "size": result["size"],
                                    "before": result["before"]})
        return {"pageId": page_id, "page": index, "changed": changed, "kept": kept, "missed": missed, "same": same}

    def restore_original_sizes(self, rows: list[dict]) -> dict:
        project = self.project
        restored, pages = 0, set()
        with project.transaction():
            for row in rows:
                try:
                    bubble = self.editor._bubble(row["pageId"], row["bubbleId"])
                except (LookupError, ValueError):
                    continue
                if project.restore_lettering_size(bubble, row["size"], row["before"]):
                    restored += 1
                    pages.add(row["pageId"])
        return {"restored": restored, "skipped": len(rows) - restored, "pages": sorted(pages)}

    # -- 整章横排 / 竖排

    def chapter_writing(self, writing: str) -> dict:
        """Every region of the chapter to lines or columns; hand-chosen directions and generated
        lettering stay as they are."""
        if writing not in WRITINGS:
            raise ValueError("排版方向只能是横排或竖排。")
        project = self.project
        rows, kept = [], 0
        with project.transaction():
            for page in project.pages():
                for bubble in project.bubbles(page.id):
                    if bubble.writing == writing:
                        continue
                    if bubble.writing_manual or bubble.gen_mode == "generated":
                        kept += 1
                        continue
                    rows.append({"pageId": page.id, "bubbleId": bubble.id, "writing": bubble.writing})
            project.set_writing([row["bubbleId"] for row in rows], writing)
        return {"changed": rows, "kept": kept, "pages": sorted({row["pageId"] for row in rows})}

    def apply_original_writing(self, page_id: int, version: int, directions: dict[int, str]) -> dict:
        """Each region the way its original runs; hand-chosen directions and generated lettering stay."""
        project = self.project
        index, _page, _count = self.editor._page(page_id)
        changed, kept, missed, same = [], 0, 0, 0
        with project.transaction():
            if project.active_version(page_id) != version:
                raise ValueError("这一页在看原文方向时被修改了，请重新开始。")
            targets = {}
            for bubble in project.bubbles(page_id):
                if bubble.writing_manual or bubble.gen_mode == "generated" or caption_path(bubble) is not None:
                    kept += 1
                elif bubble.id not in directions:
                    missed += 1
                elif directions[bubble.id] == bubble.writing:
                    same += 1
                else:
                    targets[bubble.id] = directions[bubble.id]
                    changed.append({"pageId": page_id, "bubbleId": bubble.id, "writing": bubble.writing,
                                    "to": directions[bubble.id]})
            for writing in WRITINGS:
                project.set_writing([i for i, w in targets.items() if w == writing], writing)
        return {"pageId": page_id, "page": index, "changed": changed, "kept": kept, "missed": missed, "same": same}

    def restore_writing(self, rows: list[dict]) -> dict:
        """Put these regions back the way they ran; ones deleted or set by hand since are left alone."""
        pages, by_writing = set(), {}
        with self.project.transaction():
            for row in rows:
                if row["writing"] not in WRITINGS:
                    raise ValueError("排版方向只能是横排或竖排。")
                try:
                    bubble = self.editor._bubble(row["pageId"], row["bubbleId"])
                except (LookupError, ValueError):
                    continue
                if not bubble.writing_manual and bubble.gen_mode != "generated":
                    by_writing.setdefault(row["writing"], []).append(bubble.id)
                    pages.add(row["pageId"])
            restored = sum(len(self.project.set_writing(ids, writing)) for writing, ids in by_writing.items())
        return {"restored": restored, "pages": sorted(pages)}

    # -- 拟声词图层

    @staticmethod
    def fonts() -> list[dict]:
        available = register_fonts()
        seen, out = set(), []
        for language, choices in FONT_MENU.items():
            for label, family in choices:
                if family in available and family not in seen:
                    seen.add(family)
                    out.append({"family": family, "label": f"{language} · {label}"})
        return out

    def effects(self, page_id: int) -> dict:
        project = self.project
        self.editor._page(page_id)
        with project.transaction():
            version = project.active_version(page_id)
            effects = project.sound_effects(page_id)
            visible = project.sound_effect_layer_visible(page_id)
        return {"pageId": page_id, "version": version, "visible": visible,
                "effects": [_effect(e) for e in effects], "fonts": self.fonts()}

    def effect_preview(self, page_id: int, drafts: list[dict]) -> dict:
        """SoundEffectControls.preview: the layer as it would be with this draft in it."""
        project = self.project
        with project.transaction():
            version = project.active_version(page_id)
            visible = project.sound_effect_layer_visible(page_id)
        shown = []
        if visible:
            for raw in drafts:
                effect = SoundEffect(int(raw.get("id") or 0), page_id, version, **_effect_fields(raw))
                if effect.visible and effect.text.strip():
                    shown.append(effect)
        return {"layer": self.editor.effects_layer(page_id, self.editor.image(page_id), shown)}

    def set_layer(self, page_id: int, visible: bool, version: int) -> str:
        self.project.set_sound_effect_layer_visible(page_id, visible, expected_version=version)
        return "拟声词图层已显示。" if visible else "拟声词图层已隐藏，导出时也不包含。"

    def _effect_now(self, page_id: int, effect_id: int, base: dict) -> SoundEffect:
        effect = next((e for e in self.project.sound_effects(page_id) if e.id == effect_id), None)
        if effect is None or _effect(effect) != base:
            raise ValueError(EFFECT_STALE)
        return effect

    def add_effect(self, page_id: int, draft: dict, version: int) -> str:
        fields = _effect_fields(draft)
        if not str(fields.get("text", "")).strip():
            raise ValueError("请填写拟声词文字。")
        geometry = [fields.pop(name) for name in ("x", "y", "width", "height")]
        self.project.add_sound_effect(page_id, *geometry, expected_version=version, **fields)
        return "拟声词图层已保存"

    def update_effect(self, page_id: int, effect_id: int, base: dict, change: dict) -> str:
        project = self.project
        with project.transaction():
            effect = self._effect_now(page_id, effect_id, base)
            replacement = replace(effect, **_effect_fields(change))
            if "text" in change and not replacement.text.strip():
                raise ValueError("请填写拟声词文字。")
            project.update_sound_effect(effect, replacement)
        return "拟声词图层已保存"

    def delete_effect(self, page_id: int, effect_id: int, base: dict) -> str:
        project = self.project
        with project.transaction():
            project.delete_sound_effect(self._effect_now(page_id, effect_id, base))
        return "拟声词图层已保存"

