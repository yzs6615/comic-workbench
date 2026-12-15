"""Long operations (imports now; recognition, translation and export later) run as jobs.

A job runs in the core thread. Its progress fields are plain attributes guarded by a lock, so
the UI can poll them from any request thread while the core thread is busy.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Callable

from .core import EXPECTED_OPEN


@dataclass
class Job:
    kind: str
    title: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    status: str = "running"          # running | done | error
    message: str = ""
    done: int = 0
    total: int = 0
    result: Any = None
    error: str | None = None
    started: float = field(default_factory=time.time)
    finished: float | None = None
    _lock: Lock = field(default_factory=Lock, repr=False)

    def report(self, message: str | None = None, *, done: int | None = None, total: int | None = None):
        with self._lock:
            if message is not None:
                self.message = message
            if total is not None:
                self.total = max(0, int(total))
            if done is not None:
                self.done = max(0, int(done))

    def step(self, count: int = 1):
        with self._lock:
            self.done += count

    def as_dict(self) -> dict:
        with self._lock:
            return {
                "id": self.id, "kind": self.kind, "title": self.title, "status": self.status,
                "message": self.message, "done": self.done, "total": self.total,
                "result": self.result if self.status == "done" else None, "error": self.error,
            }


class Jobs:
    KEEP_SECONDS = 600

    def __init__(self, core):
        self._core = core
        self._jobs: dict[str, Job] = {}
        self._lock = Lock()

    def start(self, kind: str, title: str, work: Callable[[Job], Any]) -> Job:
        if self.busy():
            raise RuntimeError("另一项任务仍在进行，请等待它完成。")
        job = Job(kind, title, message=title)
        with self._lock:
            self._prune()
            self._jobs[job.id] = job
        # The chapter the request was made for is checked inside the job, so a refusal is the job's
        # error (reported to the page) instead of a job that never starts and never ends.
        expected = EXPECTED_OPEN.get()
        marker = EXPECTED_OPEN.set(None)
        try:
            self._core.submit(self._run, job, work, expected)
        finally:
            EXPECTED_OPEN.reset(marker)
        return job

    def _run(self, job: Job, work, expected: str | None = None):
        try:
            if expected and self._core.guard is not None:
                self._core.guard(expected)
            result = work(job)
        except Exception as exc:  # reported to the UI, never raised into the worker
            with job._lock:
                job.status, job.error = "error", str(exc) or type(exc).__name__
        else:
            with job._lock:
                job.status, job.result = "done", result
        finally:
            job.finished = time.time()

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def busy(self) -> bool:
        with self._lock:
            return any(job.status == "running" for job in self._jobs.values())

    def _prune(self):
        cutoff = time.time() - self.KEEP_SECONDS
        for key in [k for k, j in self._jobs.items() if j.finished and j.finished < cutoff]:
            del self._jobs[key]
