"""FastAPI application: routes over the existing workbench modules, plus the built web UI."""
from __future__ import annotations

import base64
import binascii
import os
import re
import subprocess
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import catalog, editor as editing, imaging, imports, model_catalog, session_host, showcase
from .core import EXPECTED_OPEN, MISSING_OPEN, CoreWorker
from .editor import EditConflict, Editor
from .events import EventBus
from .export import Export
from .reader import Reader
from . import roles as role_room
from .typeset import Typeset
from .prepare import PageTools
from .jobs import Jobs
from .scan import DialogueScan
from .review import Review
from .translate import PlanChanged, Translation
from translation_provider import ModelError
from .prefs import Folders, Preferences
from .security import GuardMiddleware, new_token
from .session_host import SessionHost, StaleOpen

VERSION = "0.2.0-web"
WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"


@dataclass
class AppContext:
    core: CoreWorker
    prefs: Preferences
    folders: Folders
    host: SessionHost
    jobs: Jobs
    token: str
    web_root: Path | None = WEB_DIST
    shell: str = "browser"                       # "pywebview" when the desktop shell hosts the page
    thumbs: imaging.BytesCache = field(default_factory=lambda: imaging.BytesCache(256))
    bus: EventBus = field(default_factory=EventBus)
    editor: Editor | None = None
    scan: DialogueScan | None = None
    translation: Translation | None = None
    review: Review | None = None
    export: Export | None = None
    reader: Reader | None = None
    roles: role_room.Roles | None = None
    typeset: Typeset | None = None
    pages: PageTools | None = None

    def __post_init__(self):
        self.editor = self.editor or Editor(self.host)
        self.review = self.review or Review(self.host, self.editor, self.folders)
        self.export = self.export or Export(self.host, self.editor)
        self.reader = self.reader or Reader(self.host, self.folders)
        self.roles = self.roles or role_room.Roles(self.host, self.editor)
        self.scan = self.scan or DialogueScan(self.core, self.host, self.bus)
        self.translation = self.translation or Translation(self.core, self.host, self.bus)
        self.typeset = self.typeset or Typeset(self.host, self.editor, self.translation)
        self.pages = self.pages or PageTools(self.host, self.editor)
        self.host.running = self.scan.running
        self.host.before_close = self._before_close
        # Work a request made for one chapter is refused once another is open (X-Open-Id).
        self.core.guard = self.host.check_open
        self.editor.scanning = self.scan.running

    def _before_close(self):
        self.roles.close()
        self.pages.close()
        self.scan.cancel()
        self.translation.cancel()
        self.translation.forget()

    @classmethod
    def create(cls, *, folders: Folders | None = None, token: str | None = None,
               web_root: Path | None = WEB_DIST, shell: str = "browser") -> "AppContext":
        core = CoreWorker()
        try:
            folders = folders or core.run(Folders.default)
            return cls(core=core, prefs=Preferences(), folders=folders,
                       host=SessionHost(core, folders), jobs=Jobs(core),
                       token=token or new_token(), web_root=web_root, shell=shell)
        except BaseException:
            core.close()
            raise

    def close(self):
        try:
            self.scan.cancel()
            self.translation.cancel()
            self.bus.close()
            self.core.run(self.reader.close)
            self.core.run(self.host.close)
        finally:
            self.core.close()


# -- request bodies

class PathBody(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


class NewProjectBody(BaseModel):
    path: str | None = Field(default=None, max_length=4096)
    name: str | None = Field(default=None, max_length=200)


class PathsBody(BaseModel):
    paths: list[str]


class ImportBody(PathsBody):
    choice: int | None = None
    chapterChoices: dict[str, int] | None = None
    intoCurrent: bool = False
    after: int | None = None


class PlanBody(PathsBody):
    intoCurrent: bool = False


class PastedItem(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    data: str  # base64


class PastedBody(BaseModel):
    items: list[PastedItem] = Field(min_length=1, max_length=200)
    intoCurrent: bool = False


class PrefsBody(BaseModel):
    theme: str | None = None
    autoContinue: bool | None = None
    autoFind: bool | None = None
    largeText: bool | None = None
    tint: bool | None = None
    foldRoles: bool | None = None
    foldLettering: bool | None = None
    railOpen: bool | None = None
    inspectorOpen: bool | None = None
    reviewMode: str | None = Field(default=None, max_length=20)
    # When the change was made on the page (its clock, in milliseconds): see update_prefs.
    stamp: int | None = None


class EditBody(BaseModel):
    op: str = Field(min_length=1, max_length=40)
    model_config = {"extra": "allow"}


class RenameBody(BaseModel):
    name: str = Field(max_length=200)


class OrderBody(BaseModel):
    ids: list[int]
    current: int | None = None
    label: str = "调整页序"


class ScanBody(BaseModel):
    pages: list[int] | None = None
    mode: str = "find"


class RecognizeBody(BaseModel):
    language: str | None = Field(default=None, max_length=40)


class SizeBefore(BaseModel):
    size: int = Field(ge=1, le=1000)
    base: int | None = Field(default=None, ge=1, le=1000)
    adviceBase: int | None = Field(default=None, ge=1, le=1000)


class SizeRestoreRow(BaseModel):
    pageId: int
    bubbleId: int
    size: int = Field(ge=1, le=1000)
    before: SizeBefore


class SizeRestoreBody(BaseModel):
    rows: list[SizeRestoreRow] = Field(max_length=20000)


class WritingBody(BaseModel):
    writing: Literal["horizontal", "vertical"]


class WritingRow(BaseModel):
    pageId: int
    bubbleId: int
    writing: Literal["horizontal", "vertical"]      # the way it ran before


class WritingRestoreBody(BaseModel):
    rows: list[WritingRow] = Field(max_length=20000)


class ModelListBody(BaseModel):
    endpoint: str = Field(max_length=2048)
    key: str = Field(default="", max_length=4096)


class TranslateDefaultsBody(BaseModel):
    language: str = Field(default="", max_length=60)
    channel: str = Field(default="workbuddy", max_length=20)
    endpoint: str = Field(default="", max_length=2048)
    model: str = Field(default="", max_length=400)
    key: str = Field(default="", max_length=4096)
    remember: bool = True
    forgetKey: bool = False


class TranslatePlanBody(BaseModel):
    scope: str = Field(default="chapter", max_length=20)
    tier: str = Field(default="quick", max_length=20)
    language: str = Field(default="", max_length=60)
    channel: str = Field(default="workbuddy", max_length=20)
    pageId: int | None = None
    selectedId: int | None = None
    redo: bool = False
    endpoint: str = Field(default="", max_length=2048)
    model: str = Field(default="", max_length=400)
    key: str = Field(default="", max_length=4096)
    imageEndpoint: str = Field(default="", max_length=2048)
    imageModel: str = Field(default="", max_length=400)
    imageKey: str = Field(default="", max_length=4096)
    textOnly: bool = False
    # 重译这句: the source the page just saved for the line, which is what the user asked to have
    # translated; planned only if the line still has it (translate.plan).
    expectSource: str | None = Field(default=None, max_length=100_000)


class TranslateStartBody(BaseModel):
    planId: str = Field(min_length=1, max_length=40)
    key: str = Field(default="", max_length=4096)
    imageKey: str = Field(default="", max_length=4096)
    remember: bool = True
    replies: list[str] | None = Field(default=None, max_length=2000)


class ReplyBody(BaseModel):
    index: int = Field(ge=0)
    text: str = Field(default="", max_length=4 * 1024 * 1024)


class DraftBody(BaseModel):
    pageId: int
    bubbleId: int
    text: str = Field(default="", max_length=20000)


class ReviewRuleBody(BaseModel):
    phrase: str = Field(default="", max_length=2000)
    wording: str = Field(default="", max_length=2000)
    byRole: bool = False


class ReviewPairBody(BaseModel):
    reveal: int
    secret: str = Field(default="", max_length=2000)


class ReviewSaveBody(BaseModel):
    id: int
    base: str = Field(max_length=64)
    text: str = Field(default="", max_length=20000)
    partner: int | None = None
    partnerBase: str = Field(default="", max_length=64)
    otherText: str = Field(default="", max_length=20000)
    secret: str = Field(default="", max_length=2000)
    preserveLink: bool = False
    scope: int = Field(default=0, ge=0, le=2)
    phrase: str = Field(default="", max_length=2000)
    wording: str = Field(default="", max_length=2000)
    expectedRule: ReviewRuleBody | None = None
    expectedPair: ReviewPairBody | None = None


class ReviewReloadBody(BaseModel):
    id: int
    partner: int | None = None


class ExportBody(BaseModel):
    extension: str = Field(max_length=8)
    folder: str = Field(default="", max_length=4096)
    direction: str = Field(default="auto", max_length=8)
    replace: bool = False
    # The file agreed to be replaced, as the plan's ``seen`` described it when asking.
    seen: str = Field(default="", max_length=64)


class TitleBody(BaseModel):
    title: str = Field(max_length=200)


class ChapterPathsBody(BaseModel):
    paths: list[str] = Field(max_length=2000)


class MoveBody(BaseModel):
    offset: int = Field(ge=-1000, le=1000)


class ReadBody(BaseModel):
    isRead: bool


class ReaderOpenBody(BaseModel):
    bookId: int
    chapterId: int | None = None
    # When the page asked (its clock, ms): an open asked before the one open now never replaces it.
    sent: float | None = None


class ReaderGoBody(BaseModel):
    chapterId: int


class ReaderProgressBody(BaseModel):
    chapterId: int
    pageId: int
    offset: float = Field(ge=0, le=1)
    mode: str = Field(pattern="^(paged|continuous)$")
    # Counts up with each place sent: one overtaken on the way by a later place is not written.
    seq: int | None = None


class BookmarkBody(BaseModel):
    pageId: int
    offset: float = Field(ge=0, le=1)


class ReaderFields(BaseModel):
    source: str | None = Field(default=None, max_length=20000)
    translation: str | None = Field(default=None, max_length=20000)
    speaker: str | None = Field(default=None, max_length=200)
    listener: str | None = Field(default=None, max_length=200)


class ReaderDraftBody(BaseModel):
    pageId: int
    bubbleId: int
    fields: ReaderFields = Field(default_factory=ReaderFields)


class ReaderSaveBody(ReaderDraftBody):
    base: str = Field(max_length=64)


class RoleOpenBody(BaseModel):
    pageId: int


class RoleMark(BaseModel):
    name: str = Field(max_length=200)
    x: float
    y: float


class RoleMarksBody(BaseModel):
    anchors: list[RoleMark] = Field(max_length=60)


class RoleReplyBody(BaseModel):
    text: str = Field(max_length=200_000)


class RoleAskBody(BaseModel):
    endpoint: str = Field(max_length=2000)
    model: str = Field(max_length=400)
    key: str = Field(default="", max_length=4000)


class RoleConfirmBody(BaseModel):
    choices: dict[str, list[str]]


class AdviceBody(BaseModel):
    base: str = Field(max_length=64)
    roles: bool = False
    lettering: bool = False
    family: str = Field(default="", max_length=200)


class NotesBody(BaseModel):
    values: dict
    base: dict


class VariantDraftBody(BaseModel):
    short: str = Field(default="", max_length=20000)
    manual: bool = False


class VariantBaseBody(BaseModel):
    base: str = Field(max_length=64)


class VariantSaveBody(VariantBaseBody):
    text: str = Field(max_length=20000)
    manual: bool = False


class VariantAdoptBody(VariantSaveBody):
    which: str = Field(pattern="^(full|short)$")


class VariantAskBody(VariantBaseBody):
    endpoint: str = Field(max_length=2000)
    model: str = Field(max_length=400)
    key: str = Field(default="", max_length=4000)


class VariantReplyBody(VariantBaseBody):
    text: str = Field(max_length=200000)
    basis: str = Field(max_length=64)


class EffectDraft(BaseModel):
    id: int | None = None
    text: str | None = Field(default=None, max_length=2000)
    family: str | None = Field(default=None, max_length=200)
    size: int | None = None
    color: str | None = Field(default=None, max_length=16)
    visible: bool | None = None
    x: float | None = None
    y: float | None = None
    width: float | None = None
    height: float | None = None

    def fields(self) -> dict:
        return self.model_dump(exclude_none=True)


class EffectPreviewBody(BaseModel):
    drafts: list[EffectDraft] = Field(max_length=500)


class EffectLayerBody(BaseModel):
    visible: bool
    version: int


class EffectAddBody(BaseModel):
    draft: EffectDraft
    version: int


class EffectChangeBody(BaseModel):
    base: EffectDraft
    change: EffectDraft = Field(default_factory=EffectDraft)


class Margins(BaseModel):
    left: int = Field(0, ge=0)
    top: int = Field(0, ge=0)
    right: int = Field(0, ge=0)
    bottom: int = Field(0, ge=0)


class PrepareBody(BaseModel):
    version: int
    margins: Margins = Field(default_factory=Margins)
    scale: int = Field(1, ge=1, le=2)
    run: str = Field(default="", max_length=64)     # the page's name for this processing (取消 names it)


class StopBody(BaseModel):
    """A stop names the run it means (server/runs.py): a scan's or translation's token, a
    processing's run name."""
    token: int | str | None = None


class VersionBody(BaseModel):
    version: int


class PageOcrBody(BaseModel):
    language: str = Field(min_length=1, max_length=40)


class OcrLine(BaseModel):
    points: list[tuple[float, float]] = Field(min_length=3)
    text: str = Field(max_length=4000)


class PageOcrAddBody(BaseModel):
    version: int
    lines: list[OcrLine] = Field(max_length=500)


class ExportFileBody(BaseModel):
    kind: str = Field(pattern="^(page|effects|book)$")
    path: str = Field(max_length=4096)
    pageId: int | None = None
    # The file there that the user agreed to replace, as /api/export/exists described it.
    seen: str = Field(default="", max_length=64)


_SAFE_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def create_app(ctx: AppContext, *, dev_origins: list[str] | None = None,
               allowed_hosts: set[str] | None = None) -> GuardMiddleware:
    """The guarded ASGI app. Its ``allowed_hosts`` is filled in once the port is bound."""
    app = FastAPI(title="Comic Workbench", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)
    core, host, jobs = ctx.core, ctx.host, ctx.jobs

    @app.exception_handler(EditConflict)
    async def edit_conflict(_request: Request, exc: EditConflict):
        # Both versions go back to the page: what the line holds now, and the typing kept there.
        return JSONResponse({"detail": str(exc), "conflict": exc.theirs}, status_code=409)

    @app.exception_handler(ValueError)
    async def bad_request(_request: Request, exc: ValueError):
        return JSONResponse({"detail": str(exc) or "请求无效。"}, status_code=400)

    @app.exception_handler(LookupError)
    async def not_found(_request: Request, exc: LookupError):
        message = exc.args[0] if exc.args and isinstance(exc.args[0], str) else "找不到请求的内容。"
        return JSONResponse({"detail": message}, status_code=404)

    @app.exception_handler(StaleOpen)
    async def stale_open(_request: Request, exc: StaleOpen):
        return JSONResponse({"detail": str(exc), "stale": True}, status_code=409)

    @app.exception_handler(PlanChanged)
    async def plan_changed(_request: Request, exc: PlanChanged):
        # What was confirmed (previewed) is no longer what would be sent: planned again, then asked.
        return JSONResponse({"detail": str(exc)}, status_code=412)

    @app.exception_handler(RuntimeError)
    async def conflict(_request: Request, exc: RuntimeError):
        return JSONResponse({"detail": str(exc) or "工作台正忙。"}, status_code=409)

    def ensure_idle():
        if jobs.busy():
            raise RuntimeError("另一项任务仍在进行，请等待它完成。")
        if ctx.translation.running():
            raise RuntimeError("正在翻译，请等待它完成或先停止。")

    def ensure_quiet():
        """The desktop window greyed itself out while a translation ran; edits wait for it here."""
        if ctx.translation.running():
            raise RuntimeError("正在翻译，完成或停止后再修改。")

    # -- start-up state

    @app.get("/api/health")
    async def health():
        return {"ok": True, "version": VERSION}

    @app.get("/api/bootstrap")
    async def bootstrap():
        session = await core.call(host.summary)
        return {
            "version": VERSION,
            "shell": ctx.shell,
            "prefs": ctx.prefs.snapshot(),
            "folders": {"projects": str(ctx.folders.projects_home), "library": str(ctx.folders.library)},
            "session": session,
            "fonts": len(core.font_families),
            "modelsAvailable": await run_in_threadpool(session_host.models_available),
        }

    # When each setting was last changed, as the pages stamped it. A change made before one already
    # kept (sent from a page since reloaded, and held up on its way) is not applied over it: the
    # setting keeps the user's last choice whatever order the writes arrive in. Unstamped writes
    # (older pages, tools) apply as they come.
    prefs_stamps: dict[str, int] = {}

    @app.put("/api/prefs")
    async def update_prefs(body: PrefsBody):
        values = body.model_dump(exclude_none=True)
        stamp = values.pop("stamp", None)
        if stamp is not None:
            values = {key: value for key, value in values.items() if stamp >= prefs_stamps.get(key, stamp)}
        saved = ctx.prefs.update(values) if values else ctx.prefs.snapshot()
        if stamp is not None:
            prefs_stamps.update(dict.fromkeys(values, stamp))
        return saved

    # -- start page

    @app.get("/api/recent")
    def recent(limit: int = Query(12, ge=1, le=50)):
        return {"items": catalog.recent_cards(limit)}

    @app.get("/api/shelf")
    def shelf():
        return catalog.shelf(ctx.folders.library)

    @app.get("/api/thumbnail")
    async def project_thumbnail(path: str = Query(min_length=1), w: int = Query(240, ge=48, le=960)):
        found = await run_in_threadpool(catalog.first_page_bytes, path)
        if found is None:
            raise LookupError("这个工程还没有页面。")
        key, data = found
        cached = ctx.thumbs.get((key, w))
        if cached is None:
            cached = ctx.thumbs.put((key, w), await core.call(imaging.thumbnail, data, w))
        return Response(cached, media_type="image/jpeg", headers={"cache-control": "private, max-age=60"})

    @app.get("/api/showcase/{side}.png")
    async def showcase_page(side: str):
        data = await core.call(showcase.page, side)
        return Response(data, media_type="image/png", headers={"cache-control": "private, max-age=3600"})

    # -- opening projects

    @app.post("/api/projects/open")
    async def open_project(body: PathBody):
        ensure_idle()
        return await core.call(host.open_path, body.path)

    @app.post("/api/projects/new")
    async def new_project(body: NewProjectBody):
        ensure_idle()
        if body.path:
            return await core.call(host.create_at, body.path)
        name = _SAFE_NAME.sub("", (body.name or "").strip()).strip(" .") or "未命名漫画"
        return await core.call(host.create_named, name)

    @app.post("/api/projects/practice")
    async def practice():
        ensure_idle()
        return await core.call(host.practice)

    @app.get("/api/session")
    async def session():
        return {"session": await core.call(host.summary)}

    @app.post("/api/session/close")
    async def close_session():
        ensure_idle()
        # A close names the opening it closes: a late one (or another window's) never closes the
        # chapter opened after it. With nothing open there is nothing to name.
        expected = EXPECTED_OPEN.get() or ""

        def work():
            host.check_open(expected, required=host.session is not None)
            host.close()
        await core.call(work)
        return {"session": None}

    @app.get("/api/session/pages/{page_id}/thumbnail")
    async def page_thumbnail(page_id: int, w: int = Query(200, ge=48, le=960)):
        data = await core.call(host.page_thumbnail, page_id, w)
        return Response(data, media_type="image/jpeg", headers={"cache-control": "private, max-age=30"})

    # -- importing

    @app.post("/api/import/plan")
    async def import_plan(body: PlanBody):
        current = None
        if body.intoCurrent:
            summary = await core.call(host.summary)
            current = summary["name"] if summary else None
        return await run_in_threadpool(imports.describe, body.paths, ctx.folders.projects_home, current)

    def after_import(summary: dict) -> dict:
        """app.py imported(): new pages are searched for dialogue when 导入后自动找对白 is on.

        A whole series opens on its first chapter; that chapter's unsearched pages are the ones
        searched, and the notice says the other chapters are searched as each is opened."""
        added = summary.get("added") or []
        series = summary.pop("series", 0)
        auto = ctx.prefs.snapshot()["autoFind"]
        if added and auto and session_host.models_available():
            try:
                started = ctx.scan.start(added)
            except Exception as exc:  # the pages are in; only the automatic search could not start
                summary["notice"] = f"{summary.get('notice', '')}自动找对白未能开始：{exc}"
            else:
                notice = summary.get("notice", "")
                if series > 1:
                    notice += "已开始为第 1 章自动找对白；其余章节打开后再找。"
                elif started.get("queued"):
                    notice += started.get("message", "")
                # The status bar shows the search live (progress, 停止); the notice keeps to the import.
                summary = {**host.summary(), "added": added, "scan": started["scan"], "notice": notice}
        elif series > 1 and auto and not added:
            summary["notice"] = f"{summary.get('notice', '')}第 1 章已找过对白。"
        return summary

    def open_header(request: Request) -> str:
        return request.headers.get("x-open-id", "").strip()[:40]

    def into_current_opening(request: Request, into_current: bool) -> str:
        """Pages added to the open chapter: the request must name that opening (checked again when
        the import runs, in case another chapter is opened in between)."""
        if not into_current:
            return ""
        expect = open_header(request)
        if not expect:
            raise StaleOpen(MISSING_OPEN)
        return expect

    @app.post("/api/import/run")
    async def import_run(body: ImportBody, request: Request):
        ensure_idle()
        expect = into_current_opening(request, body.intoCurrent)
        job = jobs.start("import", "正在导入…", lambda job: after_import(imports.run(
            host, job, body.paths, choice=body.choice, chapter_choices=body.chapterChoices,
            into_current=body.intoCurrent, after=body.after, expect_open=expect)))
        return job.as_dict()

    @app.post("/api/import/pasted")
    async def import_pasted(body: PastedBody, request: Request):
        ensure_idle()
        items = []
        for item in body.items:
            try:
                data = base64.b64decode(item.data, validate=True)
            except (binascii.Error, ValueError):
                raise ValueError(f"无法读取粘贴的图片：{item.name}") from None
            name = _SAFE_NAME.sub("", item.name).strip(" .") or "粘贴.png"
            items.append((name, data))
        expect = into_current_opening(request, body.intoCurrent)
        job = jobs.start("import", "正在导入粘贴的图片…", lambda job: after_import(
            imports.run_pasted(host, job, items, into_current=body.intoCurrent, expect_open=expect)))
        return job.as_dict()

    @app.get("/api/jobs/{job_id}")
    async def job_status(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            raise LookupError("任务不存在或已过期。")
        return job.as_dict()

    # -- the editor: pages, lettering layers and edits

    editor, scan, bus = ctx.editor, ctx.scan, ctx.bus

    def state() -> dict:
        return {"session": host.summary(), "lines": editor.lines(), "undo": editor.undo_state(),
                "scan": scan.state(), "translate": ctx.translation.state(), "clipboard": editor.has_clipboard()}

    def respond(page_id: int | None, *, selected=None, message: str = "", changed: bool = True,
                extra: dict | None = None) -> dict:
        page = None
        if page_id is not None and page_id in {p.id for p in editor.project.pages()}:
            page = editor.page_detail(page_id)
        return {**state(), "page": page, "pageId": page["page"]["id"] if page else None, "selected": selected,
                "message": message, "changed": changed, **(extra or {})}

    @app.get("/api/session/state")
    async def session_state():
        return await core.call(lambda: state() if host.session else {"session": None})

    @app.get("/api/session/pages/{page_id}")
    async def page_detail(page_id: int):
        return await core.call(editor.page_detail, page_id)

    @app.get("/api/session/pages/{page_id}/image")
    async def page_image(page_id: int, v: int | None = Query(None)):
        data, kind = await core.call(editor.image_bytes, page_id, v)
        return Response(data, media_type=kind, headers={"cache-control": "private, max-age=600"})

    @app.get("/api/session/pages/{page_id}/bubbles/{bubble_id}/ink.png")
    async def bubble_ink(page_id: int, bubble_id: int, k: str = Query("", max_length=64)):
        data = await core.call(editor.ink_png, page_id, bubble_id)
        return Response(data, media_type="image/png", headers={"cache-control": "private, max-age=600"})

    @app.get("/api/session/pages/{page_id}/effects.png")
    async def effects_layer(page_id: int, k: str = Query(min_length=1, max_length=64)):
        data = await core.call(editor.effects_png, page_id, k)
        return Response(data, media_type="image/png", headers={"cache-control": "private, max-age=600"})

    @app.post("/api/session/pages/{page_id}/edit")
    async def edit_page(page_id: int, body: EditBody):
        ensure_quiet()
        payload = body.model_dump()

        def work():
            result = editor.mutate(page_id, payload.pop("op"), payload)
            return respond(page_id, selected=result.selected, message=result.message, changed=result.changed,
                           extra=result.extra)
        return await core.call(work)

    @app.post("/api/session/pages/{page_id}/rename")
    async def rename_page(page_id: int, body: RenameBody):
        ensure_quiet()
        return await core.call(lambda: respond(page_id, message=editor.rename_page(page_id, body.name)))

    @app.post("/api/session/pages/{page_id}/delete")
    async def delete_page(page_id: int):
        ensure_quiet()
        def work():
            message, follow = editor.delete_page(page_id)
            return respond(follow, message=message)
        return await core.call(work)

    @app.post("/api/session/pages/order")
    async def order_pages(body: OrderBody):
        ensure_quiet()
        def work():
            message = editor.order_pages(body.ids, body.current, body.label)
            return respond(body.current, message=message, changed=bool(message))
        return await core.call(work)

    @app.post("/api/session/undo")
    async def undo():
        ensure_quiet()
        def work():
            outcome = editor.history(reverse=True)
            return respond(outcome.pop("pageId"), **{k: outcome[k] for k in ("selected", "message", "changed")},
                           extra={"reloadPages": outcome.get("reloadPages", False)})
        return await core.call(work)

    @app.post("/api/session/redo")
    async def redo():
        ensure_quiet()
        def work():
            outcome = editor.history(reverse=False)
            return respond(outcome.pop("pageId"), **{k: outcome[k] for k in ("selected", "message", "changed")},
                           extra={"reloadPages": outcome.get("reloadPages", False)})
        return await core.call(work)

    @app.get("/api/session/names")
    async def role_names():
        return {"names": await core.call(editor.names)}

    @app.get("/api/fonts")
    async def font_list():
        return await core.call(editing.fonts)

    # -- finding dialogue and reading regions

    @app.get("/api/session/scan")
    async def scan_state():
        return scan.state()

    @app.post("/api/session/scan/plan")
    async def scan_plan(body: ScanBody):
        return await core.call(scan.plan, body.pages)

    @app.post("/api/session/scan")
    async def scan_start(body: ScanBody):
        ensure_quiet()
        def work():
            started = scan.start(body.pages, body.mode)
            return {**started, "session": host.summary()}
        return await core.call(work)

    @app.post("/api/session/scan/stop")
    async def scan_stop(body: StopBody):
        return scan.stop(body.token)

    @app.get("/api/ocr/languages")
    async def ocr_languages():
        from ocr_engine import available_languages
        languages = await run_in_threadpool(available_languages)
        return {"languages": [{"tag": tag, "name": name} for tag, name in (languages or {}).items()]}

    @app.post("/api/session/pages/{page_id}/bubbles/{bubble_id}/recognize")
    async def recognize_region(page_id: int, bubble_id: int, body: RecognizeBody):
        """start_ocr(True): the local models when present, else Windows OCR in the chosen language."""
        ensure_quiet()
        def grab():
            bubble = editor._bubble(page_id, bubble_id)
            return editor.project.image_bytes(page_id), list(bubble.points), bubble.source

        data, points, current = await core.call(grab)

        def read():
            if body.language is None:
                from auto_dialogue import image_to_bgr, missing_models, read_region, shared_finder
                if missing_models():
                    raise ValueError("缺少本地识别模型，请选择 Windows 文字识别的原文语言。")
                return read_region(shared_finder(), image_to_bgr(data), points)
            from PySide6.QtGui import QImage
            from ocr_engine import recognize
            lines = recognize(QImage.fromData(data), body.language, points)
            return "\n".join(line.text for line in lines)

        text = await run_in_threadpool(read)
        return {"text": text, "current": current}

    # -- translating (TranslationDialog, WorkBuddyExchange, open_translation)

    translation = ctx.translation

    @app.get("/api/translate")
    async def translate_state():
        return translation.state()

    @app.get("/api/translate/settings")
    async def translate_settings():
        return await core.call(translation.settings)

    @app.put("/api/translate/settings")
    async def translate_save_settings(body: TranslateDefaultsBody):
        return await core.call(translation.save_defaults, body.model_dump())

    @app.post("/api/translate/plan")
    async def translate_plan(body: TranslatePlanBody):
        return await core.call(translation.plan, body.model_dump())

    @app.post("/api/translate/models")
    async def translate_models(body: ModelListBody):
        """The model names this service offers the key (typed now, else the one kept for the address)."""
        key = await core.call(translation.text_key, body.endpoint, body.key)
        try:
            models = await run_in_threadpool(model_catalog.list_models, body.endpoint, key)
        except ModelError as exc:
            return {"models": [], "error": str(exc)}
        return {"models": models, "error": ""}

    @app.get("/api/translate/plans/{plan_id}/preview")
    async def translate_preview(plan_id: str):
        return {"items": await core.call(translation.preview, plan_id)}

    @app.get("/api/translate/plans/{plan_id}/batches")
    async def translate_batches(plan_id: str):
        return await core.call(translation.batches, plan_id)

    @app.post("/api/translate/plans/{plan_id}/check")
    async def translate_check(plan_id: str, body: ReplyBody):
        return await run_in_threadpool(translation.check_reply, plan_id, body.index, body.text)

    @app.post("/api/translate/start")
    async def translate_start(body: TranslateStartBody):
        if jobs.busy():
            raise RuntimeError("另一项任务仍在进行，请等待它完成。")
        if scan.running():
            raise RuntimeError("正在找对白，完成或停止后再翻译。")
        return await core.call(translation.start, body.model_dump())

    @app.post("/api/translate/stop")
    async def translate_stop(body: StopBody):
        return translation.stop(body.token)

    @app.get("/api/translate/history")
    async def translate_history():
        return {"runs": await core.call(translation.history)}

    # -- 整章校对 (chapter_review.ReviewDialog)

    review = ctx.review

    @app.post("/api/review/scan")
    async def review_scan():
        ensure_idle()
        if scan.running():
            raise RuntimeError("识别结束后即可检查全章。")
        await core.call(review.ready)
        return jobs.start("review", "正在检查整章…", review.scan).as_dict()

    @app.post("/api/review/draft")
    async def review_draft(body: DraftBody):
        return await core.call(review.draft, body.pageId, body.bubbleId, body.text)

    @app.get("/api/session/pages/{page_id}/bubbles/{bubble_id}/draft.png")
    async def review_draft_png(page_id: int, bubble_id: int, k: str = Query(min_length=1, max_length=64)):
        data = await core.call(review.draft_png, bubble_id, k)
        return Response(data, media_type="image/png", headers={"cache-control": "private, max-age=600"})

    @app.post("/api/review/save")
    async def review_save(body: ReviewSaveBody):
        ensure_quiet()
        if scan.running():
            raise RuntimeError("正在找对白，完成或停止后再修改。")
        return await core.call(review.save, body.model_dump())

    @app.post("/api/review/reload")
    async def review_reload(body: ReviewReloadBody):
        return await core.call(review.reload, body.id, body.partner)

    @app.post("/api/review/close")
    async def review_close():
        await core.call(review.close)
        return {"ok": True}

    # -- 导出 (export_dialog.ExportDialog, export_actions.ExportActions)

    export = ctx.export

    def ensure_exportable():
        ensure_idle()
        if scan.running():
            raise RuntimeError("正在找对白，完成或停止后再导出。")

    @app.get("/api/export/plan")
    async def export_plan(folder: str = Query(default="", max_length=4096)):
        return await core.call(export.plan, folder or None)

    @app.post("/api/export/start")
    async def export_start(body: ExportBody):
        ensure_exportable()
        target, seen = await core.call(export.check, body.extension, body.folder or None, body.replace, body.seen)
        return jobs.start("export", "正在导出整章…",
                          lambda job: export.run(job, body.extension, target, body.direction, seen)).as_dict()

    @app.get("/api/export/output")
    async def export_output():
        return await core.call(export.output)

    @app.get("/api/export/suggest")
    async def export_suggest(kind: str = Query(pattern="^(page|effects|book)$"), pageId: int | None = None):
        return await core.call(export.suggest, kind, pageId)

    @app.post("/api/export/exists")
    async def export_exists(body: ExportFileBody):
        return await core.call(export.exists, body.kind, body.path, body.pageId)

    @app.post("/api/export/file")
    async def export_file(body: ExportFileBody):
        ensure_exportable()
        await core.call(export.file_target, body.kind, body.path, body.pageId)
        return jobs.start("export", "正在导出…",
                          lambda job: export.write_file(job, body.kind, body.path, body.pageId, body.seen)).as_dict()

    # -- 作品书架 (shelf_dialog.ShelfDialog) and the reader (reader_dialog, reader_edit)

    reader = ctx.reader

    @app.post("/api/shelf/books")
    async def shelf_create(body: TitleBody):
        return await core.call(reader.create_book, body.title)

    @app.delete("/api/shelf/books/{book_id}")
    async def shelf_remove(book_id: int):
        await core.call(reader.remove_book, book_id)
        return {"ok": True}

    @app.post("/api/shelf/books/{book_id}/chapters")
    async def shelf_add(book_id: int, body: ChapterPathsBody):
        return await core.call(reader.add_chapters, book_id, body.paths)

    @app.post("/api/shelf/books/{book_id}/current")
    async def shelf_add_current(book_id: int):
        return await core.call(reader.add_current, book_id)

    @app.post("/api/shelf/chapters/{chapter_id}/move")
    async def shelf_move(chapter_id: int, body: MoveBody):
        await core.call(reader.move_chapter, chapter_id, body.offset)
        return {"ok": True}

    @app.put("/api/shelf/chapters/{chapter_id}/read")
    async def shelf_read(chapter_id: int, body: ReadBody):
        await core.call(reader.set_read, chapter_id, body.isRead)
        return {"ok": True}

    @app.post("/api/shelf/chapters/{chapter_id}/relink")
    async def shelf_relink(chapter_id: int, body: PathBody):
        await core.call(reader.relink, chapter_id, body.path)
        return {"ok": True}

    @app.delete("/api/shelf/chapters/{chapter_id}")
    async def shelf_remove_chapter(chapter_id: int):
        await core.call(reader.remove_chapter, chapter_id)
        return {"ok": True}

    @app.post("/api/reader/open")
    async def reader_open(body: ReaderOpenBody):
        return await core.call(reader.open, body.bookId, body.chapterId, body.sent)

    # Everything asked of the open chapter names the opening it was made for (X-Reading-Id, or ?r=
    # for an <img>), checked in the core thread right before it runs: see Reader.within.
    Reading = Header("", alias="X-Reading-Id", max_length=64)

    @app.post("/api/reader/go")
    async def reader_go(body: ReaderGoBody, reading: str = Reading):
        return await core.call(reader.within, reading, reader.go, body.chapterId)

    @app.post("/api/reader/close")
    async def reader_close(reading: str = Reading, everything: bool = Query(default=False, alias="all")):
        # Only the opening named: a close that names none (a reader that never learned its opening)
        # or another one lets go of nothing. ``all`` (tests, shutting down) lets go of everything.
        if everything:
            await core.call(reader.close)
        elif reading:
            await core.call(reader.close_reading, reading)
        return {"ok": True}

    @app.get("/api/reader/pages/{page_id}")
    async def reader_page(page_id: int, reading: str = Reading):
        return await core.call(reader.within, reading, reader.page, page_id)

    @app.get("/api/reader/pages/{page_id}/image")
    async def reader_image(page_id: int, layer: str = Query("translated", pattern="^(translated|source)$"),
                           k: str = Query("", max_length=64), r: str = Query("", max_length=64)):
        data, kind = await core.call(reader.within, r, reader.image, page_id, layer)
        return Response(data, media_type=kind, headers={"cache-control": "private, max-age=600"})

    @app.post("/api/reader/progress")
    async def reader_progress(body: ReaderProgressBody, reading: str = Reading):
        # Where this opening stopped: a window left on a chapter opened again since writes nothing.
        saved = await core.call(reader.within, reading, reader.save_progress, body.chapterId, body.pageId,
                                body.offset, body.mode, body.seq)
        return {"ok": True, "saved": saved}

    @app.post("/api/reader/bookmarks")
    async def reader_bookmark(body: BookmarkBody, reading: str = Reading):
        return await core.call(reader.within, reading, reader.add_bookmark, body.pageId, body.offset)

    @app.delete("/api/reader/bookmarks/{bookmark_id}")
    async def reader_unbookmark(bookmark_id: int, reading: str = Reading):
        return await core.call(reader.within, reading, reader.remove_bookmark, bookmark_id)

    @app.get("/api/reader/pages/{page_id}/bubbles/{bubble_id}")
    async def reader_edit(page_id: int, bubble_id: int, reading: str = Reading):
        return await core.call(reader.within, reading, reader.edit, page_id, bubble_id)

    @app.post("/api/reader/draft")
    async def reader_draft(body: ReaderDraftBody, reading: str = Reading):
        return await core.call(reader.within, reading, reader.draft, body.pageId, body.bubbleId,
                               body.fields.model_dump(exclude_none=True))

    @app.get("/api/reader/draft.png")
    async def reader_draft_png(k: str = Query(min_length=1, max_length=64)):
        data = await core.call(reader.draft_png, k)
        return Response(data, media_type="image/png", headers={"cache-control": "private, max-age=600"})

    @app.post("/api/reader/save")
    async def reader_save(body: ReaderSaveBody, reading: str = Reading):
        # The chapter open in the editor waits like any other edit of it.
        if await core.call(lambda: reader.chapter is not None and reader._is_session(reader.chapter.path)):
            ensure_quiet()
            if scan.running():
                raise RuntimeError("正在找对白，完成或停止后再修改。")
        # Checked and written in one core call: the chapter saved to is the one the line was shown in.
        return await core.call(reader.within, reading, reader.save, body.pageId, body.bubbleId, body.base,
                               body.fields.model_dump(exclude_none=True))

    @app.get("/api/events")
    async def events(request: Request):
        queue = bus.subscribe()
        return StreamingResponse(bus.stream(queue, request.is_disconnected), media_type="text/event-stream",
                                 headers={"cache-control": "no-store", "x-accel-buffering": "no"})

    # -- 看图校对说话人与听话人, 角色与字体建议, 章节资料与人物关系 (role_dialog, translation_advice_dialog,
    #    translation_notes_dialog)

    roles = ctx.roles

    @app.post("/api/roles/open")
    async def roles_open(body: RoleOpenBody):
        return await core.call(roles.open, body.pageId)

    @app.get("/api/roles")
    async def roles_view():
        return await core.call(roles.view)

    @app.get("/api/roles/page.png")
    async def roles_image(k: str = Query("", max_length=64)):
        data = await core.call(roles.image)
        return Response(data, media_type="image/png", headers={"cache-control": "private, max-age=600"})

    @app.post("/api/roles/save-image")
    async def roles_save_image(body: PathBody):
        return await core.call(roles.save_image, body.path)

    @app.get("/api/roles/prompt")
    async def roles_prompt():
        return await core.call(roles.prompt)

    @app.post("/api/roles/anchors")
    async def roles_anchors(body: RoleMarksBody):
        return await core.call(roles.set_anchors, [a.model_dump() for a in body.anchors])

    @app.post("/api/roles/reply")
    async def roles_reply(body: RoleReplyBody):
        return await core.call(roles.reply, body.text)

    @app.post("/api/roles/ask")
    async def roles_ask(body: RoleAskBody):
        # The page stays usable while the vision model looks: the request waits off the core thread.
        token, config, request = await core.call(roles.ask, body.endpoint, body.model, body.key)
        try:
            answers, error = await run_in_threadpool(role_room.request_roles, config, request), ""
        except Exception as exc:  # reported in the room, like the dialog's status line
            answers, error = None, str(exc) or type(exc).__name__
        return await core.call(roles.answered, token, answers, error)

    @app.post("/api/roles/confirm")
    async def roles_confirm(body: RoleConfirmBody):
        ensure_quiet()
        def work():
            outcome = roles.confirm(body.choices)
            return respond(outcome["pageId"], message=outcome["message"],
                           extra={"count": outcome["changed"], "affected": outcome["affected"],
                                  "language": outcome["language"]})
        return await core.call(work)

    @app.post("/api/roles/close")
    async def roles_close():
        await core.call(roles.close)
        return {"ok": True}

    @app.get("/api/roles/pending")
    async def roles_pending(pageId: int):
        return await core.call(roles.pending, pageId)

    @app.get("/api/session/pages/{page_id}/bubbles/{bubble_id}/advice")
    async def advice_view(page_id: int, bubble_id: int):
        return await core.call(roles.advice, page_id, bubble_id)

    @app.get("/api/session/pages/{page_id}/bubbles/{bubble_id}/advice/sample.png")
    async def advice_sample(page_id: int, bubble_id: int, family: str = Query(max_length=200),
                            bold: bool = False, k: str = Query("", max_length=64)):
        data = await core.call(roles.advice_sample, page_id, bubble_id, family, bold)
        return Response(data, media_type="image/png", headers={"cache-control": "private, max-age=600"})

    @app.post("/api/session/pages/{page_id}/bubbles/{bubble_id}/advice")
    async def advice_apply(page_id: int, bubble_id: int, body: AdviceBody):
        ensure_quiet()
        def work():
            message = roles.apply_advice(page_id, bubble_id, body.model_dump())
            return respond(page_id, selected=bubble_id, message=message)
        return await core.call(work)

    # -- 长短译文试排 · 字太小 · 拟声词图层 (Phase 4c)

    typeset = ctx.typeset
    variants_path = "/api/session/pages/{page_id}/bubbles/{bubble_id}/variants"

    @app.get(variants_path)
    async def variants_view(page_id: int, bubble_id: int):
        return await core.call(lambda: typeset.variants(page_id, bubble_id, opening=True))

    @app.post(variants_path + "/draft")
    async def variants_draft(page_id: int, bubble_id: int, body: VariantDraftBody):
        return await core.call(typeset.variant_draft, page_id, bubble_id, body.short, body.manual)

    @app.post(variants_path + "/short")
    async def variants_short(page_id: int, bubble_id: int, body: VariantSaveBody):
        ensure_quiet()
        return await core.call(typeset.save_short, page_id, bubble_id, body.text, body.manual, body.base)

    @app.post(variants_path + "/adopt")
    async def variants_adopt(page_id: int, bubble_id: int, body: VariantAdoptBody):
        ensure_quiet()
        def work():
            message = typeset.adopt(page_id, bubble_id, body.which, body.text, body.manual, body.base)
            return respond(page_id, selected=bubble_id, message=message)
        return await core.call(work)

    @app.post(variants_path + "/prompt")
    async def variants_prompt(page_id: int, bubble_id: int, body: VariantBaseBody):
        return await core.call(typeset.short_prompt, page_id, bubble_id, body.base)

    @app.post(variants_path + "/reply")
    async def variants_reply(page_id: int, bubble_id: int, body: VariantReplyBody):
        return await core.call(typeset.received, page_id, bubble_id, body.base, body.basis, body.text)

    @app.post(variants_path + "/ask")
    async def variants_ask(page_id: int, bubble_id: int, body: VariantAskBody):
        # Like the dialog's _ShortRequest: the model is asked off the core thread; nothing is saved.
        config, messages = await core.call(typeset.ask, page_id, bubble_id, body.endpoint, body.model,
                                           body.key, body.base)
        from translation_provider import request_chat
        from .typeset import _digest
        content, _, _ = await run_in_threadpool(request_chat, config, messages)
        return await core.call(typeset.received, page_id, bubble_id, body.base, _digest(messages), content)

    @app.post("/api/sizes")
    async def sizes_scan():
        return await core.call(typeset.sizes)

    @app.get("/api/sizes/pages/{page_id}")
    async def sizes_page(page_id: int):
        return await core.call(typeset.size_page, page_id)

    @app.post("/api/sizes/original/pages/{page_id}")
    async def sizes_original_page(page_id: int):
        """按原文定字号, one page: measure the original lettering off the core thread, then set the sizes."""
        ensure_quiet()
        if scan.state().get("running"):
            raise RuntimeError("正在找对白，完成或停止后再按原文定字号。")
        import lettering_sizes
        from auto_dialogue import shared_finder
        version, data, outlines = await core.call(typeset.original_inputs, page_id)
        try:
            finder = await run_in_threadpool(shared_finder)
        except FileNotFoundError as exc:
            raise RuntimeError(str(exc)) from None
        sizes = await run_in_threadpool(lettering_sizes.measure, finder, data, outlines)
        result = await core.call(typeset.apply_original_sizes, page_id, version, sizes)
        if result["changed"]:
            bus.publish("page", {"pageId": page_id, "reason": "sizes"})
        return result

    @app.post("/api/sizes/original/restore")
    async def sizes_original_restore(body: SizeRestoreBody):
        ensure_quiet()
        result = await core.call(typeset.restore_original_sizes, [row.model_dump() for row in body.rows])
        for page_id in result["pages"]:
            bus.publish("page", {"pageId": page_id, "reason": "sizes"})
        return result

    @app.post("/api/writing/chapter")
    async def writing_chapter(body: WritingBody):
        """整章横排 / 整章竖排: every region of the chapter, in one go."""
        ensure_quiet()
        result = await core.call(typeset.chapter_writing, body.writing)
        for page_id in result["pages"]:
            bus.publish("page", {"pageId": page_id, "reason": "writing"})
        return result

    @app.post("/api/writing/original/pages/{page_id}")
    async def writing_original_page(page_id: int):
        """整章按原文方向, one page: columns where the original runs in columns, lines where it runs in lines."""
        ensure_quiet()
        if scan.state().get("running"):
            raise RuntimeError("正在找对白，完成或停止后再按原文排方向。")
        import lettering_sizes
        from auto_dialogue import shared_finder
        version, data, outlines = await core.call(typeset.original_inputs, page_id)
        try:
            finder = await run_in_threadpool(shared_finder)
        except FileNotFoundError as exc:
            raise RuntimeError(str(exc)) from None
        directions = await run_in_threadpool(lettering_sizes.directions, finder, data, outlines)
        result = await core.call(typeset.apply_original_writing, page_id, version, directions)
        if result["changed"]:
            bus.publish("page", {"pageId": page_id, "reason": "writing"})
        return result

    @app.post("/api/writing/restore")
    async def writing_restore(body: WritingRestoreBody):
        ensure_quiet()
        result = await core.call(typeset.restore_writing, [row.model_dump() for row in body.rows])
        for page_id in result["pages"]:
            bus.publish("page", {"pageId": page_id, "reason": "writing"})
        return result

    effects_path = "/api/session/pages/{page_id}/effects"

    @app.get(effects_path)
    async def effects_view(page_id: int):
        return await core.call(typeset.effects, page_id)

    @app.post(effects_path + "/preview")
    async def effects_preview(page_id: int, body: EffectPreviewBody):
        return await core.call(typeset.effect_preview, page_id, [d.fields() for d in body.drafts])

    @app.post(effects_path + "/layer")
    async def effects_layer(page_id: int, body: EffectLayerBody):
        ensure_quiet()
        def work():
            return respond(page_id, message=typeset.set_layer(page_id, body.visible, body.version))
        return await core.call(work)

    @app.post(effects_path)
    async def effects_add(page_id: int, body: EffectAddBody):
        ensure_quiet()
        def work():
            return respond(page_id, message=typeset.add_effect(page_id, body.draft.fields(), body.version))
        return await core.call(work)

    @app.put(effects_path + "/{effect_id}")
    async def effects_update(page_id: int, effect_id: int, body: EffectChangeBody):
        ensure_quiet()
        def work():
            message = typeset.update_effect(page_id, effect_id, body.base.fields(), body.change.fields())
            return respond(page_id, message=message)
        return await core.call(work)

    @app.post(effects_path + "/{effect_id}/delete")
    async def effects_delete(page_id: int, effect_id: int, body: EffectChangeBody):
        ensure_quiet()
        def work():
            return respond(page_id, message=typeset.delete_effect(page_id, effect_id, body.base.fields()))
        return await core.call(work)

    # -- 页面处理: 裁边与超分, 切换图片版本, Windows 文字识别 · 本页 (server/prepare.py)

    pages = ctx.pages
    page_path = "/api/session/pages/{page_id}"

    @app.post(page_path + "/prepare/suggest")
    async def prepare_suggest(page_id: int, body: VersionBody):
        data = await core.call(pages.source, page_id, body.version)
        return await run_in_threadpool(pages.suggest, data)

    @app.post(page_path + "/prepare")
    async def prepare_apply(page_id: int, body: PrepareBody):
        ensure_quiet()
        # The run is registered before the page is read, and a 取消 for it is checked between every
        # step up to the saving: a 取消 sent right after 应用 is never answered "idle" and then ignored.
        job = pages.begin(page_id, body.scale, body.run or uuid.uuid4().hex, host.open_id)
        try:
            data = await core.call(pages.source, page_id, body.version)
            pages.go_on(job)
            prepared = await run_in_threadpool(pages.make, job, data, body.margins.model_dump(), body.scale)

            def work():
                pages.go_on(job, storing=True)
                return respond(page_id, message=pages.store(page_id, prepared, body.version))
            return await core.call(work)
        finally:
            pages.end(job)

    @app.get("/api/prepare")
    async def prepare_progress():
        return pages.progress()

    @app.post("/api/prepare/cancel")
    async def prepare_cancel(body: StopBody):
        return pages.cancel(str(body.token or ""))

    @app.post(page_path + "/checked")
    async def page_checked(page_id: int):
        ensure_quiet()
        if scan.running():
            raise RuntimeError("自动找对白正在进行，完成后再标记。")
        def work():
            return respond(page_id, message=pages.mark_checked(page_id))
        return await core.call(work)

    @app.get("/api/languages")
    async def translation_languages():
        from translation_notes_dialog import _LANGUAGES
        return {"languages": [{"label": label, "value": tag} for label, tag in _LANGUAGES]}

    @app.post(page_path + "/version")
    async def page_version(page_id: int, body: VersionBody):
        ensure_quiet()
        def work():
            return respond(page_id, message=pages.use_version(page_id, body.version))
        return await core.call(work)

    @app.post(page_path + "/ocr")
    async def page_ocr(page_id: int, body: PageOcrBody):
        ensure_quiet()
        data, version = await core.call(pages.page_source, page_id)
        lines = await run_in_threadpool(pages.read, data, body.language)
        return await core.call(pages.candidates, page_id, version, lines)

    @app.post(page_path + "/ocr/add")
    async def page_ocr_add(page_id: int, body: PageOcrAddBody):
        ensure_quiet()
        def work():
            message, last = pages.add(page_id, body.version, [line.model_dump() for line in body.lines])
            return respond(page_id, selected=last, message=message)
        return await core.call(work)

    @app.get("/api/notes")
    async def notes_view():
        return await core.call(roles.notes)

    @app.put("/api/notes")
    async def notes_save(body: NotesBody):
        ensure_quiet()
        return await core.call(roles.save_notes, body.values, body.base)

    # -- desktop helpers

    @app.post("/api/reveal")
    def reveal(body: PathBody):
        path = Path(body.path)
        if not path.exists():
            raise ValueError("文件或文件夹不存在。")
        if sys.platform == "win32":
            if path.is_file():
                subprocess.Popen(["explorer", "/select,", str(path)])
            else:
                os.startfile(str(path))  # noqa: S606 - a local folder the user asked to open
        return {"ok": True}

    # -- the built UI

    web_root = ctx.web_root
    index_file = web_root / "index.html" if web_root else None

    @app.get("/", response_class=HTMLResponse)
    async def index():
        if index_file is None or not index_file.is_file():
            return HTMLResponse(_MISSING_BUILD, status_code=503)
        prefs = ctx.prefs.snapshot()
        html = index_file.read_text(encoding="utf-8")
        # Paint the first frame in the saved theme: no light flash before a dark UI.
        html = html.replace('data-theme="light"', f'data-theme="{prefs["theme"]}"', 1)
        html = html.replace('data-large="false"', f'data-large="{str(prefs["largeText"]).lower()}"', 1)
        html = html.replace('data-shell="browser"', f'data-shell="{ctx.shell}"', 1)
        return HTMLResponse(html, headers={"cache-control": "no-store"})

    if web_root is not None and web_root.is_dir():
        app.mount("/", StaticFiles(directory=web_root), name="web")

    asgi = app
    if dev_origins:
        asgi = CORSMiddleware(asgi, allow_origins=dev_origins, allow_methods=["*"],
                              allow_headers=["authorization", "content-type", "x-open-id"])
    return GuardMiddleware(asgi, token=ctx.token, allowed_hosts=allowed_hosts)


_MISSING_BUILD = """<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><title>漫译工作台</title>
<body style="font:14px 'Microsoft YaHei UI',sans-serif;background:#F5F2EB;color:#18181A;padding:48px">
<h1 style="font-weight:600;font-size:18px">界面尚未构建</h1>
<p>请在 <code>comic-workbench/web</code> 目录运行 <code>npm install</code> 与 <code>npm run build</code>，
或用 <code>web_app.py --dev</code> 连接 Vite 开发服务器。</p></body></html>"""
