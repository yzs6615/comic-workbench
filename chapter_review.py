"""Chapter checks, linked rewrites and phrase suggestions in one review window."""

from pathlib import Path

from PySide6.QtCore import Qt, QStandardPaths, QSignalBlocker, QTimer
from PySide6.QtGui import QImage, QShortcut
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from canvas import BubblePreviewCanvas, _outline
from review_data import Rule, save_review, scan_lines, scan_review, settings
from variant_fit import preview_bubble


def open_review(window):
    if window.page_id is None:
        window.statusBar().showMessage("请先导入漫画，再开始整章校对。")
        return
    window.finish_role_input()
    library = window.library_path or (Path(QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.GenericDataLocation)) / "漫译工作台" / "library.sqlite3")

    def show(result):
        lines, suggestions, note = result
        if not lines:
            QMessageBox.information(window, "整章校对", "本章还没有对白。请先识别文字或手动画框。")
            return
        dialog = ReviewDialog(window.project, lines, suggestions, note, window)
        try:
            dialog.exec()
            if dialog.saved:
                selected = window.selected_id
                window.reload_pages(window.page_id)
                if selected is not None:
                    window.select_region(selected)
            if dialog.export_requested:
                window.choose_export()
            elif dialog.destination:
                window.go_to_line(*dialog.destination)
            elif dialog.saved:
                window.statusBar().showMessage("校改已保存，可继续校对或导出。")
        finally:
            dialog.deleteLater()

    window.run_job("正在检查整章…", lambda project, progress: scan_review(project, progress, library), show)


def label(text="", style=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    if style:
        widget.setObjectName(style)
    return widget


def button(text, callback):
    widget = QPushButton(text)
    widget.setAutoDefault(False)
    widget.clicked.connect(callback)
    return widget


def combo():
    box = QComboBox()
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(8)
    return box


class Pane(QFrame):
    def __init__(self, project, first, theme):
        super().__init__()
        self.project = project
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.heading = label(style="paneTitle")
        self.canvas = BubblePreviewCanvas(first)
        self.canvas.set_theme(theme)
        self.canvas.setMinimumSize(150, 100)
        self.source = label()
        self.source.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.source.setMaximumHeight(46)
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("在这里补上译文，预览会同步更新")
        self.editor.setFixedHeight(78)
        self.editor.textChanged.connect(self.preview)
        self.fit = label()
        layout.addWidget(self.heading)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.source)
        layout.addWidget(self.editor)
        layout.addWidget(self.fit)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.render)

    def load(self, line, title, original=False, *, snapshot=None, bubbles=None):
        self.timer.stop()
        if bubbles is not None:
            self.bubbles = list(bubbles)
        else:
            self.bubbles = self.project.bubbles(line.page_id)
        if snapshot is not None:
            self.bubble = snapshot
            self.bubbles = [snapshot if b.id == snapshot.id else b for b in self.bubbles]
        else:
            self.bubble = next(b for b in self.bubbles if b.id == line.id)
        self.original = original
        b = self.bubble
        self.heading.setText(f"{title}   ·   {line.location}")
        self.source.setText(f"{b.speaker or '说话人待定'}   {b.source}" if not original else "原文")
        self.source.setToolTip(b.source)
        self.canvas.focus_area = _outline(b.points).boundingRect()
        self.canvas.set_page(QImage.fromData(self.project.image_bytes(line.page_id)), [] if original else self.bubbles)
        if not original and self.project.sound_effect_layer_visible(line.page_id):
            self.canvas.set_sound_effects(self.project.sound_effects(line.page_id))
        with QSignalBlocker(self.editor):
            self.editor.setReadOnly(original)
            self.editor.setPlainText(b.source if original else b.translation)
        self.render()

    def preview(self):
        self.timer.start(130)

    def render(self):
        if self.original:
            self.fit.setText("原图 · 滚轮缩放，拖动查看")
            return
        b = self.bubble
        draft = self.editor.toPlainText()
        changed = draft != b.translation
        if changed:
            b = preview_bubble(b, draft)
        self.canvas.set_bubbles([b if r.id == b.id else r for r in self.bubbles])
        fit = self.canvas.lettering_fit(b.id)
        info = "待翻译" if not draft.strip() else "生成字层"
        if fit:
            info = f"{fit.pixels} px · {fit.lines} 行" if fit.complete else "排不下，请精简译文"
        if changed and self.bubble.gen_mode == "generated":
            info += " · 保存会改用本地嵌字"
        self.fit.setText(info)


class ReviewDialog(QDialog):
    def __init__(self, project, lines, suggestions, note, parent=None):
        super().__init__(parent)
        self.project, self.lines, self.suggestions = project, lines, suggestions
        self.pairs, self.rules = settings(project)
        self.saved, self.destination, self.current = False, None, None
        self.export_requested = False
        self.setWindowTitle("整章校对与跨页回改")
        screen = self.screen().availableGeometry()
        self.resize(min(1140, screen.width() - 36), min(780, screen.height() - 60))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(10)
        self.summary = label(style="paneTitle")
        outer.addWidget(self.summary)
        body = QHBoxLayout()
        body.setSpacing(18)
        outer.addLayout(body, 1)
        sidebar = QWidget()
        sidebar.setFixedWidth(226)
        nav = QVBoxLayout(sidebar)
        nav.setContentsMargins(0, 0, 0, 0)
        self.filter = combo()
        self.filter.addItems(["优先处理", "全部对白", "跨页关联", "前章建议", "已记住的译法"])
        self.search = QLineEdit()
        self.search.setPlaceholderText("查原文、译文或角色")
        self.list = QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setSpacing(2)
        self.list.setStyleSheet("QListWidget::item {padding: 7px 5px; border-radius: 5px;}")
        nav.addWidget(self.filter)
        nav.addWidget(self.search)
        nav.addWidget(self.list, 1)
        nav.addWidget(label(note, "sectionCaption"))
        body.addWidget(sidebar)

        workspace = QVBoxLayout()
        body.addLayout(workspace, 1)
        self.reason = label()
        self.reason.setMaximumHeight(46)
        workspace.addWidget(self.reason)
        link = QHBoxLayout()
        self.partner = combo()
        self.partner.addItem("单句校对 · 选择另一句并排回改", None)
        self.secret = QLineEdit()
        self.secret.setPlaceholderText("谜底词，避免在铺垫中出现")
        link.addWidget(QLabel("关联揭晓句"))
        link.addWidget(self.partner, 3)
        link.addWidget(self.secret, 2)
        workspace.addLayout(link)
        panes = QHBoxLayout()
        panes.setSpacing(14)
        first = next(iter(lines.values()))
        bubble = project.bubbles(first.page_id)[0]
        theme = getattr(parent, "theme_name", "day")
        self.left, self.right = (Pane(project, bubble, theme) for _ in range(2))
        panes.addWidget(self.left, 1)
        panes.addWidget(self.right, 1)
        workspace.addLayout(panes, 1)
        self.choices = combo()
        self.insert = button("插入建议", self.insert_wording)
        hints = QHBoxLayout()
        hints.addWidget(self.choices, 1)
        hints.addWidget(self.insert)
        workspace.addLayout(hints)
        memory = QHBoxLayout()
        self.scope = combo()
        self.scope.addItems(["仅改当前对白", "记住双方称呼", "整部作品通用"])
        self.phrase = QLineEdit()
        self.phrase.setPlaceholderText("原文中的词句")
        self.wording = QLineEdit()
        self.wording.setPlaceholderText("对应译法")
        memory.addWidget(self.scope, 4)
        memory.addWidget(self.phrase, 3)
        memory.addWidget(self.wording, 3)
        workspace.addLayout(memory)
        self.message = label()
        msg_row = QHBoxLayout()
        msg_row.addWidget(self.message, 1)
        self.reload_button = button("重新载入最新", lambda: self.reload_current(keep_draft=False))
        self.reload_button.hide()
        self.keep_draft_button = button("保留当前草稿", lambda: self.reload_current(keep_draft=True))
        self.keep_draft_button.hide()
        msg_row.addWidget(self.reload_button)
        msg_row.addWidget(self.keep_draft_button)
        workspace.addLayout(msg_row)
        footer = QHBoxLayout()
        footer.addWidget(button("关闭", self.reject))
        footer.addWidget(button("回画布定位", self.locate))
        footer.addWidget(button("导出整章…", self.request_export))
        footer.addStretch()
        footer.addWidget(button("下一句", self.advance))
        self.save_button = button("保存并继续", self.save)
        self.save_button.setToolTip("保存修改并跳到下一句  Ctrl+Enter")
        for key in ("Ctrl+Enter", "Ctrl+Return"):
            QShortcut(key, self).activated.connect(self.save)
        self.save_button.setProperty("primary", True)
        footer.addWidget(self.save_button)
        outer.addLayout(footer)
        self.filter.currentIndexChanged.connect(self.filter_list)
        self.search.textChanged.connect(self.filter_list)
        self.list.currentRowChanged.connect(self.choose)
        self.partner.currentIndexChanged.connect(self.change_pair)
        self.scope.currentIndexChanged.connect(self.change_scope)
        self.secret.textChanged.connect(self.guidance)
        self.left.editor.textChanged.connect(self.guidance)
        self.right.editor.textChanged.connect(self.guidance)
        self.collect()
        self.filter_list()

    def collect(self):
        self.hints = {line.id: [s for s in self.suggestions if s.matches(line)] for line in self.lines.values()}
        self.issues = {}
        for line in self.lines.values():
            issues = list(line.issues)
            if line.id in self.pairs:
                reveal, secret = self.pairs[line.id]
                if reveal in self.lines and secret and secret in line.target:
                    issues.append((1, f"铺垫出现谜底「{secret}」"))
            if self.hints[line.id]:
                issues.append((4, "有前章建议"))
            self.issues[line.id] = [text for _, text in sorted(issues)]

    def filter_list(self, *_):
        mode = self.filter.currentIndex()
        query = self.search.text().strip().casefold()
        rows = list(self.lines.values())
        if mode == 0:
            rows.sort(key=lambda line: min((p for p, _ in line.issues), default=4 if self.issues[line.id] else 5))
        allowed = (self.lines, self.lines, self.pairs, self.hints, self.rules)[mode]
        with QSignalBlocker(self.list):
            self.list.clear()
            for line in rows:
                if line.id not in allowed or (mode == 3 and not self.hints[line.id]):
                    continue
                if query not in " ".join((line.source, line.target, line.speaker, line.listener)).casefold():
                    continue
                issues = self.issues[line.id]
                desc = issues[0] if issues else "已检查"
                value = " ".join((line.target.strip() or line.source).split())
                width = self.list.width() - 41 if self.isVisible() else 175
                metrics = self.list.fontMetrics()
                title = metrics.elidedText(f"{line.location}    {desc}", Qt.TextElideMode.ElideRight, width)
                excerpt = metrics.elidedText(value, Qt.TextElideMode.ElideRight, width)
                item = QListWidgetItem(f"{title}\n{excerpt}")
                item.setData(Qt.ItemDataRole.UserRole, line.id)
                item.setToolTip(" · ".join(issues) + "\n" + value)
                self.list.addItem(item)
            if self.current:
                self.select_current()
        if self.list.count() and self.list.currentRow() < 0 and (not self.current or self.state() == self.baseline):
            self.list.setCurrentRow(0)
        count = sum(bool(items) for items in self.issues.values())
        if self.list.count():
            self.summary.setText(f"整章校对     {len(self.lines)} 句   ·   {count} 句待核对   ·   当前列表 {self.list.count()} 句")
        else:
            self.summary.setText("没有符合条件的对白，请更换筛选或清空搜索。右侧仍保留当前草稿。")

    def select_current(self):
        with QSignalBlocker(self.list):
            for i in range(self.list.count()):
                if self.list.item(i).data(Qt.ItemDataRole.UserRole) == self.current:
                    self.list.setCurrentRow(i)
                    return

    def choose(self, row):
        if row < 0:
            return
        ident = self.list.item(row).data(Qt.ItemDataRole.UserRole)
        if self.current and not self.allow_discard():
            self.select_current()
            return
        self.load(ident)

    def load(self, ident):
        self.current = ident
        self.reload_button.hide()
        self.keep_draft_button.hide()
        line = self.lines[ident]
        self._anchor_bubbles = self.project.bubbles(line.page_id)
        self._anchor_snapshot = next(b for b in self._anchor_bubbles if b.id == ident)
        self._baseline_rule = self.rules.get(ident)
        self._baseline_pair = self.pairs.get(ident)
        text = "   ·   ".join(self.issues[ident]) or "未发现明显问题，可核对原图并润色译文。"
        self.reason.setText(text)
        self.reason.setToolTip(text)
        reveal, secret = self._baseline_pair or (None, "")
        self.hidden_link = reveal is not None and reveal not in self.lines
        with QSignalBlocker(self.partner):
            self.partner.clear()
            if self.hidden_link:
                self.partner.addItem("保留关联 · 揭晓句已删除或在其他版本", None)
            self.partner.addItem("单句校对 · 选择另一句并排回改", None)
            for other in self.lines.values():
                if other.id == ident:
                    continue
                excerpt = " ".join((other.target or other.source).split())[:24]
                self.partner.addItem(f"{other.location}   {excerpt}", other.id)
            self.partner.setCurrentIndex(max(0, self.partner.findData(reveal)))
        self.load_pair(preserve_anchor=True)
        self.secret.setText(secret)
        rule = self._baseline_rule
        self.scope.setCurrentIndex((1 if rule.by_role else 2) if rule else 0)
        self.change_scope()
        self.phrase.setText(rule.phrase if rule else "")
        self.wording.setText(rule.wording if rule else "")
        self.choices.clear()
        for hint in self.hints[ident]:
            scope = f"{hint.speaker} → {hint.listener}" if hint.rule.by_role else "全作品"
            desc = f"{hint.rule.phrase} → {hint.rule.wording}   ·   {scope}   ·   {hint.origin}"
            self.choices.addItem(desc)
            self.choices.setItemData(self.choices.count() - 1, desc, Qt.ItemDataRole.ToolTipRole)
        self.choices.setVisible(bool(self.hints[ident]))
        self.insert.setVisible(bool(self.hints[ident]))
        self.insert.setToolTip("在译文光标处插入建议，或替换选中内容。保存前可用 Ctrl+Z 撤销。")
        self.save_button.setText("定稿并继续" if self.main.bubble.translation_state == "machine" else "保存并继续")
        self.baseline = self.state()
        self.guidance()

    def load_pair(self, *, preserve_anchor=True):
        line = self.lines[self.current]
        self.second = self.partner.currentData()
        self.secret.setEnabled(bool(self.second))
        anchor_snap = self._anchor_snapshot if preserve_anchor else None
        anchor_bubbles = self._anchor_bubbles if preserve_anchor else None
        if self.second:
            self.left.load(line, "铺垫", False, snapshot=anchor_snap, bubbles=anchor_bubbles)
            self.right.load(self.lines[self.second], "揭晓")
        else:
            self.left.load(line, "原图", True, snapshot=anchor_snap, bubbles=anchor_bubbles)
            self.right.load(line, "译图", False, snapshot=anchor_snap, bubbles=anchor_bubbles)

    @property
    def main(self):
        return self.left if self.second else self.right

    def change_pair(self):
        if self.second and self.right.editor.toPlainText() != self.right.bubble.translation:
            if not self.allow_discard():
                with QSignalBlocker(self.partner):
                    self.partner.setCurrentIndex(self.partner.findData(self.second))
                return
        draft = self.main.editor.toPlainText()
        self.load_pair(preserve_anchor=True)
        self.main.editor.setPlainText(draft)
        self.guidance()

    def change_scope(self):
        remember = bool(self.scope.currentIndex())
        self.phrase.setEnabled(remember)
        self.wording.setEnabled(remember)
        if remember and not self.phrase.text():
            self.phrase.setText(self.main.bubble.source)
            self.wording.setText(self.main.editor.toPlainText())
        self.guidance()

    def guidance(self):
        draft = self.main.editor.toPlainText()
        secret = self.secret.text().strip()
        partner_pair = self.pairs.get(self.second) if self.second else None
        partner_secret = partner_pair[1] if partner_pair else ""
        if self.second and secret and secret in draft:
            text = "铺垫提前出现谜底，请改写左侧译文。"
        elif self.second and partner_secret and partner_secret in self.right.editor.toPlainText():
            text = f"右侧对白是另一组关联的铺垫，提前出现谜底「{partner_secret}」，请改写右侧译文。"
        elif self.second:
            text = "左侧保留悬念，右侧揭晓谜底。两句一起保存，记忆范围只针对左句。"
        elif self.scope.currentIndex():
            text = "只保留要记住的原词和译法。后续章节仅提示，需手动采纳。"
        else:
            text = "修改右侧译文后保存。需要改角色、原文或排版时，请回画布定位。"
        self.message.setText(text)

    def insert_wording(self):
        suggestion = self.hints[self.current][self.choices.currentIndex()]
        self.main.editor.insertPlainText(suggestion.rule.wording)
        self.main.editor.setFocus()

    def state(self):
        return (self.partner.currentIndex(), self.second, self.left.editor.toPlainText(), self.right.editor.toPlainText(),
                self.secret.text(), self.scope.currentIndex(), self.phrase.text(), self.wording.text())

    def allow_discard(self):
        if self.state() == self.baseline:
            return True
        return QMessageBox.question(self, "未保存的修改", "放弃未保存的修改并继续？",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def reject(self):
        if self.allow_discard():
            super().reject()

    def request_export(self):
        if self.state() != self.baseline:
            self.message.setText("请先保存本次修改，再导出整章。")
            return
        self.export_requested = True
        self.accept()

    def locate(self):
        if self.allow_discard():
            self.destination = (self.lines[self.current].page_id, self.current)
            self.accept()

    def advance(self):
        if self.list.count():
            self.list.setCurrentRow((self.list.currentRow() + 1) % self.list.count())

    def reload_current(self, *, keep_draft: bool = False):
        """Rebase only local edits. Unchanged fields must come from the latest snapshot."""
        saved_main = self.main.editor.toPlainText()
        saved_right = self.right.editor.toPlainText() if self.second else None
        main_changed = saved_main != self.main.bubble.translation
        right_changed = self.second is not None and saved_right != self.right.bubble.translation
        saved_second = self.second
        saved_secret = self.secret.text()
        saved_scope = self.scope.currentIndex()
        saved_phrase = self.phrase.text()
        saved_wording = self.wording.text()
        pair_changed = self.state()[:2] != self.baseline[:2] or saved_secret != self.baseline[4]
        rule_changed = self.state()[5:] != self.baseline[5:]
        active = {bid for _, bid, _ in self.project.line_order()}
        if self.current not in active or (saved_second and saved_second not in active):
            self.message.setText("对白已删除或已切换页面版本。请先复制需要的草稿，再重新打开整章校对。")
            return
        pairs, rules = settings(self.project)
        remote_pair = pairs.get(self.current)
        remote_rule = rules.get(self.current)
        pair_conflict = remote_pair != self._baseline_pair
        rule_conflict = remote_rule != self._baseline_rule
        if keep_draft and right_changed and pair_conflict and (not remote_pair or remote_pair[0] != saved_second):
            self.message.setText("关联对象已变更。请先复制右侧草稿，再重新载入，避免写入另一句。")
            return
        self.pairs, self.rules = pairs, rules
        metadata = self.project.translation_metadata()
        glossary = metadata["glossary"]
        ref_lang = metadata.get("reference_language", "")
        pages = {self.lines[k].page_id: self.lines[k].page for k in (self.current, self.second) if k and k in self.lines}
        for page_id, number in pages.items():
            for line in scan_lines(self.project, page_id, number, glossary, reference_language=ref_lang):
                self.lines[line.id] = line
        self.collect()
        self.load(self.current)
        if keep_draft:
            if pair_changed and not pair_conflict:
                index = self.partner.findData(saved_second) if saved_second else int(self.hidden_link)
                with QSignalBlocker(self.partner):
                    self.partner.setCurrentIndex(max(0, index))
                self.load_pair(preserve_anchor=True)
                self.secret.setText(saved_secret)
            if main_changed:
                self.main.editor.setPlainText(saved_main)
            if right_changed and self.second == saved_second:
                self.right.editor.setPlainText(saved_right)
            if rule_changed and not rule_conflict:
                self.scope.setCurrentIndex(saved_scope)
                self.phrase.setText(saved_phrase)
                self.wording.setText(saved_wording)
            if pair_conflict or rule_conflict:
                self.message.setText("已保留修改过的译文。关联和记忆规则有变更，已采用最新设置，请核对后保存。")
            else:
                self.message.setText("已同步最新基准并保留当前草稿，核对无误后可重新保存。")
        else:
            self.filter_list()
            self.message.setText("已载入最新内容。")

    def save(self):
        mode = self.scope.currentIndex()
        rule = Rule(self.phrase.text().strip(), self.wording.text().strip(), mode == 1) if mode else None
        partner = self.right.bubble if self.second else None
        i = self.list.currentRow() + 1
        following = self.list.item(i).data(Qt.ItemDataRole.UserRole) if i < self.list.count() else None
        try:
            save_review(self.project, self.main.bubble, self.main.editor.toPlainText(), rule,
                        partner=partner, other_text=self.right.editor.toPlainText(), secret=self.secret.text(),
                        preserve_link=self.hidden_link and self.partner.currentIndex() == 0, confirm=True,
                        expected_rule=self._baseline_rule, expected_pair=self._baseline_pair)
            self.saved = True
            self.pairs, self.rules = settings(self.project)
            metadata = self.project.translation_metadata()
            glossary = metadata["glossary"]
            ref_lang = metadata.get("reference_language", "")
            pages = {self.lines[k].page_id: self.lines[k].page for k in (self.current, self.second) if k}
            for page_id, number in pages.items():
                for line in scan_lines(self.project, page_id, number, glossary, reference_language=ref_lang):
                    self.lines[line.id] = line
        except Exception as exc:
            text = str(exc)
            self.message.setText(text)
            if any(word in text for word in ("变化", "变更", "刷新", "重新载入")):
                self.reload_button.show()
                self.keep_draft_button.show()
            return
        self.reload_button.hide()
        self.keep_draft_button.hide()
        self.current = following or self.current
        self.collect()
        self.load(self.current)
        self.filter_list()
        self.message.setText("已保存，继续核对下一句。" if following else "已保存，已到列表末尾。")
