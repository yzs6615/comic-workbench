"""Chapter guidance. Only explicit actions may submit translations or export files."""
import sqlite3
from PySide6.QtCore import QDateTime, QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent
from PySide6.QtWidgets import QApplication, QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
from auto_dialogue import missing_models
from exports import export_folder
from workflow_service import PendingContinuation, Task, compute_workflow_state, next_task


class TaskButton(QPushButton):
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return) and not event.modifiers():
            if not event.isAutoRepeat():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)


class Guide(QFrame):
    def __init__(self, window):
        super().__init__()
        self.setObjectName("chapterGuide")
        row = QHBoxLayout(self)
        row.setContentsMargins(18, 7, 16, 7)
        row.setSpacing(14)
        self.title, self.detail = QLabel(), QLabel()
        self.title.setObjectName("taskTitle")
        self.detail.setObjectName("taskDetail")
        self.detail.setWordWrap(True)
        text = QVBoxLayout()
        text.setSpacing(1)
        text.addWidget(self.title)
        text.addWidget(self.detail)
        row.addLayout(text, 1)
        self.chain = QCheckBox("自动接续")
        self.chain.setToolTip("导入后在本机识别，自动打开翻译设置。确认翻译并完成后，自动检查全章。不会自动发送或导出。")
        self.chain.toggled.connect(window.home.chain.setChecked)
        window.home.chain.toggled.connect(self.chain.setChecked)
        self.chain.toggled.connect(lambda on: on and window.auto_import_action.setChecked(True))
        self.chain.toggled.connect(lambda on: not on and window.cancel_continuation())
        window.auto_import_action.toggled.connect(lambda on: not on and self.chain.setChecked(False))
        row.addWidget(self.chain)
        self.check = QPushButton("整章检查")
        self.check.setToolTip("检查漏译、用词和排版，跨页对照与回改")
        self.check.clicked.connect(window.review_chapter)
        self.main = TaskButton()
        self.main.setObjectName("nextTask")
        self.main.clicked.connect(window.run_next)
        for button in (self.check, self.main):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumHeight(34)
            row.addWidget(button)

    def show_task(self, task, active):
        changed = getattr(self, "action", None) != task.action
        self.action = task.action
        step = {"add": 1, "windows": 2, "scan": 2, "stop": 2, "translate": 3,
                "source": 3, "doubt": 4, "review": 4, "confirm": 4, "export": 5, "open": 5}[task.action]
        self.title.setText(f"第 {step} 步    {task.title}")
        self.detail.setText(task.detail)
        self.main.setText(task.button)
        self.main.setAccessibleName(task.button)
        self.main.setToolTip(f"{task.detail}（F6 定位此按钮，回车执行）")
        self.main.setAccessibleDescription(f"{self.title.text()}。{task.detail}")
        if changed and self.isVisible() and QAccessible.isActive():
            QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(self, f"{task.title}。{task.button}，按 F6 定位。"))
        self.check.setEnabled(active and task.action != "stop")

    def set_theme(self, mode, large=False):
        night = mode == "night"
        background, ink, muted, accent, hover, on = (
            ("#2E202A", "#FFF3F8", "#D7BDCE", "#FF92CC", "#FFADD9", "#28111F") if night else
            ("#30251F", "#FFF9F2", "#E3D5C9", "#FFB582", "#FFCBAB", "#391A0D"))
        self.setStyleSheet(f"""
            QFrame#chapterGuide {{ background:{background}; }}
            QLabel#taskTitle {{ font-size:{18 if large else 16}px; font-weight:700; color:{ink}; background:transparent; }}
            QLabel#taskDetail, QCheckBox {{ font-size:{16 if large else 14}px; color:{muted}; background:transparent; }}
            QPushButton {{ background:transparent; border:1px solid #87756B; color:{ink};
                           padding:4px 15px; border-radius:7px; font-weight:600; }}
            QPushButton:hover {{ border-color:{accent}; color:{accent}; }}
            QPushButton:disabled {{ color:#AC9D96; border-color:#675651; }}
            QPushButton#nextTask {{ background:{accent}; color:{on}; border:0; }}
            QPushButton#nextTask:hover {{ background:{hover}; }}
            QPushButton:focus {{ border:2px solid {ink}; text-decoration:underline; }}
            QPushButton#nextTask:focus {{ border:2px solid {on}; text-decoration:underline; }}
        """)


class _ModalWatcher(QObject):
    """Wakes pending auto-continuation when an active modal dialog closes, with zero polling."""

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self._installed = False

    def arm(self):
        app = QApplication.instance()
        if app is not None and not self._installed:
            app.installEventFilter(self)
            self._installed = True

    def disarm(self):
        app = QApplication.instance()
        if app is not None and self._installed:
            app.removeEventFilter(self)
            self._installed = False

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Hide, QEvent.Type.Close, QEvent.Type.WindowDeactivate):
            if isinstance(obj, QObject) and obj is not self.owner:
                QTimer.singleShot(0, self.owner, self.owner.resume_pending_continuation)
        return False


class ChapterWorkflow:
    def _continuation(self) -> PendingContinuation:
        if not hasattr(self, "_pending_continuation"):
            self._pending_continuation = PendingContinuation()
        return self._pending_continuation

    def _modal_watcher(self) -> _ModalWatcher:
        if not hasattr(self, "_continuation_watcher"):
            self._continuation_watcher = _ModalWatcher(self)
        return self._continuation_watcher

    def cancel_continuation(self, reason: str = ""):
        self._continuation().cancel(reason)
        self._modal_watcher().disarm()

    def workflow_snapshot(self):
        if self.project is None:
            return None
        return compute_workflow_state(
            self.project,
            running=bool(self.auto_job),
            models_available=not missing_models(),
            selected_bubble=self.current_region(),
            last_output=getattr(self, "last_output", None),
            output_revision=getattr(self, "output_revision", None),
        )

    def fit_header(self, width):
        compact = width < 1170
        if self.palette_button.property("compact") != compact:
            self.palette_button.setProperty("compact", compact)
            self.palette_button.setStyleSheet("QToolButton#paletteButton {min-width:22px; padding:6px;}" if compact else "")
        self.palette_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly if compact
                                              else Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.flow_bar.layout().setSpacing(12 if compact else 20)
        if self.project:
            available = min(250, max(62, width - (790 if compact else 1060)))
            self.project_title.setText(self.project_title.fontMetrics().elidedText(
                self.project.path.stem, Qt.TextElideMode.ElideMiddle, available))

    def review_chapter(self):
        if self.project and self.page_id is not None and not self.job and not self.auto_job:
            from chapter_review import open_review
            open_review(self)
        elif self.auto_job:
            self.statusBar().showMessage("识别结束后即可检查全章。")

    def chapter_task(self, n=None):
        snap = self.workflow_snapshot()
        return snap.task if snap is not None else next_task({"pages": 0, "scanned": 0, "regions": 0, "translated": 0, "final": 0, "doubts": 0})

    def run_next(self):
        if not self.project or self.job:
            return
        if hasattr(self, "flow_timer") and self.flow_timer.isActive():
            self.flow_timer.stop()
            self.update_flow()
        task = self.chapter_task()
        if task.action != self.guide.action or (task.action == "confirm" and self.selected_id != self.guide.draft_id):
            self.update_flow()
            return
        if task.action == "source":
            self.go_to_line(*self.project.empty_sources()[0])
            self.source.setFocus()
        elif task.action == "windows":
            pending = self.project.unscanned_pages()
            if pending:
                if self.page_id not in pending:
                    self.go_to_page(pending[0])
                self.start_ocr(False)
        elif task.action == "export":
            self.choose_export()
        else:
            {"open": self.open_export_folder, "add": self.import_images,
             "scan": self.flow_find, "stop": self.stop_auto_dialogue, "translate": self.translate_dialog,
             "review": self.next_review, "confirm": self.confirm_and_next,
             "doubt": self.next_source_check}[task.action]()

    def continue_workflow(self, expected):
        """Queue auto-continuation; waits safely for modal dialogs and clears on cancel/switch."""
        if not self.guide.chain.isChecked() or self.project is None:
            self.cancel_continuation()
            return
        self._continuation().schedule(expected, self.project.path)
        QTimer.singleShot(0, self, self.resume_pending_continuation)

    def resume_pending_continuation(self):
        cont = self._continuation()
        decision = cont.evaluate(
            enabled=bool(hasattr(self, "guide") and self.guide.chain.isChecked()),
            project_path=self.project.path if self.project is not None else None,
            in_editor=self.adds_to_current(),
            visible=self.isVisible(),
            busy=bool(self.auto_job or self.job),
            modal_active=bool(QApplication.activeModalWidget()),
        )
        if decision in ("none", "cancel"):
            self._modal_watcher().disarm()
            return
        if decision == "wait_busy":
            self._modal_watcher().disarm()
            return
        if decision == "wait_modal":
            self._modal_watcher().arm()
            return
        self._modal_watcher().disarm()
        expected = cont.consume()
        if not expected or self.project is None:
            return
        task = self.chapter_task()
        if expected == "translate" and task.action == "translate":
            self.translate_dialog()
        elif expected == "check" and task.action in ("doubt", "review", "confirm", "export"):
            self.review_chapter()

    def schedule_flow(self):
        if hasattr(self, "flow_timer"):
            self.flow_timer.start()

    def update_flow(self):
        steps = self.flow_bar.steps
        if self.project is None:
            for step, caption in zip(steps, ("拖进图片或文件夹", "", "", "", "")):
                step.set_progress(caption, "todo")
            steps[0].set_progress("拖进图片或文件夹", "next", 0, "导入漫画图片（Ctrl+I），也可以直接拖进窗口")
            return
        try:
            snap = self.workflow_snapshot()
            self.pages_list.set_states(self.project.page_overview(include_scan_status=True))
        except sqlite3.ProgrammingError:      # the project was closed meanwhile
            return
        n = snap.progress
        self._last_flow_revision = snap.revision
        self.guide.draft_id = self.selected_id
        self.guide.show_task(snap.task, bool(n["pages"]))
        pages, regions = n["pages"], n["regions"]
        done = list(snap.steps_done)
        upcoming = snap.current_step_index
        state = lambda i: "done" if done[i] else "next" if i == upcoming else "todo"
        folder = export_folder(self.project.path)
        exported = ""
        if folder.is_dir() and any(folder.iterdir()):
            exported = "上次 " + QDateTime.fromSecsSinceEpoch(int(folder.stat().st_mtime)).toString("M月d日 HH:mm")
        steps[0].set_progress(f"{pages} 页" if pages else "拖进图片或文件夹", state(0), 1.0 if pages else 0,
                              "点按导入更多图片（Ctrl+I）；▾ 里有导入文件夹、粘贴截图")
        failed = snap.scan_summary["failed"]
        scan_caption = f"{failed} 页失败" if failed else (f"{n['scanned']}/{pages} 页" if not done[1] else f"共 {regions} 处")
        steps[1].set_progress(scan_caption,
                              state(1), n["scanned"] / pages if pages else 0,
                              "自动识别还没完成的页面。菜单里可以重试或标记本页已人工核对")
        steps[2].set_progress(f"{n['translated']}/{regions} 处" if regions else "等待对白", state(2),
                              n["translated"] / regions if regions else 0,
                              "点按翻译对白；▾ 里有章节资料、翻译记录")
        review = f"{n['final']}/{regions} 定稿" if regions else "等待译文"
        if n["doubts"]:
            review = f"{n['doubts']} 处疑点 · " + review
        steps[3].set_progress(review, state(3), n["final"] / regions if regions else 0,
                              "点按跳到下一处要看的对白：先原文疑点，再机器草稿")
        steps[4].set_progress(("已导出" if done[4] else exported or "整章存为图片"), state(4), 0,
                              f"点按把整章存为图片，放在工程旁的「{folder.name}」文件夹（Ctrl+Shift+E）")
        self.flow_bar.update()

    def flow_find(self):
        if self.project is None:
            return
        ids = self.project.unscanned_pages()
        if ids:
            self.find_dialogue(ids)
        else:
            self.statusBar().showMessage("每一页都已找过对白。要重新找，请用「找对白 ▾」里的「重新找对白」。")
            self.find_button.show_menu()

    def next_review(self):
        """Go to the next dialogue that wants a look: open doubts first, then machine drafts."""
        if self.project is None:
            return
        if self.project.source_check_places():
            self.next_source_check()
            return
        places = self.project.review_places()
        if not places:
            left = self.project.progress()
            missing = left["regions"] - left["translated"]
            self.statusBar().showMessage(f"还有 {missing} 处没有译文，先翻译再校对。" if missing
                                         else "整章的译文都已定稿。")
            return
        self.jump_to_next(places, "待校对的机器草稿")

    def jump_to_next(self, places, label):
        """Select the first of places (page id, bubble id) after the selected dialogue, wrapping round."""
        order = {page.id: i for i, page in enumerate(self.project.pages())}
        ranked = []
        rank = {ident: i for i, (_, ident, _) in enumerate(self.project.line_order())}
        for page_id, bubble_id in places:
            ranked.append(((order[page_id], rank[bubble_id]), page_id, bubble_id))
        here = order.get(self.page_id, -1), rank.get(self.selected_id, -1)
        ranked.sort()
        _, page_id, bubble_id = next((r for r in ranked if r[0] > here), ranked[0])
        for i in range(self.pages_list.count()):
            item = self.pages_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == page_id:
                if self.pages_list.currentItem() is item:
                    self.show_page(item)
                else:
                    self.pages_list.setCurrentItem(item)
                break
        self.select_region(bubble_id)
        self.statusBar().showMessage(f"{label} {[r[2] for r in ranked].index(bubble_id) + 1}/{len(ranked)}")
