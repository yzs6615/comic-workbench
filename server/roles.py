"""Roles and chapter notes of the open chapter, as the desktop dialogs do them.

* 看图校对说话人与听话人 (role_dialog.RoleDialog): the page with numbered dialogue, reader's
  person marks, the model's suggestions (vision API or a WorkBuddy reply), then confirm_roles
  and the retranslation of the lines it queued (role_changes).
* 角色与字体建议 (translation_advice_dialog): what the model said of one line, adopted by choice.
* 章节资料与人物关系 (translation_notes_dialog.ChapterNotesDialog).

The reviewer's drafts stay in the page; the server keeps what the dialog kept: the request
(its numbered page, prompt and dialogue snapshot), the marks and the model's answers.
"""
from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass, field, replace

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter

from font_catalog import resolve_model_font
from lettering_fonts import qt_family, register_fonts
from role_changes import confirm_roles, pending_roles
from role_vision import build_role_request, parse_roles, request_roles
from translation_advice_dialog import STYLE_NAMES, _font_choices
from translation_notes_dialog import language_name
from translation_provider import ModelConfig, validate_config

from .review import fingerprint
from .translate import language_value

NO_LINES = "请先圈选或识别本页的对白。"
CHANGED_DURING = "判断期间页图、人物或对白已有变化，请重新打开校对。"
PAGE_CHANGED = "页面对白已经变化，请重新打开校对。"
CLOSED = "角色校对已关闭，请重新打开。"
ADVICE_STALE = "对白或建议已发生变化，请刷新后重新核对。"
LEVELS = {"high": "较确定", "low": "需人工判断", "unknown": "未知"}


def _png_size(data: bytes) -> tuple[int, int]:
    return struct.unpack(">II", data[16:24])


def _choice(role) -> dict:
    return {"name": role.name, "confidence": role.confidence, "level": LEVELS[role.confidence],
            "evidence": role.evidence}


@dataclass
class Room:
    path: str
    page_id: int
    page_no: int
    pages: int
    request: object
    anchors: list = field(default_factory=list)
    answers: dict = field(default_factory=dict)
    token: int = 0
    asking: bool = False


class Roles:
    def __init__(self, host, editor):
        self.host = host
        self.editor = editor
        self._room: Room | None = None
        self._token = 0
        # role_model_config: what was last sent with, for the window's life (the key is never shown).
        self.config: ModelConfig | None = None

    # -- access (core thread)

    @property
    def project(self):
        return self.editor.project

    def _current(self) -> Room:
        room = self._room
        session = self.host.session
        if room is None or session is None or str(session.project.path) != room.path:
            self._room = None
            raise LookupError(CLOSED)
        return room

    def close(self):
        if self._room is not None:
            self._room.token = -1  # a model answer still on its way is dropped
        self._room = None

    # -- 看图校对说话人与听话人

    def open(self, page_id: int) -> dict:
        index, _page, total = self.editor._page(page_id)
        if not self.project.bubbles(page_id):
            raise ValueError(NO_LINES)
        request = build_role_request(self.project, page_id)
        self.close()
        self._room = Room(str(self.project.path), page_id, index, total, request)
        return self.view()

    def view(self) -> dict:
        room = self._current()
        request = room.request
        width, height = _png_size(request.image_png)
        return {
            "pageId": room.page_id, "pageNo": room.page_no, "pages": room.pages,
            "image": {"key": hashlib.sha1(request.image_png).hexdigest()[:16], "width": width, "height": height},
            "size": [request.width, request.height],
            "bubbles": [{"id": b.id, "order": order, "source": b.source, "translation": b.translation,
                         "speaker": b.speaker, "listener": b.listener,
                         "points": [[x, y] for x, y in b.points]}
                        for order, b in enumerate(request.bubbles, 1)],
            "names": list(request.names),
            "anchors": [{"name": name, "x": x, "y": y} for name, x, y in room.anchors],
            "answers": {str(ident): {"speaker": _choice(s.speaker), "listener": _choice(s.listener),
                                     "offscreen": s.offscreen}
                        for ident, s in room.answers.items()},
            "asking": room.asking,
            "service": self.service(),
            "folder": str(self.project.path.parent),
        }

    def service(self) -> dict:
        """The vision service to suggest: the one last used here, else the translation settings."""
        from .translate import _settings
        if self.config is not None:
            return {"endpoint": self.config.base_url, "model": self.config.model, "hasKey": bool(self.config.api_key)}
        s = _settings()
        endpoint = str(s.value("endpoint", "") or "")
        return {"endpoint": endpoint, "model": str(s.value("model", "") or ""), "hasKey": False}

    def image(self) -> bytes:
        return self._current().request.image_png

    def save_image(self, path: str) -> dict:
        """WorkBuddyRoleExchange.save_image: the numbered page as a PNG to attach by hand."""
        from pathlib import Path
        target = Path(path)
        if target.suffix.lower() != ".png":
            target = target.with_name(target.name + ".png")
        target.write_bytes(self._current().request.image_png)
        return {"path": str(target), "message": "编号页图已保存。"}

    def prompt(self) -> dict:
        return {"prompt": self._current().request.prompt}

    def set_anchors(self, anchors: list[dict]) -> dict:
        """set_anchors: the marks are sent with the next look; earlier suggestions are dropped."""
        room = self._current()
        if room.asking:
            raise RuntimeError("视觉模型正在判断，完成后再改人物标记。")
        marks = [(str(a.get("name", "")).strip(), a.get("x"), a.get("y")) for a in anchors]
        request = build_role_request(self.project, room.page_id, anchors=marks)
        if tuple(request.bubbles) != tuple(room.request.bubbles):
            raise ValueError(PAGE_CHANGED)
        room.anchors, room.request, room.answers = marks, request, {}
        return {**self.view(), "message": "人物标记已更新，下次看图时一起发送。"}

    def _fresh(self, room: Room):
        latest = build_role_request(self.project, room.page_id, anchors=room.anchors)
        if (latest.prompt != room.request.prompt or latest.image_png != room.request.image_png
                or latest.bubbles != room.request.bubbles):
            room.answers = {}
            raise ValueError(CHANGED_DURING)

    def reply(self, text: str) -> dict:
        """WorkBuddyRoleExchange.validate_reply, then receive()."""
        room = self._current()
        answers = parse_roles(text, room.request)
        self._fresh(room)
        room.answers = answers
        return {**self.view(), "message": "建议已到。请分别核对说话人、听话人；可以保留原标注或手动选择。"}

    def ask(self, endpoint: str, model: str, key: str):
        """run_api: check the service, then hand back what the worker thread sends."""
        room = self._current()
        if room.asking:
            raise RuntimeError("视觉模型正在判断。")
        if not key and self.config is not None and self.config.base_url == endpoint.strip():
            key = self.config.api_key
        config = ModelConfig(endpoint.strip(), model.strip(), key.strip())
        validate_config(config)
        self.config = config
        self._token += 1
        room.token, room.asking = self._token, True
        return room.token, config, room.request

    def answered(self, token: int, answers, error: str) -> dict:
        """receive(): drop an answer for a room since closed or reopened; check the page is unchanged."""
        room = self._room
        if room is None or room.token != token:
            return {"dropped": True}
        room.asking = False
        if error:
            return {**self.view(), "error": error}
        try:
            self._fresh(room)
        except ValueError as exc:
            return {**self.view(), "error": str(exc)}
        room.answers = answers
        return {**self.view(), "message": "建议已到。请分别核对说话人、听话人；可以保留原标注或手动选择。"}

    def confirm(self, choices: dict) -> dict:
        """apply_changes → confirm_roles, then the lines it queued for retranslation."""
        room = self._current()
        try:
            picked = {int(k): (str(v[0]), str(v[1])) for k, v in choices.items()}
        except (TypeError, ValueError, IndexError):
            raise ValueError("请分别确认该句的说话人与听话人。") from None
        changed = confirm_roles(self.project, room.request.bubbles, picked)
        ids = {b.id for b in changed}
        affected = [b for b in pending_roles(self.project, room.page_id) if b.id in ids]
        self.close()
        return {"pageId": room.page_id, "changed": len(changed), "affected": [b.id for b in affected],
                "language": next((b.translation_language for b in affected if b.translation_language), ""),
                "message": f"已更新 {len(changed)} 处角色，{len(affected)} 处可重译。"}

    def pending(self, page_id: int) -> dict:
        """retry_role_translations: the lines of this page still waiting since their roles changed."""
        self.editor._page(page_id)
        affected = pending_roles(self.project, page_id)
        return {"affected": [b.id for b in affected],
                "language": next((b.translation_language for b in affected if b.translation_language), ""),
                "message": "" if affected else "本页没有因角色变更而等待重译的对白。"}

    # -- 角色与字体建议

    def _advised(self, page_id: int, bubble_id: int):
        bubble = self.editor._bubble(page_id, bubble_id)
        advice = self.project.get_translation_advice(bubble)
        if not advice:
            raise LookupError("这句当前没有对应的角色与字体建议。")
        return bubble, advice

    def advice(self, page_id: int, bubble_id: int) -> dict:
        """TranslationAdviceDialog.__init__, row by row."""
        bubble, advice = self._advised(page_id, bubble_id)
        rows = []
        for key, label in (("speaker", "说话人"), ("listener", "听话人")):
            current, proposed = getattr(bubble, key), advice[key]
            value = proposed or "无法判断"
            if current.strip():
                value += "（已标注）" if current == proposed else f"（当前标注为 {current}）"
            rows.append({"label": label, "value": value})
        lettering = advice["lettering"]
        bold = lettering["weight"] == "bold"
        percent = lettering["size_percent"]
        pixels = max(1, min(1000, (advice["base_font_size"] * percent + 50) // 100))
        rows.append({"label": "语气", "value": lettering["tone"]})
        rows.append({"label": "字体风格", "value": STYLE_NAMES[lettering["style"]]})
        choices = _font_choices(bubble, lettering["style"])
        proposed_family = lettering.get("family")
        if proposed_family:
            rows.append({"label": "模型所选字体", "value": proposed_family})
            rows.append({"label": "选字理由", "value": lettering["font_reason"]})
            rows.append({"label": "画布当前字体", "value": bubble.font_family})
            usable = resolve_model_font(replace(bubble, font_bold=bold), proposed_family)
            if not usable:
                rows.append({"label": "字形核验", "value": "所选字体缺少本句正文用字，或字体文件不可用；画布保留当前字体。",
                             "warn": True})
                choices = [item for item in choices if item != proposed_family]
            if bubble.font_source == "manual":
                rows.append({"label": "人工排字", "value": "画布保留了已手选的排字；可在下方试排并重新确认。"})
            preferred = [bubble.font_family] if not usable or bubble.font_source == "manual" else []
            if usable:
                preferred.append(usable)
            choices = list(dict.fromkeys([*preferred, *choices]))
        return {
            "id": bubble.id, "base": fingerprint(bubble), "translation": bubble.translation, "rows": rows,
            "families": choices, "bold": bold, "pixels": pixels,
            "weight": "粗体" if bold else "常规",
            "size": f'{pixels} 像素（翻译时字号 {advice["base_font_size"]} 像素的 {percent}%）',
            "rolesEnabled": any(advice[key] and not getattr(bubble, key).strip() for key in ("speaker", "listener")),
        }

    def advice_sample(self, page_id: int, bubble_id: int, family: str, bold: bool) -> bytes:
        """The dialog's preview: the line set in the chosen face at 22 px."""
        bubble = self.editor._bubble(page_id, bubble_id)
        register_fonts()
        font = QFont(qt_family(family))
        font.setBold(bold)
        font.setPixelSize(22)
        text = bubble.translation.strip() or "　"
        metrics = QFontMetricsF(font)
        width = 520
        bounds = metrics.boundingRect(QRectF(0, 0, width, 4000),
                                      int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft), text)
        scale = 2  # sharp on high-density screens
        image = QImage(int(width * scale), int((bounds.height() + 6) * scale), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            painter.scale(scale, scale)
            painter.setFont(font)
            painter.setPen(QColor("#1d1a16"))
            painter.drawText(QRectF(0, 3, width, bounds.height() + 3),
                             int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft), text)
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        return bytes(data)

    def apply_advice(self, page_id: int, bubble_id: int, body: dict) -> str:
        """edited_bubble + apply_translation_advice, while both the line and the suggestion are current."""
        bubble, advice = self._advised(page_id, bubble_id)
        if fingerprint(bubble) != body.get("base"):
            raise ValueError(ADVICE_STALE)
        changes = {}
        if body.get("roles"):
            for key in ("speaker", "listener"):
                if not getattr(bubble, key).strip() and advice[key]:
                    changes[key] = advice[key]
        if body.get("lettering"):
            family = str(body.get("family") or "").strip()
            if family not in self.advice(page_id, bubble_id)["families"]:
                raise ValueError("请从列表中选择试排字体。")
            bold = advice["lettering"]["weight"] == "bold"
            pixels = max(1, min(1000, (advice["base_font_size"] * advice["lettering"]["size_percent"] + 50) // 100))
            changes.update(font_family=family, font_size=pixels, font_bold=bold, font_source="manual",
                           font_base_size=None)
        if not changes:
            raise ValueError("请先勾选要采纳的建议。")
        self.project.apply_translation_advice(bubble, replace(bubble, **changes), advice)
        return "已采纳所选建议。"

    # -- 章节资料与人物关系

    def notes(self) -> dict:
        from translation_notes_dialog import _LANGUAGES
        values = self.project.translation_metadata()
        return {"values": values, "language": language_name(values["reference_language"]),
                "languages": [{"label": label, "value": tag} for label, tag in _LANGUAGES]}

    def save_notes(self, values: dict, base: dict) -> dict:
        """ChapterNotesDialog.accept: the glossary needs its renderings; a change elsewhere wins."""
        if not isinstance(values, dict):
            raise ValueError("章节资料应为一组字段。")
        values = {**values, "reference_language": language_value(str(values.get("reference_language") or ""))}
        for row in values.get("glossary") or []:
            if isinstance(row, dict) and any(str(v).strip() for v in row.values()) and not str(row.get("target", "")).strip():
                raise ValueError(f"请填写术语「{str(row.get('source', '')).strip()}」的约定译法。")
        project = self.project
        with project.transaction():
            current = project.translation_metadata()
            if current != base:
                raise ValueError("章节资料已在其他窗口修改，请取消后重新打开。")
            from storage import _metadata
            cleaned = _metadata(values)
            if cleaned != current:
                project.save_translation_metadata(cleaned)
        return {**self.notes(), "message": "本章资料已保存。"}
