"""Translate dialogue: the desktop window's TranslationDialog, WorkBuddyExchange and open_translation.

Everything the dialog decided — what to translate, how, where it goes, what is missing — is worked
out here with the same modules and the same words (``translation_dialog``, ``translation_jobs``,
``workbuddy_exchange``), so the page only draws the answer. Service keys never reach the page: a
key typed once is kept for this session (and sealed on this computer when asked), and the page is
only told whether one is on hand for the address it shows.

The run itself is the desktop ``FileJob``: a thread of its own with its own connection to the
project, so the canvas stays live while a model answers. Each batch is saved as it lands
(``run_translation``); progress goes out as server-sent events, and 停止 takes effect before the
next batch. Edits wait until the run ends, as the desktop window greyed itself out.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from time import perf_counter

from PySide6 import QtCore

import secret_store
from . import model_catalog
from .editor import adopt_source_checks
from .runs import may_stop
from .prefs import Preferences
from gen_provider import ImageConfig, build_ink_prompt, validate_image_config
from generative_jobs import plan_ink, run_ink
from storage import Project
from translation_dialog import DESCRIPTIONS, _check_service
from role_changes import pending_roles, plan_role_translation
from translation_jobs import SCOPES, TIERS, plan_translation, run_translation
from translation_notes_dialog import _LANGUAGES, language_name
from translation_context import build_requests
from translation_pictures import region_pictures
from translation_provider import ModelConfig, ModelError, decode_model_reply, validate_config
from workbuddy_exchange import render_prompt

GENERATIVE = "生成式嵌字（需图像服务）"
TIER_LABELS = {**TIERS, "generative": GENERATIVE}
TIER_CARDS = [  # the plan-picker: name, what it costs in context, what it is for
    {"key": "quick", "name": "快翻", "note": "前后各一句"},
    {"key": "standard", "name": "标准", "note": "整页对白"},
    {"key": "fine", "name": "精翻", "note": "整章与人物"},
    {"key": "generative", "name": "生成式嵌字", "note": "需图像服务"},
]
FIELD_NAMES = {"endpoint": "服务地址", "model": "模型", "key": "API 密钥",
               "imageEndpoint": "图像服务地址", "imageModel": "图像模型", "imageKey": "图像服务密钥"}
DEFAULT_ENDPOINT = "http://127.0.0.1:11434/v1"
MISSING_HINT = "\n若有漏字，先返回画布。按 N 框出漏掉的对白，再填原文。"
STOPPED = "已停止翻译。已完成的批次已保存，其余对白保持原样。"
KEEP_PLANS = 8
KEEP_EXCHANGES = 4


def _settings():
    # Looked up on every call so the isolated test runner's QSettings patch applies.
    return QtCore.QSettings("ComicWorkbench", "Translation")


def language_value(text: str) -> str:
    """translation_notes_dialog.language_value without a combo box: a label or a tag → the tag."""
    text = (text or "").strip()
    for label, tag in _LANGUAGES:
        if text.casefold() in (label.casefold(), tag.casefold()):
            return tag
    return text


class _Stop(Exception):
    pass


CHANGED_PLAN = "要发送的内容在确认之后又变了（别处改了对白、框或页面）。已按现在的内容重新整理，请看过后再发送。"


class PlanChanged(RuntimeError):
    """What a plan would send is no longer what it was planned (and previewed) with (HTTP 412)."""


INK_PENDING = "补齐译文后，将按该句译文、实际字体与角色上下文构造图像提示。"


def _ink_prompt(project, bubble, metadata, language: str) -> str:
    """The image prompt for lettering this balloon, as run_ink would ask it now."""
    return (build_ink_prompt(bubble, metadata, project.get_translation_advice(bubble), target_language=language)
            if bubble.translation.strip() else INK_PENDING)


def _ink_seen(project, ink, language: str) -> list:
    """Each balloon to be lettered as the image service would be asked for it now: its prompt (the
    chapter's notes and the line's advice in it) and its reference (outline, page and page image)."""
    if not ink:
        return []
    metadata = project.translation_metadata()
    wanted = {b.id for b in ink}
    current = {}
    for page in project.pages():
        for bubble in project.bubbles(page.id):
            if bubble.id in wanted:
                current[bubble.id] = bubble
    images: dict[int, str] = {}
    seen = []
    for original in ink:
        bubble = current.get(original.id)
        if bubble is None:
            seen.append([original.id, None])
            continue
        if bubble.page_id not in images:
            try:
                images[bubble.page_id] = hashlib.sha1(project.image_bytes(bubble.page_id) or b"").hexdigest()
            except KeyError:
                images[bubble.page_id] = ""
        seen.append([bubble.id, bubble.page_id, bubble.translation,
                     [[float(v) for v in p] for p in (getattr(bubble, "points", None) or [])],
                     images[bubble.page_id], _ink_prompt(project, bubble, metadata, language)])
    return seen


def _contents(project, plan, ink_seen: list, shots: int) -> str:
    """What sending this plan would send, in a few characters: the lines, every batch's words (the
    context read around them included), the pictures (each line's outline and the page image it is
    cut from) and the balloons lettered. Two plans with the same contents send the same; a line given
    its source, or its outline moved, elsewhere since changes them."""
    if plan is None:
        return ""
    images: dict[int, str] = {}

    def image(page_id) -> str:
        if page_id not in images:
            try:
                images[page_id] = hashlib.sha1(project.image_bytes(page_id) or b"").hexdigest()
            except KeyError:
                images[page_id] = ""
        return images[page_id]

    def drawn(bubble) -> list:
        return [bubble.id, bubble.page_id, [list(p) for p in (getattr(bubble, "points", None) or [])],
                image(bubble.page_id)]

    pictured = sorted({i for r in plan.requests for i in r.pictures if i in plan.targets}) if shots else []
    body = [sorted(plan.targets), [[r.ids, r.messages, r.pictures] for r in plan.requests],
            [drawn(plan.targets[i]) for i in pictured],
            ink_seen, shots]
    return hashlib.sha1(json.dumps(body, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:16]


@dataclass
class Planned:
    id: str
    scope: str
    tier: str
    language: str
    channel: str
    page_id: int | None
    selected_id: int | None
    redo: bool
    endpoint: str
    model: str
    image_endpoint: str
    image_model: str
    plan: object
    ink: list
    created: float = field(default_factory=time.time)
    used: float = field(default_factory=time.time)
    exchange: bool = False      # a WorkBuddy exchange has its prompts (batches): kept while in use
    ink_seen: list = field(default_factory=list)   # _ink_seen when planned (previewed)
    open_id: str = ""            # the chapter it was planned in (SessionHost.open_id)
    text_only: bool = False      # 只发文字: no pictures of the page go with the text


@dataclass
class Run:
    token: int
    planned: Planned
    total: int
    open_id: str = ""             # the chapter opening it was started in (a stop names it)
    message: str = "准备翻译…"
    done: int = 0
    calls: int = 0
    cancelled: bool = False
    finished: bool = False
    detail: str = ""
    error: str = ""
    stopped: bool = False
    continue_check: bool = False
    # The batch under way: its size, when it was sent (epoch ms), how many translations have come
    # back so far, and whether the model is still reasoning before it writes any.
    batch_size: int = 0
    batch_started: int = 0
    received: int = 0
    thinking: bool = False
    # The run in lines: how many there are, how many are saved, when it began (epoch ms); the batch
    # under way by number, the page numbers its lines are on, its first page and its line ids.
    lines: int = 0
    lines_done: int = 0
    run_started: int = 0
    batch_index: int = 0
    batches: int = 0
    batch_pages: list = field(default_factory=list)
    batch_page_id: int | None = None
    batch_page_ids: list = field(default_factory=list)
    batch_ids: list = field(default_factory=list)


class Translation:
    def __init__(self, core, host, bus):
        self._core = core
        self._host = host
        self._bus = bus
        self._lock = threading.Lock()
        self._plans: dict[str, Planned] = {}
        self._run: Run | None = None
        self._token = 0
        self._thread: threading.Thread | None = None
        self.session_text: ModelConfig | None = None      # app.py self.model_config
        self.session_image: ImageConfig | None = None     # app.py self.image_config

    # -- what the page shows before anything is sent

    def running(self) -> bool:
        run = self._run
        return run is not None and not run.finished

    def state(self) -> dict:
        run = self._run
        if run is None:
            # No run yet in this service's life: still numbered (0, before any run), so a page can tell
            # this picture from one of a run that has started since.
            return {"running": False, "token": self._token}
        return {"running": not run.finished, "message": run.message, "done": run.done, "total": run.total,
                "scope": run.planned.scope, "tier": run.planned.tier, "detail": run.detail, "error": run.error,
                "stopped": run.stopped, "continueCheck": run.continue_check, "token": run.token,
                "batchSize": run.batch_size, "batchStarted": run.batch_started, "received": run.received,
                "thinking": run.thinking, "lines": run.lines, "linesDone": run.lines_done,
                "runStarted": run.run_started, "batchIndex": run.batch_index, "batches": run.batches,
                "batchPages": run.batch_pages, "batchPageId": run.batch_page_id, "batchPageIds": run.batch_page_ids,
                "batchIds": run.batch_ids}

    def _key(self, kind: str, endpoint: str) -> str:
        """TranslationDialog.load_key: this session's key for the address, else the one sealed here."""
        session = self.session_text if kind == "text" else self.session_image
        if session and session.base_url == endpoint.strip():
            return session.api_key
        return secret_store.unseal(_settings().value(secret_store.slot(kind, endpoint.strip()), ""))

    def settings(self) -> dict:
        s = _settings()
        endpoint = str(s.value("endpoint", DEFAULT_ENDPOINT) or "")
        image_endpoint = str(s.value("image_endpoint", "") or "")
        return {
            "language": str(s.value("language", "zh-Hans") or "zh-Hans"),
            "tier": str(s.value("tier", "quick") or "quick"),
            "channel": str(s.value("channel", "workbuddy") or "workbuddy"),
            "endpoint": endpoint, "model": str(s.value("model", "") or ""),
            "imageEndpoint": image_endpoint, "imageModel": str(s.value("image_model", "") or ""),
            "remember": bool(s.value("remember_keys", True, type=bool)),
            "known": s.contains("channel"), "secure": secret_store.available(),
            "hasKey": bool(self._key("text", endpoint)), "hasImageKey": bool(self._key("image", image_endpoint)),
            "languages": [{"label": label, "value": tag} for label, tag in _LANGUAGES],
            "tiers": [{**card, "label": TIER_LABELS[card["key"]], "description": DESCRIPTIONS[card["key"]]}
                      for card in TIER_CARDS],
            "scopes": [{"key": key, "label": label} for key, label in SCOPES.items()],
            "providers": model_catalog.public(),
        }

    def save_defaults(self, body: dict) -> dict:
        """设置 › 翻译: the language, channel and model service the translation sheet opens with.
        The same QSettings the run saves after sending (start below), so both apps share them."""
        s = _settings()
        endpoint = str(body.get("endpoint") or "").strip()
        if body.get("forgetKey"):
            if endpoint:
                s.remove(secret_store.slot("text", endpoint))
                if self.session_text and self.session_text.base_url == endpoint:
                    self.session_text = None
            return self.settings()
        channel = "api" if body.get("channel") == "api" else "workbuddy"
        model = str(body.get("model") or "").strip()
        key = str(body.get("key") or "").strip()
        remember = bool(body.get("remember", True))
        api = channel == "api"
        if api:  # WorkBuddy shows no service: the one kept for later stays as it was
            validate_config(ModelConfig(endpoint, model, key))
        language = language_value(str(body.get("language") or ""))
        if language:
            s.setValue("language", language)
        s.setValue("channel", channel)
        if not api:
            return self.settings()
        s.setValue("endpoint", endpoint)
        s.setValue("model", model)
        s.setValue("remember_keys", remember)
        if key:
            if remember:
                self._keep_key("text", endpoint, key, True)
            self.session_text = ModelConfig(endpoint, model, key)
        elif not remember and endpoint:
            # Not remembered: the key sealed for this address goes; this session keeps using it.
            sealed = self._key("text", endpoint)
            s.remove(secret_store.slot("text", endpoint))
            if sealed:
                self.session_text = ModelConfig(endpoint, model, sealed)
        return self.settings()

    def text_key(self, endpoint: str, typed: str = "") -> str:
        """The key to use for this text service: the one typed now, else the one on hand for the address."""
        return typed.strip() or self._key("text", endpoint or "")

    def key_state(self, endpoint: str, image_endpoint: str) -> dict:
        return {"hasKey": bool(self._key("text", endpoint or "")),
                "hasImageKey": bool(self._key("image", image_endpoint or ""))}

    def plan(self, body: dict) -> dict:
        """TranslationDialog.refresh + update_delivery + describe + ready, in one answer."""
        self._host._check_thread()
        session = self._host.session
        if session is None:
            raise LookupError("还没有打开工程。")
        project = session.project
        roles = body.get("scope") == "roles"  # TranslationDialog(affected=…): 重译角色变更的对白
        tier = body.get("tier") if body.get("tier") in TIER_LABELS else "quick"
        if roles and tier == "generative":
            tier = "fine"
        gen = tier == "generative"
        scope = "roles" if roles else (body.get("scope") if body.get("scope") in SCOPES else "chapter")
        selected_id = body.get("selectedId")
        if scope == "selected" and selected_id is None:
            scope = "page"
        page_id = body.get("pageId")
        channel = "api" if body.get("channel") == "api" else "workbuddy"
        api = channel == "api"
        language = language_value(body.get("language", ""))
        redo = bool(body.get("redo"))
        text_only = bool(body.get("textOnly"))
        endpoint, model = str(body.get("endpoint") or "").strip(), str(body.get("model") or "").strip()
        image_endpoint, image_model = (str(body.get("imageEndpoint") or "").strip(),
                                       str(body.get("imageModel") or "").strip())
        key = str(body.get("key") or "").strip() or self._key("text", endpoint)
        image_key = str(body.get("imageKey") or "").strip() or self._key("image", image_endpoint)

        expect_source = body.get("expectSource")
        plan, ink, count = None, [], ""
        try:
            with project.transaction():
                if expect_source is not None and scope == "selected" and not roles:
                    # The line's source was changed elsewhere after this page saved its own: another
                    # version would be sent without the user seeing it. Nothing is planned.
                    line = next((b for b in project.bubbles(page_id) if b.id == selected_id), None)
                    if line is not None and line.source != expect_source:
                        raise RuntimeError("这句的原文刚在别处被改过，没有重译。请先看一下现在的原文，再重译。")
                if roles:
                    wanted = body.get("ids")
                    affected = [b for b in pending_roles(project, page_id)
                                if not isinstance(wanted, list) or b.id in wanted]
                    plan = plan_role_translation(project, affected, tier, language)
                else:
                    plan = plan_translation(project, scope, page_id, selected_id, "fine" if gen else tier, language,
                                            redo and not gen, replace_other_languages=gen)
                if gen:
                    ink = plan_ink(project, scope, page_id, selected_id, plan, redo)
            if roles:
                ids = "、".join(f"B{i}" for i in plan.targets)
                count = f"将重译 {ids}。" if ids else "当前目标语言没有可重译的对白。"
                if plan.skipped:
                    count += f" 跳过 {plan.skipped} 处；已有其他语种机器稿时，请选择对应的目标语言。"
            elif gen:
                count = (f"待处理 {len(ink)} 个气泡，最多 {len(ink)} 次图像请求。"
                         f"其中 {len(plan.targets)} 处需先精翻（{len(plan.requests)} 批），其余使用已有译文。")
            else:
                count = (f"待翻译 {len(plan.targets)} 句，分 {len(plan.requests)} 批。"
                         f"跳过 {plan.skipped} 句，保留手写和已定稿的译文。")
        except ValueError as exc:
            plan, ink, count = None, [], str(exc)
        need_text = bool(plan and plan.targets)
        if need_text and scope in ("page", "chapter"):
            count += MISSING_HINT
        show_channel = not gen or need_text
        preview = bool(ink) if gen else need_text

        # update_delivery: who receives what, and what is still missing.
        workbuddy = need_text and not api
        # An API run shows the model each batch's lines found outside balloons (run_translation's
        # pictures, at most MAX_PICTURES a batch), 生成式 included; WorkBuddy sends none.
        # 只发文字 sends none at all.
        pictured = bool(plan and api and need_text)
        shots = sum(len(r.pictures) for r in plan.requests) if pictured and not text_only else 0
        ok = "下一步 · 复制提示" if workbuddy else ("发送并生成文字" if gen else "发送并翻译")
        parts, issue, invalid = [], "", None
        if not preview:
            ok = "暂无可处理的对白"
            if not plan:
                parts.append("请先检查目标语言与翻译范围。")
            elif gen:
                parts.append("请更换翻译范围，或在设置里勾选重新生成已有的生成字层。")
            elif not roles:
                parts.append("这个范围没有待译原文。请换个范围，或返回画布补全原文。已有机器译文可在设置里勾选重译。")
        else:
            if workbuddy:
                parts.append("文字翻译无需 API 密钥。下一步把提示复制到 WorkBuddy，再把完整回复粘贴回来。")
            elif need_text:
                host, issue, invalid = _check_service(validate_config, ModelConfig(endpoint, model, key),
                                                      "endpoint", "model", "key")
                if host:
                    extra = f"，另附 {shots} 张气泡外文字的局部截图" if gen and shots else ""
                    parts.append(f"对白和相关资料将发给 {host}{extra}。")
            if gen:
                host, image_issue, field_name = _check_service(
                    validate_image_config, ImageConfig(image_endpoint, image_model, image_key),
                    "imageEndpoint", "imageModel", "imageKey")
                if host:
                    parts.append(f"译文、角色资料和文字参考图将发给 {host}，按气泡收费。")
                elif not issue:
                    issue, invalid = image_issue, field_name
            elif api and not issue:
                parts.append(f"最多另附 {shots} 张气泡外文字（标题、招牌、画面字）周围的局部截图，帮模型看清；"
                             "截图只取文字附近，接近整页的不发送，可在「预览」里逐张查看。服务商可能收费。"
                             if shots else "只发送文字，不发送漫画图片。服务商可能收费。")
        if issue:
            ok = "填写" + FIELD_NAMES[invalid]

        # describe / ready
        summary = [TIER_LABELS[tier], language_name(language) or language]
        if gen:
            summary.append(f"图像模型 {image_model}")
        if not gen or need_text:
            provider = model_catalog.provider_for(endpoint) if api else None
            summary.append("WorkBuddy 桌面对话" if not api
                           else " · ".join(["模型 API", *([provider["name"]] if provider else []), model]))
        if redo and scope not in ("selected", "roles"):
            summary.append("重译已有机器译文")
        ready = True
        if gen and not (image_endpoint and image_model and image_key):
            ready = False
        if (not gen or need_text) and api and not (endpoint and model):
            ready = False

        ink_seen = _ink_seen(project, ink, plan.language) if plan is not None else []
        planned = None
        if plan is not None and preview:
            planned = Planned(uuid.uuid4().hex[:12], scope, tier, plan.language, channel, page_id, selected_id, redo,
                              endpoint, model, image_endpoint, image_model, plan, ink,
                              open_id=self._host.open_id, text_only=text_only, ink_seen=ink_seen)
            with self._lock:
                # Each keystroke in an address field plans anew; keep the latest few, not an hour's worth.
                now = time.time()
                alive = [v for v in self._plans.values() if now - v.used < 3600]
                # The plans of WorkBuddy exchanges under way stay apart from the settings planned
                # as they are typed (one per pause), which would otherwise push them out.
                kept = {v.id for v in [v for v in alive if v.exchange][-KEEP_EXCHANGES:]}
                kept |= {v.id for v in [v for v in alive if not v.exchange][-(KEEP_PLANS - 1):]}
                self._plans = {k: v for k, v in self._plans.items() if k in kept}
                self._plans[planned.id] = planned
        return {
            "planId": planned.id if planned else None, "contents": _contents(project, plan, ink_seen, shots), "scope": scope,
            "count": count,
            "description": DESCRIPTIONS[tier], "summary": " · ".join(summary), "ok": ok,
            "okEnabled": preview, "destination": "".join(parts), "issue": issue, "invalid": invalid,
            "preview": preview, "needText": need_text, "showChannel": show_channel, "showApi": api and show_channel,
            "showImage": gen, "ready": ready, "workbuddy": workbuddy,
            "redoLabel": "重新生成已有的生成字层" if gen else "重新翻译范围内已有的机器译文",
            "batches": len(plan.requests) if plan else 0, "targets": len(plan.targets) if plan else 0,
            "hasKey": bool(key), "hasImageKey": bool(image_key), "pictures": shots,
            # Whether this plan could send pictures at all (the 只发文字 switch shows only then).
            "canPicture": bool(pictured and plan and any(r.pictures for r in plan.requests)),
            "textOnly": text_only,
        }

    def _planned(self, plan_id: str, *, exchange: bool = False) -> Planned:
        with self._lock:
            planned = self._plans.get(plan_id)
            if planned is not None:
                # Used: kept as the most recent, and a WorkBuddy exchange holds on to its plan while
                # other windows plan their settings (KEEP_EXCHANGES).
                planned.used = time.time()
                planned.exchange = planned.exchange or exchange
                self._plans[plan_id] = self._plans.pop(plan_id)
        # A plan belongs to the chapter it was made in: another chapter, even one with the same line
        # ids and text, never receives its translations.
        if planned is None or planned.open_id != self._host.open_id:
            raise LookupError("翻译设置已过期，请重新打开翻译。")
        return planned

    def forget(self):
        """The chapter is closing: its plans go with it."""
        with self._lock:
            self._plans.clear()

    def _changed_since(self, planned: Planned) -> bool:
        """Whether what this plan would send is no longer what it was planned with: a batch's words
        (the context round its lines included), or, when pictures go with them, where a pictured
        line is drawn or which picture of its page is current."""
        plan = planned.plan
        project = self._host.session.project
        pictured = planned.channel == "api" and not planned.text_only
        try:
            with project.transaction():
                metadata = project.translation_metadata()
                for request in plan.requests:
                    current = build_requests(project, metadata, request.ids, plan.tier, plan.language,
                                             confirmed_roles=plan.scope == "roles")
                    if current != [request] or (pictured and current[0].outlines != request.outlines):
                        return True
                # 生成式嵌字: each image prompt (the chapter's notes in it) and reference as previewed.
                if planned.ink and _ink_seen(project, planned.ink, plan.language) != planned.ink_seen:
                    return True
        except ValueError:
            return True
        return False

    def preview(self, plan_id: str) -> list[dict]:
        """TranslationDialog.preview: every batch's text as it would be sent."""
        self._host._check_thread()
        planned = self._planned(plan_id)
        # Shown only as planned: a plan another window has changed under it is planned again first,
        # so what is looked over is what the send is checked against.
        if self._changed_since(planned):
            raise PlanChanged(CHANGED_PLAN)
        plan = planned.plan
        items = []
        send_pictures = planned.channel == "api" and not planned.text_only
        project = self._host.session.project if send_pictures else None
        for i, req in enumerate(plan.requests, 1):
            content = (render_prompt(req.messages) if planned.channel == "workbuddy"
                       else "\n\n".join(m["content"] for m in req.messages))
            item = {"label": f"文字翻译 · 第 {i} 批 · {len(req.ids)} 处对白", "content": content}
            if project is not None and req.pictures:
                # Exactly the pictures run_translation will attach (region_pictures), so what is
                # shown here is what leaves; a region too large to crop round is left out of both.
                shown = region_pictures(project, req.pictures)
                item["pictures"] = [{"id": ident, "data": data} for ident, data in shown]
                item["withheld"] = len(req.pictures) - len(shown)
            items.append(item)
        if planned.ink:
            project = self._host.session.project
            metadata = project.translation_metadata()
            for bubble in planned.ink:
                content = _ink_prompt(project, bubble, metadata, plan.language)
                items.append({"label": f"图像生成 · 对白 {bubble.id}", "content": content})
        return items

    def batches(self, plan_id: str) -> dict:
        """WorkBuddyExchange: the prompt of each batch."""
        planned = self._planned(plan_id, exchange=True)
        plan = planned.plan
        return {"tier": TIERS[plan.tier], "language": language_name(plan.language) or plan.language,
                "batches": [{"label": f"第 {i} / {len(plan.requests)} 批 · {len(req.ids)} 处对白",
                             "prompt": render_prompt(req.messages), "count": len(req.ids)}
                            for i, req in enumerate(plan.requests, 1)]}

    def check_reply(self, plan_id: str, index: int, text: str) -> dict:
        """WorkBuddyExchange.check_reply for one batch."""
        planned = self._planned(plan_id, exchange=True)
        requests = planned.plan.requests
        if not 0 <= index < len(requests):
            raise ValueError("没有这一批。")
        if not (text or "").strip():
            return {"ok": False, "error": ""}
        try:
            decode_model_reply(text, requests[index].ids, language=planned.plan.language)
        except ModelError as exc:
            return {"ok": False, "error": f"{exc} 请核对批次，重新复制完整回复。"}
        return {"ok": True, "error": ""}

    # -- sending

    def _keep_key(self, kind: str, endpoint: str, key: str, remember: bool):
        s = _settings()
        name = secret_store.slot(kind, endpoint)
        sealed = secret_store.seal(key) if remember and key else None
        if sealed:
            s.setValue(name, sealed)
        else:
            s.remove(name)

    def start(self, body: dict) -> dict:
        """TranslationDialog.submit, then open_translation: save the settings and start the run."""
        self._host._check_thread()
        session = self._host.session
        if session is None:
            raise LookupError("还没有打开工程。")
        if self.running():
            raise RuntimeError("翻译仍在进行，请等待它完成或先停止。")
        planned = self._planned(str(body.get("planId") or ""))
        plan = planned.plan
        # What was confirmed is what leaves: changed since (another window moved a pictured line's
        # outline, changed its words or its page), nothing is started.
        if self._changed_since(planned):
            raise PlanChanged(CHANGED_PLAN)
        s = _settings()
        config = None
        image_config = None
        remember = bool(body.get("remember", True))
        if planned.tier == "generative":
            image_key = str(body.get("imageKey") or "").strip() or self._key("image", planned.image_endpoint)
            image_config = ImageConfig(planned.image_endpoint, planned.image_model, image_key)
            validate_image_config(image_config)
            s.setValue("image_endpoint", image_config.base_url)
            s.setValue("image_model", image_config.model)
            self._keep_key("image", image_config.base_url, image_config.api_key, remember)
            s.setValue("remember_keys", remember)
        replies = None
        if plan.targets and planned.channel == "api":
            key = str(body.get("key") or "").strip() or self._key("text", planned.endpoint)
            config = ModelConfig(planned.endpoint, planned.model, key)
            validate_config(config)
            s.setValue("endpoint", config.base_url)
            s.setValue("model", config.model)
            self._keep_key("text", config.base_url, config.api_key, remember)
            s.setValue("remember_keys", remember)
        elif plan.targets:
            texts = body.get("replies") or []
            if len(texts) != len(plan.requests):
                raise ValueError("还有批次没有粘贴回复。")
            replies = {}
            for request, text in zip(plan.requests, texts):
                try:
                    replies[request.ids[0]] = decode_model_reply(text, request.ids, language=plan.language)
                except ModelError as exc:
                    raise ValueError(f"{exc} 请核对批次，重新复制完整回复。") from None
            config = ModelConfig("", "WorkBuddy 桌面")
        s.setValue("channel", planned.channel)
        if planned.scope != "roles":  # a retranslation of changed roles keeps the remembered tier and language
            s.setValue("tier", planned.tier)
            s.setValue("language", plan.language)
        if config is not None and planned.channel == "api":
            self.session_text = config
        if image_config is not None:
            self.session_image = image_config
        with self._lock:
            self._plans.pop(planned.id, None)
            self._token += 1
            total = len(plan.requests) + len(planned.ink)
            run = Run(self._token, planned, total,
                      message="准备生成式嵌字…" if image_config else "准备翻译…",
                      lines=len(plan.targets), batches=len(plan.requests), run_started=int(time.time() * 1000),
                      open_id=self._host.open_id)
            self._run = run
        path = session.project.path
        self._thread = threading.Thread(target=self._work, args=(run, path, config, image_config, replies),
                                        name="translation", daemon=True)
        self._thread.start()
        self._publish()
        return self.state()

    def stop(self, token=None) -> dict:
        """Only the run the request means: its opening and token (server/runs.py)."""
        run = self._run
        live = run is not None and not run.finished
        if may_stop(self._host, run.open_id if live else None, run.token if live else None, token):
            run.cancelled = True
            run.message = "正在停止，当前批次完成后结束…"
            self._publish()
        return self.state()

    def cancel(self):
        """Closing the project or the window: stop before the next batch, wait briefly."""
        run, thread = self._run, self._thread
        if run is not None and not run.finished:
            run.cancelled = True
        if thread is not None and thread.is_alive():
            thread.join(timeout=10)

    def _publish(self):
        self._bus.publish("translate", self.state())

    # -- the run (FileJob.run + open_translation.perform / finished)

    def _work(self, run: Run, path, config, image_config, replies):
        planned, plan = run.planned, run.planned.plan
        started = perf_counter()
        numbers: dict[int, int] = {}            # page id → its number in the chapter

        def progress(message: str):
            if run.cancelled:
                # Called as the next batch (or bubble) would start: the one before it is saved.
                run.done = min(run.total, run.calls)
                raise _Stop(STOPPED)
            # Each call starts the next batch (or bubble), so everything before it is saved.
            run.calls += 1
            run.message = message
            run.done = min(run.total, run.calls - 1)
            run.batch_size = run.received = 0
            run.thinking = False
            run.batch_started = int(time.time() * 1000)
            requests = plan.requests if plan.targets else []
            if run.calls <= len(requests):
                ids = requests[run.calls - 1].ids
                run.batch_index = run.calls
                run.lines_done = sum(len(r.ids) for r in requests[:run.calls - 1])
                pages = sorted({plan.targets[i].page_id for i in ids}, key=lambda page: numbers.get(page, 0))
                run.batch_pages = [numbers[page] for page in pages if page in numbers]
                run.batch_page_id = pages[0] if pages else None
                run.batch_page_ids = pages
                run.batch_ids = list(ids)
            else:                                   # the generated lettering after the text
                run.lines_done = run.lines
                run.batch_pages, run.batch_page_id, run.batch_page_ids, run.batch_ids = [], None, [], []
            self._bus.publish("translate", {**self.state(), "landed": run.done > 0})

        def heard(batch_size: int, received: int, thinking: bool):
            if (batch_size, received, thinking) != (run.batch_size, run.received, run.thinking):
                run.batch_size, run.received, run.thinking = batch_size, received, thinking
                self._publish()

        record = ink_result = None
        error = ""
        try:
            project = Project.open(path)
            try:
                numbers.update((page.id, number) for number, page in enumerate(project.pages(), 1))
                if plan.targets:
                    record = run_translation(project, plan, config, progress, desktop_replies=replies, started=started,
                                             on_reply=heard, pictures=not planned.text_only)
                    # 全按建议: the doubts this run raised take the suggested reading straight away.
                    if record.get("source_check_count") and Preferences().snapshot()["reviewMode"] == "accept":
                        record["source_check_adopted"] = adopt_source_checks(project)
                        record["source_check_left"] = len(project.source_check_places())
                if planned.ink and (record is None or record["status"] == "success") and not run.cancelled:
                    # Each image goes out only with the prompt previewed (lines translated in this
                    # run excepted: their prompt is made from the translation it brings).
                    ink_result = run_ink(project, planned.ink, plan, image_config, progress,
                                         prompts={row[0]: row[5] for row in planned.ink_seen if row[1] is not None})
            finally:
                project.close()
        except _Stop as exc:
            error = str(exc)
        except Exception as exc:  # reported to the page, never raised into the worker
            error = str(exc) or type(exc).__name__
        # 停止 while the last text batch was finishing: the text is all saved, but the generated
        # lettering after it never began. That is a stop, not a finished run.
        text_ok = record is None or record["status"] == "success"
        ink_skipped = bool(planned.ink) and ink_result is None and run.cancelled and not error and text_ok
        if ink_skipped:
            run.done = len(plan.requests) if plan.targets else 0
        elif not (error or (record and record["error"])):
            run.done = run.total
        elif record:
            # Ended early (refused, failed or stopped): every batch written is counted, including one
            # saved before the next was refused without starting.
            saved = lines = 0
            for request in plan.requests:
                lines += len(request.ids)
                if lines > record["completed_count"]:
                    break
                saved += 1
            run.done = max(run.done, min(run.total, saved))
        if record:
            run.lines_done = record["completed_count"]
        run.batch_ids, run.batch_page_ids = [], []
        detail = ""
        if record:
            detail = (f'已保存 {record["completed_count"]}/{record["target_count"]} 处译文，'
                      f'自动排字 {record["lettered_count"]} 处，跳过翻译 {record["skipped_count"]} 处。')
            if record["manual_font_count"]:
                detail += f' 保留人工排字 {record["manual_font_count"]} 处。'
            if record["uncovered_font_count"]:
                detail += f' 所选字体缺字或不可用 {record["uncovered_font_count"]} 处，可打开建议校对。'
            if record.get("source_check_adopted"):
                detail += f' 模型标出原文疑点 {record["source_check_count"]} 处，已按建议改正 {record["source_check_adopted"]} 处原文。'
                if record.get("source_check_left"):
                    detail += (f' 还有 {record["source_check_left"]} 处建议与现在的原文对不上，'
                               '请在「校对 → 下一处原文疑点」逐条确认。')
            elif record.get("source_check_count"):
                detail += (f' 模型标出原文疑点 {record["source_check_count"]} 处，'
                           '可在「校对 → 下一处原文疑点」逐条确认。')
        if ink_result:
            detail += (f'生成字层 {ink_result["generated"]} 处，本地嵌字 {ink_result["local"]} 处，'
                       f'跳过 {ink_result["skipped"]} 处。')
        elif ink_skipped:
            detail += f'生成字层 {len(planned.ink)} 处未开始。'
        stopped = run.cancelled and (error == STOPPED or (record is not None and record["error"] == STOPPED)
                                     or ink_skipped)
        if stopped:
            error = ""
            detail = f"{STOPPED} {detail}".strip()
        elif record and record["error"]:
            error = record["error"]
        elif ink_result and ink_result["errors"]:
            error = "\n".join(ink_result["errors"])
        run.stopped = stopped
        run.detail = detail
        run.error = error
        # 自动接续 only after a whole chapter ran to its end: never after 停止.
        run.continue_check = bool(record and record["status"] == "success" and planned.scope == "chapter"
                                  and not run.cancelled)
        run.message = detail or error
        run.finished = True
        self._publish()

    def join(self, timeout: float = 30.0) -> bool:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
            return not thread.is_alive()
        return True

    # -- the rest of the 翻译 menu

    def history(self) -> list[dict]:
        """show_history: one row per run, newest first, in the dialog's words."""
        self._host._check_thread()
        session = self._host.session
        if session is None:
            return []
        rows = []
        for run in session.project.translation_runs():
            status = {"success": "完成", "partial": "部分完成", "failed": "失败"}.get(run["status"], run["status"])
            note = ""
            if "lettered_count" in run:
                note = (f'自动排字 {run["lettered_count"]} 处，保留人工字体 {run["manual_font_count"]} 处，'
                        f'字体缺字或不可用 {run["uncovered_font_count"]} 处。')
            rows.append({
                "started": run["created_at"].replace("T", " ")[:19], "tier": TIER_LABELS.get(run["tier"], run["tier"]),
                "model": run["model"], "language": language_name(run["target_language"]) or run["target_language"],
                "saved": f'{run["completed_count"]} / {run["target_count"]}', "requests": run["requests"],
                "seconds": round(run["elapsed_ms"] / 1000, 2) if run.get("elapsed_ms") is not None else None,
                "inputTokens": run["input_tokens"], "outputTokens": run["output_tokens"],
                "result": run.get("error") or status, "status": run["status"], "note": note,
            })
        return rows
