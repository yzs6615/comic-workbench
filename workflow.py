"""Chapter guidance. Only explicit actions may submit translations or export files."""
import sqlite3
from dataclasses import dataclass
from PySide6.QtCore import QDateTime, Qt, QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
from auto_dialogue import missing_models
from exports import export_folder


@dataclass(frozen=True)
class Task:
    title: str
    detail: str
    button: str
    action: str


def next_task(n, *, running=False, models=True, blank=0, draft=False):
    remaining = n["pages"] - n["scanned"]
    missing = n["regions"] - n["translated"]
    review = n["translated"] - n["final"]
    if running:
        return Task("正在本机识别对白", "逐页圈出气泡并读取原文。完成后可翻译整章。", "停止识别", "stop")
    if not n["pages"]:
        return Task("先加入漫画原图", "图片会按文件名排序并保存到工程。下一步，识别对白。", "导入漫画", "add")
    if remaining:
        if not models:
            return Task("还缺少本地识别模型", "可先用 Windows 识别本页，或按 N 手动画框并填写原文。", "识别本页", "windows")
        return Task(f"还有 {remaining} 页待识别", "自动圈出气泡并读取原文，已有对白的页面会跳过。", "自动找对白", "scan")
    if not n["regions"]:
        return Task("未找到对白", "检查有无漏识别。按 N 可以手动画框，无字章节可直接导出。", "选择导出格式", "export")
    if blank and blank == missing:
        return Task(f"{blank} 处缺少原文", "先定位空白气泡，填写原文或识别选区，再翻译。", "定位空白气泡", "source")
    if missing:
        return Task(f"还有 {missing} 句待翻译", "确认语言和翻译方式后开始。自动嵌字，保留人工译文。", "翻译整章", "translate")
    if n["doubts"]:
        return Task(f"{n['doubts']} 处原文存疑", "对照画面核实识别结果，再校对译文和排版。", "核对原文", "doubt")
    if review:
        if draft:
            return Task(f"还剩 {review} 句待定稿", "对照原文修改译文。按 Ctrl + Enter 定稿并跳到下一句。", "定稿并继续", "confirm")
        return Task(f"{review} 句机器稿待校对", "检查用词、角色和气泡排版。逐句定稿后即可导出。", "定位待校对句", "review")
    return Task("全章译文已定稿", "可先做整章检查，或选择图片、电子书和可编辑格式。", "选择导出格式", "export")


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
        window.auto_import_action.toggled.connect(lambda on: not on and self.chain.setChecked(False))
        row.addWidget(self.chain)
        self.check = QPushButton("整章检查")
        self.check.setToolTip("检查漏译、用词和排版，跨页对照与回改")
        self.check.clicked.connect(window.review_chapter)
        self.main = QPushButton()
        self.main.setObjectName("nextTask")
        self.main.clicked.connect(window.run_next)
        for button in (self.check, self.main):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumHeight(34)
            row.addWidget(button)

    def show_task(self, task, active):
        self.action = task.action
        self.title.setText(task.title)
        self.detail.setText(task.detail)
        self.main.setText(task.button + ("   →" if task.action != "stop" else ""))
        self.main.setAccessibleDescription(task.detail)
        self.check.setEnabled(active and task.action != "stop")

    def set_theme(self, mode):
        night = mode == "night"
        background, ink, muted, accent, hover, on = (
            ("#2E202A", "#FFF3F8", "#D7BDCE", "#FF92CC", "#FFADD9", "#28111F") if night else
            ("#30251F", "#FFF9F2", "#E3D5C9", "#FFB582", "#FFCBAB", "#391A0D"))
        self.setStyleSheet(f"""
            QFrame#chapterGuide {{ background:{background}; }}
            QLabel#taskTitle {{ font-size:15px; font-weight:700; color:{ink}; background:transparent; }}
            QLabel#taskDetail, QCheckBox {{ font-size:12px; color:{muted}; background:transparent; }}
            QPushButton {{ background:transparent; border:1px solid #87756B; color:{ink};
                           padding:4px 15px; border-radius:7px; font-weight:600; }}
            QPushButton:hover {{ border-color:{accent}; color:{accent}; }}
            QPushButton:disabled {{ color:#AC9D96; border-color:#675651; }}
            QPushButton#nextTask {{ background:{accent}; color:{on}; border:0; }}
            QPushButton#nextTask:hover {{ background:{hover}; }}
            QPushButton:focus {{ text-decoration:underline; }}
        """)


class ChapterWorkflow:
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

    def chapter_task(self, n):
        if (not self.auto_job and self.last_output and self.last_output.is_dir()
                and self.output_revision == self.project.edit_revision() and n["pages"]
                and n["final"] == n["regions"] and not n["doubts"] and n["scanned"] == n["pages"]):
            return Task(f"已导出全章 {n['pages']} 页", "打开文件夹查看成品。要换格式，请按 Ctrl + Alt + E。", "打开文件夹", "open")
        blank = len(self.project.empty_sources()) if n["regions"] > n["translated"] else 0
        selected = self.current_region()
        return next_task(n, running=bool(self.auto_job),
                         models=n["scanned"] >= n["pages"] or not missing_models(), blank=blank,
                         draft=bool(selected and selected.translation.strip() and selected.translation_state == "machine"))

    def run_next(self):
        if not self.project or self.job:
            return
        task = self.chapter_task(self.project.progress())
        if task.action != self.guide.action or (task.action == "confirm" and self.selected_id != self.guide.draft_id):
            self.update_flow()
            return
        if task.action == "source":
            self.go_to_line(*self.project.empty_sources()[0])
            self.source.setFocus()
        elif task.action == "export":
            self.choose_export()
        else:
            {"open": self.open_export_folder, "add": self.import_images, "windows": lambda: self.start_ocr(False),
             "scan": self.flow_find, "stop": self.stop_auto_dialogue, "translate": self.translate_dialog,
             "review": self.next_review, "confirm": self.confirm_and_next,
             "doubt": self.next_source_check}[task.action]()

    def continue_workflow(self, expected):
        """Never queue an action across a project switch, active dialog, or interrupted job."""
        project = self.project
        def advance():
            if (not self.guide.chain.isChecked() or project is not self.project or not self.adds_to_current()
                    or not self.isVisible() or self.auto_job or self.job or QApplication.activeModalWidget()):
                return
            task = self.chapter_task(project.progress())
            if expected == "translate" and task.action == "translate":
                self.translate_dialog()
            elif expected == "check" and task.action in ("doubt", "review", "confirm", "export"):
                self.review_chapter()
        QTimer.singleShot(0, self, advance)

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
            n = self.project.progress()
            self.pages_list.set_states(self.project.page_overview())
        except sqlite3.ProgrammingError:      # the project was closed meanwhile
            return
        self.guide.draft_id = self.selected_id
        self.guide.show_task(self.chapter_task(n), bool(n["pages"]))
        pages, regions = n["pages"], n["regions"]
        done = [pages > 0,
                pages > 0 and n["scanned"] >= pages,
                regions > 0 and n["translated"] >= regions,
                regions > 0 and n["final"] >= regions and n["doubts"] == 0,
                False]
        if pages and done[1] and regions == 0:      # pages without any dialogue need no translation
            done[2] = done[3] = True
        done[4] = self.guide.action == "open"
        upcoming = next((i for i, d in enumerate(done) if not d), None)
        state = lambda i: "done" if done[i] else "next" if i == upcoming else "todo"
        folder = export_folder(self.project.path)
        exported = ""
        if folder.is_dir() and any(folder.iterdir()):
            exported = "上次 " + QDateTime.fromSecsSinceEpoch(int(folder.stat().st_mtime)).toString("M月d日 HH:mm")
        steps[0].set_progress(f"{pages} 页" if pages else "拖进图片或文件夹", state(0), 1.0 if pages else 0,
                              "点按导入更多图片（Ctrl+I）；▾ 里有导入文件夹、粘贴截图")
        steps[1].set_progress(f"{n['scanned']}/{pages} 页" if not done[1] else f"共 {regions} 处",
                              state(1), n["scanned"] / pages if pages else 0,
                              "点按为还没找过的页面自动找对白；▾ 里可重新找、只找本页")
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
