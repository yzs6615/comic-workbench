"""Find dialogue in the background, page by page (app.py ``AutoDialogueJob`` and its handlers).

Inference runs on its own thread over a read-only connection, so the page stays responsive;
each page's result is committed in the core thread through ``ChapterSession.commit_ocr_page``,
which re-checks the page version and never overwrites a human edit. Progress is pushed to the
page as server-sent events. The whole run is one undo step.
"""
from __future__ import annotations

import threading
from contextlib import closing
from dataclasses import dataclass, field

from dialogue_service import record_scan_cancelled, record_scan_failure
from storage import Project

from .runs import may_stop

MISSING_MODELS = ("缺少自动找对白所需的模型文件：\n{paths}\n\n请把检测模型放在 models/ctd，PP-OCRv6 识别模型放在 "
                  "models/ppocr。日文可另装 manga-ocr 到 models/mangaocr，识别更准。")


@dataclass
class ScanJob:
    token: int
    session: object
    page_ids: list[int]
    mode: str
    versions: dict[int, int]
    replace_ids: dict[int, set[int]]
    open_id: str = ""             # the chapter opening it was started in (a stop names it)
    cancelled: bool = False
    finished: bool = False
    done: int = 0
    found: int = 0
    failed: int = 0
    preserved: int = 0
    page_id: int | None = None
    loading: bool = True
    error: str = ""
    message: str = ""
    completed: list[int] = field(default_factory=list)
    pending: list[int] = field(default_factory=list)


class DialogueScan:
    def __init__(self, core, host, bus):
        self._core = core
        self._host = host
        self._bus = bus
        self._lock = threading.Lock()
        self._job: ScanJob | None = None
        self._token = 0
        self._thread: threading.Thread | None = None
        # Pages asked for while the run in hand cannot take them (it is stopping, or belongs to a
        # chapter that has since been closed): (session, page ids), started once that run has ended.
        self._deferred: list[tuple[object, list[int]]] = []

    # -- state

    def running(self) -> bool:
        job = self._job
        return job is not None and not job.finished

    def state(self) -> dict:
        job = self._job
        if job is None:
            # Numbered even before any scan (0), as translate.state: older than any scan started since.
            return {"running": False, "message": "", "token": self._token}
        return {
            "running": not job.finished, "mode": job.mode, "total": len(job.page_ids), "done": job.done,
            "found": job.found, "failed": job.failed, "preserved": job.preserved, "pageId": job.page_id,
            "loading": job.loading and not job.finished, "cancelled": job.cancelled, "error": job.error,
            "message": job.message, "queued": len(job.pending) + self._deferred_count(), "token": job.token,
        }

    def _deferred_count(self) -> int:
        session = self._host.session
        return sum(len(ids) for owner, ids in self._deferred if owner is session)

    def _publish(self):
        self._bus.publish("scan", self.state())

    # -- starting and stopping (core thread)

    def plan(self, page_ids=None) -> dict:
        session = self._session()
        plan = session.plan_refind(page_ids)
        return {"pages": len(plan.page_ids), "replaceable": plan.replaceable_count}

    def start(self, page_ids=None, mode: str = "find") -> dict:
        """find_dialogue / refind_dialogue: None means every page of the chapter."""
        from auto_dialogue import missing_models
        session = self._session()
        if mode not in ("find", "refind"):
            raise ValueError("未知的识别方式。")
        missing = missing_models()
        if missing:
            raise ValueError(MISSING_MODELS.format(paths="\n".join(str(p) for p in missing)))
        if self.running():
            job = self._job
            if mode == "refind":
                raise RuntimeError("自动找对白正在进行，完成后再重新找。")
            ids, _versions = session.plan_find(page_ids)
            if job.cancelled or job.session is not session:
                # The run in hand is winding down (停止, or its chapter was closed): it will not take
                # new pages, so they wait for it to end and then start a run of their own.
                waiting = {i for owner, held in self._deferred if owner is session for i in held}
                added = [i for i in ids if i not in waiting]
                if not added:
                    return {"queued": True, "message": "这些页已在等待自动找对白。", "scan": self.state()}
                self._deferred.append((session, added))
                self._publish()
                return {"queued": True, "message": "上一轮识别正在收尾，结束后自动开始找这些页面。",
                        "scan": self.state()}
            added = [i for i in ids if i not in job.pending and i not in job.page_ids]
            if not added:
                return {"queued": False, "message": "这些页已在本次找对白中。", "scan": self.state()}
            job.pending.extend(added)
            self._publish()
            return {"queued": True, "message": "已加入自动找对白队列，当前批次完成后继续。", "scan": self.state()}
        if mode == "refind":
            plan = session.plan_refind(page_ids)
            ids, versions = plan.page_ids, plan.expected_versions
            replace_ids = {k: set(v) for k, v in plan.replaceable_ids.items()}
        else:
            ids, versions = session.plan_find(page_ids)
            replace_ids = {}
        if not ids:
            raise ValueError("没有可以识别的页面。")
        self._token += 1
        job = ScanJob(self._token, session, list(ids), mode, dict(versions), replace_ids, open_id=self._host.open_id)
        job.message = f"正在载入识别模型…　共 {len(ids)} 页"
        session.begin_ocr_batch(f"重新找对白（{len(ids)} 页）" if mode == "refind" else f"自动找对白（{len(ids)} 页）")
        self._job = job
        self._thread = threading.Thread(target=self._run, args=(job, session.project.path),
                                        name="cw-dialogue-scan", daemon=True)
        self._thread.start()
        self._publish()
        return {"queued": False, "message": job.message, "scan": self.state()}

    def stop(self, token=None) -> dict:
        """stop_auto_dialogue: finish the page in hand, then stop. Only the run the request means
        (its opening and token, server/runs.py)."""
        job = self._job
        live = job is not None and not job.finished
        if not may_stop(self._host, job.open_id if live else None, job.token if live else None, token):
            return self.state()
        job.cancelled = True
        job.pending.clear()
        job.message = "正在停止，当前页完成后结束…"
        self._publish()
        return self.state()

    def cancel(self):
        """The chapter is closing: stop without waiting (never block the core thread on the scan)."""
        job = self._job
        if job is not None and not job.finished:
            job.cancelled = True
            job.pending.clear()
        session = self._host.session
        self._deferred = [(owner, ids) for owner, ids in self._deferred if owner is not session]

    def join(self, timeout: float = 30.0) -> bool:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
            return not thread.is_alive()
        return True

    def idle(self) -> bool:
        """Nothing running and nothing waiting to run (the next run may be about to start)."""
        job = self._job
        return not self.running() and not self._deferred and not (job is not None and job.pending)

    def _session(self):
        if not self._core.in_core:
            raise RuntimeError("工程只能在工作台后台线程中访问。")
        if self._host.session is None:
            raise LookupError("没有打开的工程。")
        return self._host.session

    def _live(self, job: ScanJob) -> bool:
        return self._host.session is job.session

    # -- the worker thread

    def _run(self, job: ScanJob, project_path):
        import cv2

        from auto_dialogue import image_to_bgr, polygon_box, shared_finder
        from margin_notes import place_captions
        try:
            finder = shared_finder()
            job.loading = False
            for index, page_id in enumerate(job.page_ids, 1):
                if job.cancelled:
                    break
                version = job.versions.get(page_id)
                try:
                    with closing(Project.open(project_path, readonly=True)) as project, project.transaction():
                        active = project.active_version(page_id)
                        if version is not None and active != version:
                            job.done = index
                            self._publish()
                            continue
                        version = active
                        self._call(self._started, job, page_id, version)
                        data = project.image_bytes(page_id)
                        keep = job.replace_ids.get(page_id, set()) if job.mode == "refind" else set()
                        others = [b for b in project.bubbles(page_id) if b.id not in keep]
                        skip = [polygon_box(b.points) for b in others]
                        sizes = [b.font_size for b in others if not b.layout_points]
                    # Release the SQLite handle before decoding or running slow inference.
                    if job.cancelled:
                        break
                    image = image_to_bgr(data)
                    found = finder.find(image, skip, artwork=True)
                    found = place_captions(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), found, skip, sizes)
                except Exception as exc:
                    if not job.cancelled and version is not None:
                        self._call(self._failed, job, page_id, version, str(exc) or type(exc).__name__)
                else:
                    if not job.cancelled:
                        job.completed.append(page_id)
                        self._call(self._commit, job, page_id, version, found)
                job.done = index
                job.message = f"自动找对白　{index}/{len(job.page_ids)} 页　已找到 {job.found} 处"
                self._publish()
        except Exception as exc:
            job.error = str(exc) or type(exc).__name__
        finally:
            try:
                self._core.submit(self._finish, job)
            except RuntimeError:          # the workbench is closing
                job.finished = True

    def _call(self, fn, *args):
        try:
            self._core.submit(fn, *args).result()
        except RuntimeError:
            raise
        except Exception:
            pass

    # -- committing (core thread)

    def _started(self, job, page_id, version):
        if self._live(job):
            job.session.project.scanning_page = (page_id, version)
            job.page_id = page_id
            self._publish()

    def _failed(self, job, page_id, version, error):
        if not self._live(job):
            return
        job.failed += 1
        try:
            job.session.record_ocr_failure(page_id, version, error)
        except Exception:
            pass
        job.session.project.scanning_page = None
        self._bus.publish("page", {"pageId": page_id, "reason": "scan"})

    def _commit(self, job, page_id, version, found):
        """store_found_dialogue."""
        if not self._live(job):
            return
        session = job.session
        session.project.scanning_page = None
        candidates = job.replace_ids.get(page_id)
        try:
            result = session.commit_ocr_page(page_id, version, found, mode=job.mode,
                                             candidate_replace_ids=candidates)
        except Exception as exc:
            job.failed += 1
            try:
                record_scan_failure(session.project, page_id, version, str(exc))
            except Exception:
                pass
            self._bus.publish("page", {"pageId": page_id, "reason": "scan"})
            return
        if result.skipped_stale:
            return
        if result.preserved_on_empty:
            job.preserved += 1
            return
        job.found += len(result.added_ids)
        self._bus.publish("page", {"pageId": page_id, "reason": "scan"})

    def _finish(self, job):
        """finish_auto_dialogue. The closing message is in place before the job reads as finished."""
        live = False
        try:
            job.page_id = None
            live = self._live(job)
            if live:
                session = job.session
                session.project.scanning_page = None
                action = "重新找对白" if job.mode == "refind" else "自动找对白"
                session.finish_ocr_batch(f"{action}（{len(job.completed)} 页，{job.found} 处）")
                if job.cancelled:
                    done = set(job.completed)
                    try:
                        record_scan_cancelled(session.project, [p for p in job.page_ids if p not in done], job.versions)
                    except Exception:
                        pass
            failed = f"，{job.failed} 页读取失败" if job.failed else ""
            kept = f"，{job.preserved} 页结果为空已保留原对白" if job.preserved else ""
            if not live:
                # Its chapter was closed: nothing to report to the one open now.
                job.message = ""
            elif job.error:
                job.message = f"自动找对白未完成：{job.error}"
            elif job.cancelled:
                job.message = (f"已停止自动找对白：处理 {job.done}/{len(job.page_ids)} 页，"
                               f"新增 {job.found} 处{failed}{kept}。")
            else:
                job.message = (f"自动找对白完成：{len(job.page_ids)} 页，新增 {job.found} 处对白{failed}{kept}。"
                               "请对照画面检查。漏了哪句，按 N 框出，再填原文。")
        finally:
            # Pages that waited for this run to end: those of the chapter open now start a run of
            # their own; those of a chapter since closed are dropped (found when it is opened again).
            # Decided before the run reads as finished: in between, the pages show as still queued
            # (job.pending), never as nothing running and nothing waiting.
            session = self._host.session
            waiting = [i for owner, ids in self._deferred if owner is session for i in ids]
            pending = [] if job.cancelled or not live else list(job.pending)
            follow = list(dict.fromkeys(pending + waiting)) if session is not None else []
            # Say "still queued" in the finished state, so 自动接续 does not move on in between.
            job.pending = follow
            self._deferred = []
            job.finished = True
        self._publish()
        if live:
            self._bus.publish("session", {"reason": "scan"})
        if follow:
            try:
                self.start(follow)
            except Exception as exc:
                job.pending = []
                self._publish()
                self._bus.publish("notice", {"message": str(exc), "error": True})
