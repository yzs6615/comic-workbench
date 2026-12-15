"""UI-independent chapter workflow state calculation and auto-continuation state machine.

Designed so both the current PySide6 Workbench and any future redesigned UI can query
the exact chapter step, actionable operations, errors, and continuation transitions
without inspecting widget text or colors.
"""
from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path


def output_signature(path) -> str | None:
    """A file as an export left it: which file it is, when it was written and how big (None: no file).
    An older or other file put back under the same name does not match."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return f"{info.st_ino}:{info.st_mtime_ns}:{info.st_size}"


# How machine drafts are proofread (the web window's 校对方式; the desktop window always uses "every"):
#   "every"      逐句定稿 — every line waits to be made final, one by one;
#   "anomalies"  只看异常 — only 原文疑点 wait for the person; the other drafts can go out as they are;
#   "accept"     全按建议 — doubts take the model's suggested reading by themselves, nothing waits.
REVIEW_MODES = ("anomalies", "accept", "every")


@dataclass(frozen=True)
class Task:
    title: str
    detail: str
    button: str
    action: str


@dataclass(frozen=True)
class WorkflowSnapshot:
    progress: dict
    scan_summary: dict
    task: Task
    steps_done: tuple[bool, bool, bool, bool, bool]
    current_step_index: int | None
    blank_sources: int
    export_up_to_date: bool
    revision: tuple[int, int]
    executable_actions: tuple[str, ...]


def next_task(
    n: dict,
    *,
    running: bool = False,
    models: bool = True,
    blank: int = 0,
    draft: bool = False,
    failed: int = 0,
    needs_rescan: int = 0,
    cancelled: int = 0,
    review_mode: str = "every",
) -> Task:
    remaining = n["pages"] - n["scanned"]
    missing = n["regions"] - n["translated"]
    review = n["translated"] - n["final"]
    if running:
        return Task(f"正在识别对白，已完成 {n['scanned']}/{n['pages']} 页",
                    "自动圈出气泡并读取原文，结束后可翻译。中途停止会保留已完成的页。", "停止识别", "stop")
    if not n["pages"]:
        return Task("先加入漫画原图", "图片会按文件名排序并保存到工程。下一步，识别对白。", "导入漫画", "add")
    if remaining:
        if not models:
            return Task("还缺少本地识别模型", "用 Windows 识别下一张待处理页，或按 N 手动画框并填写原文。", "用 Windows 识别", "windows")
        if failed > 0:
            return Task(
                f"{failed} 页识别失败（共 {remaining} 页待完成）" if remaining > failed else f"{failed} 页识别失败",
                "重试待识别页。若已手工补好，打开「找对白」菜单，标记本页已核对。",
                "重试找对白",
                "scan",
            )
        if needs_rescan > 0 and remaining == needs_rescan:
            return Task(
                f"{needs_rescan} 页处理版待识别",
                "裁边或超分后的新版本尚未识别对白，已有人工对白会自动保留。",
                "自动找对白",
                "scan",
            )
        if cancelled > 0 and remaining == cancelled:
            return Task(
                f"识别已中止，还有 {remaining} 页待识别",
                "可继续为剩余页面自动找对白，已完成页面不会重复处理。",
                "继续找对白",
                "scan",
            )
        return Task(f"还有 {remaining} 页待识别", "从漫画里读出原文，已完成的页会跳过。接下来可以翻译。", "自动找对白", "scan")
    if not n["regions"]:
        return Task("未找到对白", "检查有无漏识别。按 N 可以手动画框，无字章节可直接导出。", "选择导出格式", "export")
    if blank and blank == missing:
        return Task(f"{blank} 处缺少原文", "先定位空白气泡，填写原文或识别选区，再翻译。", "定位空白气泡", "source")
    if missing:
        after = {"every": "翻译后逐句检查。", "accept": "翻译后原文疑点会自动按建议改正。"}.get(
            review_mode, "翻译后只需看模型标出的原文疑点。")
        return Task(f"还有 {missing} 句待翻译", f"先看有没有漏掉的对白，按 N 可以补画。{after}", "翻译整章", "translate")
    if n["doubts"]:
        return Task(f"{n['doubts']} 处原文存疑", "对照画面核实识别结果，再校对译文和排版。", "核对原文", "doubt")
    if review and review_mode != "every":
        doubts = ("原文疑点会自动按建议改正。" if review_mode == "accept"
                  else "原文疑点出现时才需要你过目。")
        return Task("译文已就绪，可以导出", f"{review} 句机器稿不必逐句定稿；想改哪句，点开直接改。{doubts}",
                    "选择导出格式", "export")
    if review:
        if draft:
            return Task(f"还剩 {review} 句待定稿", "在右侧改译文，画面会同步更新。按 Ctrl+Enter 确认并跳到下一句。", "定稿并继续", "confirm")
        return Task(f"{review} 句机器稿待校对", "先看一处译文。可以直接修改，也可以确认这句并继续。", "定位待校对句", "review")
    return Task("全章译文已定稿", "选择导出格式。想直接看图片，选 PNG；想做电子书，选 EPUB。", "选择导出格式", "export")


def compute_workflow_state(
    project,
    *,
    running: bool = False,
    models_available: bool = True,
    selected_bubble=None,
    last_output: Path | None = None,
    output_revision=None,
    output_files=(),
    review_mode: str = "every",
) -> WorkflowSnapshot:
    """Single source of truth for chapter progress, next task, and export freshness."""
    n = project.progress()
    scan = project.scan_summary()
    rev = project.edit_revision()
    # Outside 逐句定稿 a translated line is ready as it is; only 原文疑点 hold the chapter back.
    ready = n["final"] if review_mode == "every" else n["translated"]
    complete = bool(
        not running
        and n["pages"]
        and ready == n["regions"]
        and not n["doubts"]
        and n["scanned"] == n["pages"]
        and scan["failed"] == 0
    )
    # Exported from the chapter as it is now (nothing changed since)…
    unchanged = last_output is not None and output_revision == rev
    # …and what was written is still there: the folder, and every file the export made, as it made it.
    # output_files: (path, output_signature) pairs.
    folder = last_output is not None and last_output.is_dir()
    found = [output_signature(path) for path, _ in output_files]
    there = bool(folder and all(sig is not None for sig in found))
    present = there and all(sig == made for sig, (_, made) in zip(found, output_files))
    export_up_to_date = complete and unchanged and present
    blank = len(project.empty_sources()) if n["regions"] > n["translated"] else 0
    if complete and unchanged and there and not present:
        task = Task(
            "导出的成品被换过了",
            "工程没有改动，但上次导出的文件已被替换或改过，现在的文件不是这次导出的结果。重新导出一次即可。",
            "重新导出",
            "export",
        )
    elif complete and unchanged and not present:
        task = Task(
            "导出的成品找不到了",
            "工程没有改动，但上次导出的文件已被移走或删除。重新导出一次即可。",
            "重新导出",
            "export",
        )
    elif export_up_to_date:
        task = Task(
            f"已导出全章 {n['pages']} 页",
            "打开文件夹查看成品。要换格式，请按 Ctrl + Alt + E。",
            "打开文件夹",
            "open",
        )
    else:
        draft = bool(
            selected_bubble is not None
            and selected_bubble.translation.strip()
            and selected_bubble.translation_state == "machine"
        )
        task = next_task(
            n,
            running=running,
            models=n["scanned"] >= n["pages"] or models_available,
            blank=blank,
            draft=draft,
            failed=scan["failed"],
            needs_rescan=scan["needs_rescan"],
            cancelled=scan["cancelled"],
            review_mode=review_mode,
        )

    pages, regions = n["pages"], n["regions"]
    done = [
        pages > 0,
        pages > 0 and n["scanned"] >= pages and scan["failed"] == 0,
        regions > 0 and n["translated"] >= regions,
        regions > 0 and ready >= regions and n["doubts"] == 0,
        export_up_to_date,
    ]
    if pages and done[1] and regions == 0:
        done[2] = done[3] = True
    upcoming = next((i for i, d in enumerate(done) if not d), None)

    actions = [task.action]
    if pages and not running:
        for extra in ("scan", "translate", "review", "export"):
            if extra not in actions:
                actions.append(extra)
    return WorkflowSnapshot(
        progress=n,
        scan_summary=scan,
        task=task,
        steps_done=tuple(done),
        current_step_index=upcoming,
        blank_sources=blank,
        export_up_to_date=export_up_to_date,
        revision=rev,
        executable_actions=tuple(actions),
    )


class PendingContinuation:
    """Deferred auto-continuation controller that survives modal dialogs without polling."""

    def __init__(self):
        self.expected: str | None = None
        self.project_path: Path | None = None
        self.generation: int = 0
        self.last_error: str = ""

    @property
    def is_pending(self) -> bool:
        return self.expected is not None

    def schedule(self, expected: str, project_path: Path) -> int:
        self.generation += 1
        self.expected = expected
        self.project_path = Path(project_path)
        self.last_error = ""
        return self.generation

    def cancel(self, reason: str = ""):
        self.generation += 1
        self.expected = None
        self.project_path = None
        if reason:
            self.last_error = reason

    def evaluate(
        self,
        *,
        enabled: bool,
        project_path: Path | None,
        in_editor: bool,
        visible: bool,
        busy: bool,
        modal_active: bool,
    ) -> str:
        """Decide next state: 'none', 'cancel', 'wait_busy', 'wait_modal', or 'run'."""
        if self.expected is None:
            return "none"
        if (not enabled or project_path is None or Path(project_path) != self.project_path
                or not in_editor or not visible):
            self.cancel()
            return "cancel"
        if busy:
            return "wait_busy"
        if modal_active:
            return "wait_modal"
        return "run"

    def consume(self) -> str | None:
        expected = self.expected
        self.expected = None
        self.project_path = None
        return expected
