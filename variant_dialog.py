"""Proof two local layouts at the exact same position without changing the adopted translation."""

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMenu, QPlainTextEdit, QPushButton, QRadioButton, QToolButton, QVBoxLayout,
)

from canvas import BubblePreviewCanvas
from lettering_fonts import qt_family, register_fonts
from storage import variant_short_emphasis
from translation_provider import ModelConfig, validate_config
from variant_fit import measure, preview_bubble
from variant_model import build_short_request, get_short, parse_short, review_short
from workbuddy_exchange import render_prompt


class _ReplySignals(QObject):
    arrived = Signal(str, str)


class _ShortRequest(QRunnable):
    def __init__(self, config, messages, signals):
        super().__init__()
        self.config, self.messages = config, messages
        self.signals = signals
        self.cancelled = False

    def run(self):
        try:
            reply = get_short(self.config, self.messages)
        except Exception as exc:
            if not self.cancelled:
                try:
                    self.signals.arrived.emit("", str(exc))
                except RuntimeError:
                    pass
        else:
            if not self.cancelled:
                try:
                    self.signals.arrived.emit(reply, "")
                except RuntimeError:
                    pass


def _workbuddy(parent, messages):
    box = QDialog(parent)
    box.setWindowTitle("从 WorkBuddy 获取精简候选")
    box.resize(560, 430)
    layout = QVBoxLayout(box)
    prompt = QPlainTextEdit(render_prompt(messages))
    prompt.setReadOnly(True)
    layout.addWidget(prompt)
    copy = QPushButton("复制提示，在 WorkBuddy 新任务中发送")
    copy.clicked.connect(lambda: QApplication.clipboard().setText(prompt.toPlainText()))
    layout.addWidget(copy)
    answer = QPlainTextEdit()
    answer.setPlaceholderText("将 WorkBuddy 的完整 JSON 回复粘贴在这里")
    layout.addWidget(answer)
    status = QLabel()
    layout.addWidget(status)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("试排回复")
    def submit():
        try:
            parse_short(answer.toPlainText())
        except ValueError as exc:
            status.setText(str(exc))
            return
        box.accept()
    buttons.accepted.connect(submit)
    buttons.rejected.connect(box.reject)
    layout.addWidget(buttons)
    return parse_short(answer.toPlainText()) if box.exec() else None


def _api_config(parent, current, *, title="生成精简候选", submit_text="发送并试排"):
    box = QDialog(parent)
    box.setWindowTitle(title)
    form = QFormLayout(box)
    endpoint = QLineEdit(current.base_url if current else "")
    endpoint.setPlaceholderText("兼容 Chat Completions 的服务地址")
    model = QLineEdit(current.model if current else "")
    key = QLineEdit(current.api_key if current else "")
    key.setEchoMode(QLineEdit.EchoMode.Password)
    key.setPlaceholderText("仅本次使用，本地服务可留空")
    endpoint.textChanged.connect(key.clear)
    for label, field in (("服务地址", endpoint), ("模型", model), ("API 密钥", key)):
        form.addRow(label, field)
    status = QLabel()
    form.addRow(status)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText(submit_text)
    def config():
        return ModelConfig(endpoint.text().strip(), model.text().strip(), key.text().strip())
    def submit():
        try:
            validate_config(config())
        except ValueError as exc:
            status.setText(str(exc))
            return
        box.accept()
    buttons.accepted.connect(submit)
    buttons.rejected.connect(box.reject)
    form.addRow(buttons)
    return config() if box.exec() else None


class VariantDialog(QDialog):
    def __init__(self, parent, project, bubble, model_config=None):
        super().__init__(parent)
        register_fonts()
        font = self.font()
        font.setFamilies(list(dict.fromkeys([qt_family("Noto Sans CJK SC"), *font.families()])))
        self.setFont(font)
        self.project, self.bubble, self.config = project, bubble, model_config
        self._task = None
        self._closed = False
        self._revision = 0
        self._loading = False
        with project.transaction():
            self.pair = project.translation_variants(bubble)
            self.bubbles = project.bubbles(bubble.page_id)
            self.image = QImage.fromData(project.image_bytes(bubble.page_id))
            self.metadata = project.translation_metadata()
            effects = project.sound_effects(bubble.page_id) if project.sound_effect_layer_visible(bubble.page_id) else []
        self._manual_draft = self.pair.short_manual
        self.setWindowTitle("长短译文试排")
        self.resize(850, 625)
        root = QVBoxLayout(self)
        self.proof = BubblePreviewCanvas(bubble)
        self.proof.set_page(self.image, self.bubbles)
        self.proof.set_sound_effects(effects)
        self.proof.setMinimumHeight(165)
        root.addWidget(self.proof, 3)
        self.proof_info = QLabel()
        root.addWidget(self.proof_info)
        if bubble.source.strip():
            parties = " → ".join(name for name in (bubble.speaker, bubble.listener) if name)
            source = QLabel(f"{parties}　{bubble.source}" if parties else bubble.source)
            source.setTextFormat(Qt.TextFormat.PlainText)
            source.setWordWrap(True)
            source.setToolTip(bubble.source)
            source.setMaximumHeight(60)
            root.addWidget(source)
        columns = QHBoxLayout()
        root.addLayout(columns, 2)
        self.full = QPlainTextEdit(self.pair.full)
        self.full.setReadOnly(True)
        self.short = QPlainTextEdit(self.pair.short)
        self.short.setPlaceholderText("输入精简译文，或从模型获取候选。")
        self.full_radio, self.short_radio = QRadioButton("完整译文"), QRadioButton("精简译文")
        self.full_metrics, self.short_metrics = QLabel(), QLabel()
        for button, editor, metrics in ((self.full_radio, self.full, self.full_metrics),
                                         (self.short_radio, self.short, self.short_metrics)):
            col = QVBoxLayout()
            row = QHBoxLayout()
            row.addWidget(button)
            row.addStretch(1)
            row.addWidget(metrics)
            col.addLayout(row)
            col.addWidget(editor)
            columns.addLayout(col, 1)
        self.short_radio.setChecked(self.pair.active == "short")
        self.full_radio.setChecked(self.pair.active != "short")
        self.review_note = QLabel()
        self.review_note.setWordWrap(True)
        self.review_note.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.review_note)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.status)
        row = QHBoxLayout()
        self.generate = QToolButton()
        self.generate.setText("生成精简候选")
        self.generate.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.generate)
        menu.addAction("模型 API…", lambda: self.request_candidate(True))
        menu.addAction("WorkBuddy 桌面对话…", lambda: self.request_candidate(False))
        self.generate.setMenu(menu)
        row.addWidget(self.generate)
        self.save = QPushButton("仅保存精简候选")
        self.save.clicked.connect(self.save_candidate)
        row.addWidget(self.save)
        row.addStretch(1)
        self.adopt = QPushButton("采用预览版本")
        self.adopt.setProperty("primary", True)
        self.adopt.clicked.connect(self.adopt_preview)
        row.addWidget(self.adopt)
        close = QPushButton("关闭")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        root.addLayout(row)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(90)
        self.timer.timeout.connect(self.refresh)
        self.short.textChanged.connect(self.edited)
        self.full_radio.toggled.connect(self.refresh)
        self.refresh()

    def edited(self):
        if self._loading:
            return
        self._revision += 1
        self._manual_draft = True
        self.short_radio.setChecked(True)
        self.timer.start()
        self.update_buttons()

    def update_buttons(self):
        text = self.short.toPlainText()
        has_text = bool(text.strip())
        changed = has_text and text != self.pair.short
        self.save.setEnabled(changed)
        active_text = text if self.short_radio.isChecked() else self.pair.full
        chosen = "short" if self.short_radio.isChecked() else "full"
        self.adopt.setEnabled(bool(active_text.strip() and (self.pair.active != chosen or
                                                            self.bubble.translation != active_text)))
        protected = self.pair.short_manual or (changed and self._manual_draft)
        self.generate.setEnabled(self._task is None and not protected)
        self.generate.setToolTip("已保护人工精简稿，可继续手动校改。" if protected else "生成后仅在本窗口试排。")

    def refresh(self, *_):
        full = preview_bubble(self.bubble, self.pair.full, self.pair.full_emphasis)
        draft = self.short.toPlainText()
        short_marks = (self.pair.short_emphasis if draft == self.pair.short else
                       variant_short_emphasis(self.pair, draft, manual=self._manual_draft))
        short = preview_bubble(self.bubble, draft, short_marks)
        use_short = self.short_radio.isChecked()
        candidate = short if use_short else full
        self.proof.set_bubbles([candidate if b.id == self.bubble.id else b for b in self.bubbles])
        for box, label in ((full, self.full_metrics), (short, self.short_metrics)):
            fit = measure(box, self.image.rect()) if box.translation.strip() else None
            label.setText((f"{fit.pixels} px · {fit.lines} 行" if fit.complete else "未能完整排入")
                          if fit else "—")
        state = {"machine": "机器草稿", "manual": "人工编辑", "confirmed": "已确认"}.get(self.bubble.translation_state, "")
        active = "完整稿" if self.pair.active == "full" else "精简稿"
        labels = [f"当前采用：{active}", state]
        if self.pair.short_manual:
            labels.append("人工精简稿受保护")
        if self.pair.short_stale:
            labels.append("原文、完整稿或角色有变化，请复核短稿")
        if self.pair.active == "short" and self.pair.short != self.bubble.translation:
            labels.append("新候选尚未采用")
        if self.bubble.gen_mode == "generated":
            labels.append("以下字号和行数来自本地试排")
        self.proof_info.setText(" · ".join(filter(None, labels)))
        risks = review_short(self.pair.full, short.translation, self.bubble, self.metadata) if short.translation.strip() else []
        self.review_note.setText("请复核：" + "　".join(risks) if risks else "")
        self.review_note.setVisible(bool(risks))
        self.update_buttons()

    def save_candidate(self):
        try:
            self.pair = self.project.save_short_variant(self.bubble, self.short.toPlainText(),
                                                        manual=self._manual_draft, expected=self.pair)
        except (ValueError, KeyError) as exc:
            self.status.setText(str(exc))
            return
        self.status.setText("精简候选已保存。")
        self.refresh()

    def adopt_preview(self):
        which = "short" if self.short_radio.isChecked() else "full"
        try:
            with self.project.transaction():
                expected = self.pair
                if which == "short" and self.short.toPlainText() != expected.short:
                    expected = self.project.save_short_variant(self.bubble, self.short.toPlainText(),
                                                               manual=self._manual_draft, expected=expected)
                self.project.adopt_variant(self.bubble, which, expected=expected)
        except (ValueError, KeyError) as exc:
            self.status.setText(str(exc))
            return
        self.accept()

    def request_candidate(self, api):
        if not self.generate.isEnabled():
            return
        try:
            messages = build_short_request(self.project, self.bubble, self.pair.full)
        except (ValueError, KeyError) as exc:
            self.status.setText(str(exc))
            return
        self._request_revision = self._revision
        self._request_messages = messages
        if not api:
            reply = _workbuddy(self, messages)
            if reply is not None:
                self.receive_candidate(reply, "")
            return
        config = _api_config(self, self.config)
        if config is None:
            return
        self.config = config
        signals = _ReplySignals(self)
        signals.arrived.connect(self.receive_candidate)
        self._task = _ShortRequest(config, messages, signals)
        self.status.setText("正在生成精简候选…")
        self.update_buttons()
        QThreadPool.globalInstance().start(self._task)

    @Slot(str, str)
    def receive_candidate(self, text, error):
        self._task = None
        if self._closed:
            return
        self.update_buttons()
        if self._revision != self._request_revision or self.pair.short_manual:
            self.status.setText("请求期间精简稿已修改，保留了你的文字。")
            return
        if error:
            self.status.setText(error)
            return
        try:
            with self.project.transaction():
                current = next((b for b in self.project.bubbles(self.bubble.page_id) if b.id == self.bubble.id), None)
                if current != self.bubble or self.project.translation_variants(current) != self.pair:
                    raise ValueError("保存的版本已经变化，请重新打开试排窗口。")
                if build_short_request(self.project, current, self.pair.full) != self._request_messages:
                    raise ValueError("章节资料或对白上下文已经变化，请重新生成候选。")
        except (ValueError, KeyError) as exc:
            self.status.setText(str(exc))
            return
        self._manual_draft = False
        self._loading = True
        try:
            self.short.setPlainText(text)
        finally:
            self._loading = False
        self.short_radio.setChecked(True)
        self.status.setText("模型保留了完整译文，请核对是否需要精简。" if text == self.pair.full else
                            "候选已就绪。请核对称呼、语气和前后文线索，再决定是否采用。")
        self.refresh()

    def done(self, result):
        self._closed = True
        if self._task is not None:
            self._task.cancelled = True
            self._task = None
        self.timer.stop()
        super().done(result)
