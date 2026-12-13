from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

import secret_store

from gen_provider import ImageConfig, build_ink_prompt, validate_image_config
from generative_jobs import plan_ink
from translation_jobs import SCOPES, TIERS, plan_translation
from translation_notes_dialog import language_combo, language_value
from translation_provider import ModelConfig, validate_config


DESCRIPTIONS = {
    "quick": "想先读懂剧情，可选快翻。每句参考前后各一句、相关称呼和术语。",
    "standard": "想让本页语气一致，可选标准。参考整页对白、作品简介和当页人物资料。",
    "fine": "精翻会参考整章对白、剧情和人物关系，即使只翻译一句也会附上整章内容。",
    "generative": "缺少译文时先参考整章精翻，再请图像模型绘制每个气泡的文字。按气泡收费，生成失败时用本地字体排字。",
}


def _row(form, title, field):
    label = QLabel(title)
    label.setBuddy(field)
    field.setAccessibleName(title)
    form.addRow(label, field)


def _paragraph():
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _check_service(validate, config, endpoint, model, key):
    """Check locally, showing only host and port. Never repeat a URL or key in guidance."""
    try:
        _, host, port, _ = validate(config)
    except ValueError as exc:
        # Identify the offending field without depending on localized error text.
        try:
            validate(type(config)(config.base_url, "test", ""))
        except ValueError:
            return "", str(exc), endpoint
        return "", str(exc), key if config.model.strip() else model
    if ":" in host:
        host = f"[{host}]"
    return (f"{host}:{port}" if port else host), "", None


def show_history(parent, runs):
    dialog = QDialog(parent)
    dialog.setWindowTitle("翻译记录")
    dialog.resize(880, 410)
    layout = QVBoxLayout(dialog)
    if runs:
        table = QTableWidget(len(runs), 10)
        table.setHorizontalHeaderLabels(["开始时间（UTC）", "档位", "模型或通道", "目标语", "保存 / 目标",
                                         "批次", "用时（秒）", "输入 token", "输出 token", "结果"])
        for i, run in enumerate(runs):
            status = {"success": "完成", "partial": "部分完成", "failed": "失败"}.get(run["status"], run["status"])
            values = [run["created_at"].replace("T", " ")[:19], TIERS.get(run["tier"], run["tier"]), run["model"],
                      run["target_language"], f'{run["completed_count"]} / {run["target_count"]}',
                      run["requests"], round(run["elapsed_ms"] / 1000, 2), run["input_tokens"],
                      run["output_tokens"], run.get("error") or status]
            for j, value in enumerate(values):
                item = QTableWidgetItem("未提供" if value is None else str(value))
                item.setToolTip(item.text())
                if j == 9 and "lettered_count" in run:
                    item.setToolTip(f'{item.text()}\n自动排字 {run["lettered_count"]} 处，'
                                    f'保留人工字体 {run["manual_font_count"]} 处，'
                                    f'字体缺字或不可用 {run["uncovered_font_count"]} 处。')
                table.setItem(i, j, item)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.resizeColumnsToContents()
        layout.addWidget(table)
    else:
        layout.addWidget(QLabel("这个工程还没有翻译记录。"))
    close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close.rejected.connect(dialog.reject)
    layout.addWidget(close)
    dialog.exec()


class TranslationDialog(QDialog):
    """Choose what to translate and how. Once the settings are known it opens folded to a one-line summary."""

    def __init__(self, parent, project, page_id, selected_id, session_config=None, session_image_config=None,
                 *, affected=None, scope=None):
        super().__init__(parent)
        self.project, self.page_id, self.selected_id = project, page_id, selected_id
        self.affected = affected
        self.plan = self.config = None
        self.image_config = None
        self.ink_targets = []
        self.settings = QSettings("ComicWorkbench", "Translation")
        self.setWindowTitle("重译角色变更的对白" if affected is not None else "翻译对白")
        self.resize(590, 380)
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        scope_form = QFormLayout()
        layout.addLayout(scope_form)
        self.tier, self.scope, self.channel = QComboBox(), QComboBox(), QComboBox()
        for key, label in TIERS.items():
            self.tier.addItem(label, key)
        initial_language = self.settings.value("language", "zh-Hans")
        if affected is None:
            self.tier.addItem("生成式嵌字（需图像服务）", "generative")
            for key, label in SCOPES.items():
                if key != "selected" or selected_id is not None:
                    self.scope.addItem(label, key)
            if scope is not None and self.scope.findData(scope) >= 0:
                self.scope.setCurrentIndex(self.scope.findData(scope))
        else:
            self.scope.addItem("本次角色变化的对白", "roles")
            self.scope.setEnabled(False)
            initial_language = next((b.translation_language for b in affected if b.translation_language),
                                    initial_language)
        self.target = language_combo(initial_language)
        self.channel.addItem("WorkBuddy 桌面对话（手动复制粘贴）", "workbuddy")
        self.channel.addItem("模型 API（自动收发，需配置服务）", "api")
        self.channel.setCurrentIndex(max(0, self.channel.findData(self.settings.value("channel", "workbuddy"))))
        initial_tier = "fine" if affected is not None else self.settings.value("tier", "quick")
        self.tier.setCurrentIndex(max(0, self.tier.findData(initial_tier)))
        _row(scope_form, "翻译范围", self.scope)
        self.count = _paragraph()
        self.count.setObjectName("translationCount")
        layout.addWidget(self.count)

        # Folded: one line saying how it will be translated, and a button to change it.
        self.summary_box = QFrame()
        self.summary_box.setObjectName("translationSummary")
        summary_row = QHBoxLayout(self.summary_box)
        summary_row.setContentsMargins(12, 9, 8, 9)
        self.summary = _paragraph()
        summary_row.addWidget(self.summary, 1)
        change = QPushButton("更改设置")
        change.setProperty("subtle", True)
        change.setCursor(Qt.CursorShape.PointingHandCursor)
        change.clicked.connect(self.expand)
        summary_row.addWidget(change)
        layout.addWidget(self.summary_box)

        self.options = QScrollArea()
        self.options.setFrameShape(QFrame.Shape.NoFrame)
        self.options.setWidgetResizable(True)
        self.options.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.options.setAccessibleName("翻译设置")
        self.options.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.options.viewport().setAutoFillBackground(False)
        self.settings_box = QWidget()
        settings_layout = QVBoxLayout(self.settings_box)
        settings_layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        settings_layout.addLayout(form)
        self.main_form = form
        for label, field in (("翻译成", self.target), ("翻译模式", self.tier), ("翻译方式", self.channel)):
            _row(form, label, field)
        self.description = _paragraph()
        settings_layout.addWidget(self.description)
        remember = self.settings.value("remember_keys", True, type=bool)
        self.api_box = QWidget()
        api = QFormLayout(self.api_box)
        api.setContentsMargins(0, 0, 0, 0)
        hint = _paragraph()
        hint.setText("请使用支持 Chat Completions 的服务。没有服务地址和模型名，可改选 WorkBuddy。")
        api.addRow(hint)
        self.endpoint = QLineEdit(self.settings.value("endpoint", "http://127.0.0.1:11434/v1"))
        self.model = QLineEdit(self.settings.value("model", ""))
        self.model.setPlaceholderText("服务中可用的模型名称")
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("本地服务可留空")
        self.remember_key = QCheckBox("在本机加密保存密钥")
        self.remember_key.setToolTip("用 Windows 账户加密保存在这台电脑上，换账户或换电脑都解不开。\n"
                                     "取消勾选并开始翻译，会删掉已保存的密钥。")
        self.remember_key.setChecked(remember)
        self.remember_key.setVisible(secret_store.available())
        self.load_key(self.key, "text", self.endpoint.text(), session_config)
        self.endpoint.textChanged.connect(lambda text: self.load_key(self.key, "text", text, session_config))
        for label, field in (("服务地址", self.endpoint), ("模型", self.model), ("API 密钥", self.key)):
            _row(api, label, field)
        api.addRow("", self.remember_key)
        settings_layout.addWidget(self.api_box)
        self.image_box = QWidget()
        image_form = QFormLayout(self.image_box)
        image_form.setContentsMargins(0, 0, 0, 0)
        self.image_endpoint = QLineEdit(self.settings.value("image_endpoint", ""))
        self.image_endpoint.setPlaceholderText("图像编辑服务地址（兼容 /v1/images/edits）")
        self.image_model = QLineEdit(self.settings.value("image_model", ""))
        self.image_model.setPlaceholderText("填写服务提供的高质量文字编辑模型名")
        self.image_key = QLineEdit()
        self.image_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.image_key.setPlaceholderText("图像服务的密钥")
        self.remember_image_key = QCheckBox("在本机加密保存密钥")
        self.remember_image_key.setToolTip(self.remember_key.toolTip())
        self.remember_image_key.setChecked(remember)
        self.remember_image_key.setVisible(secret_store.available())
        self.load_key(self.image_key, "image", self.image_endpoint.text(), session_image_config)
        self.image_endpoint.textChanged.connect(
            lambda text: self.load_key(self.image_key, "image", text, session_image_config))
        for label, field in (("图像服务地址", self.image_endpoint), ("图像模型", self.image_model), ("图像服务密钥", self.image_key)):
            _row(image_form, label, field)
        self.remember_key.setAccessibleName("在本机加密保存文字服务密钥")
        self.remember_image_key.setAccessibleName("在本机加密保存图像服务密钥")
        image_form.addRow("", self.remember_image_key)
        settings_layout.addWidget(self.image_box)
        self.redo = QCheckBox("重新翻译范围内已有的机器译文")
        self.redo.setChecked(self.scope.currentData() == "selected")
        self.redo.setVisible(affected is None)
        settings_layout.addWidget(self.redo)
        self.options.setWidget(self.settings_box)
        self.settings_box.setAutoFillBackground(False)
        layout.addWidget(self.options, 1)
        self.destination = _paragraph()
        self.destination.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.destination)
        self.issue = _paragraph()
        layout.addWidget(self.issue)
        buttons = QHBoxLayout()
        self.preview_button = QPushButton("预览发送内容")
        self.preview_button.clicked.connect(self.preview)
        buttons.addWidget(self.preview_button)
        buttons.addStretch()
        self.ok = QPushButton()
        self.ok.setProperty("primary", True)
        self.ok.clicked.connect(self.submit)
        cancel = QPushButton("返回画布")
        cancel.setToolTip("取消本次操作，回到画布核对原文。按 N 可以补画漏掉的对白。")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        buttons.addWidget(self.ok)
        layout.addLayout(buttons)
        # Pressing Enter in an address or model field must not send a request.
        for button in (self.preview_button, change, self.ok, cancel):
            button.setAutoDefault(False)
        self.setTabOrder(self.scope, self.target)
        self.setTabOrder(self.target, self.tier)
        self.setTabOrder(self.tier, self.channel)
        for field in (self.endpoint, self.model, self.key, self.image_endpoint, self.image_model, self.image_key):
            field.textChanged.connect(self.update_delivery)
        for combo in (self.tier, self.scope, self.channel, self.target):
            combo.currentTextChanged.connect(self.refresh)
        self.scope.currentIndexChanged.connect(
            lambda _: self.redo.setChecked(self.scope.currentData() == "selected"))
        self.redo.toggled.connect(self.refresh)
        self.refresh()
        # Someone who has translated before and whose settings are complete sees just the summary.
        self.compact = affected is None and self.settings.contains("channel") and self.ready()
        if self.compact:
            self.fold()
        else:
            self.expand()

    def load_key(self, field, kind, endpoint, session=None):
        """Fill the key this service had: from this session, else the one sealed on this computer."""
        if session and session.base_url == endpoint:
            field.setText(session.api_key)
        else:
            field.setText(secret_store.unseal(self.settings.value(secret_store.slot(kind, endpoint), "")))

    def keep_key(self, kind, endpoint, key, remember):
        name = secret_store.slot(kind, endpoint)
        sealed = secret_store.seal(key) if remember and key else None
        if sealed:
            self.settings.setValue(name, sealed)
        else:
            self.settings.remove(name)

    def ready(self) -> bool:
        """Whether the remembered settings are enough to start without asking anything."""
        gen = self.tier.currentData() == "generative"
        if gen and not (self.image_endpoint.text().strip() and self.image_model.text().strip()
                        and self.image_key.text().strip()):
            return False
        needs_text = not gen or bool(self.plan and self.plan.targets)
        if needs_text and self.channel.currentData() == "api":
            return bool(self.endpoint.text().strip() and self.model.text().strip())
        return True

    def describe(self) -> str:
        tier = self.tier.currentData()
        parts = [self.tier.currentText(), self.target.currentText()]
        if tier == "generative":
            parts.append(f"图像模型 {self.image_model.text().strip()}")
        if tier != "generative" or (self.plan and self.plan.targets):
            parts.append("WorkBuddy 桌面对话" if self.channel.currentData() == "workbuddy"
                         else f"模型 API · {self.model.text().strip()}")
        if self.redo.isChecked() and self.affected is None and self.scope.currentData() != "selected":
            parts.append("重译已有机器译文")
        return " · ".join(parts)

    def fold(self):
        self.summary.setText(self.describe())
        self.summary_box.show()
        self.options.hide()
        self.resize(550, 10)
        self.adjustSize()

    def expand(self):
        self.summary_box.hide()
        self.options.show()
        self.fit_settings()
        if self.isVisible():
            self.target.setFocus()

    def fit_settings(self):
        if not self.options.isHidden():
            # Keep the destination and confirmation available on short screens.
            self.settings_box.layout().activate()
            controls = self.settings_box.layout().heightForWidth(self.width() - 48)
            footer = self.layout().heightForWidth(self.width()) - self.options.sizeHint().height()
            screen = self.screen().availableGeometry()
            self.resize(self.width(), min(screen.height() - 64, max(365, controls + footer + 14)))
            if self.isVisible() and self.frameGeometry().bottom() > screen.bottom():
                self.move(self.x(), max(screen.top(), screen.bottom() - self.frameGeometry().height()))

    def refresh(self, *_):
        tier = self.tier.currentData()
        gen = tier == "generative"
        self.description.setText(DESCRIPTIONS[tier])
        self.image_box.setVisible(gen)
        self.redo.setText("重新生成已有的生成字层" if gen else "重新翻译范围内已有的机器译文")
        api = self.channel.currentData() == "api"
        self.plan = None
        self.ink_targets = []
        try:
            with self.project.transaction():
                scope = self.scope.currentData()
                if self.affected is not None:
                    from role_changes import plan_role_translation
                    self.plan = plan_role_translation(self.project, self.affected, tier, language_value(self.target))
                else:
                    self.plan = plan_translation(self.project, scope, self.page_id, self.selected_id,
                                                 "fine" if gen else tier, language_value(self.target),
                                                 self.redo.isChecked() and not gen, replace_other_languages=gen)
                if gen:
                    self.ink_targets = plan_ink(self.project, scope, self.page_id, self.selected_id, self.plan, self.redo.isChecked())
            if gen:
                self.count.setText(f"待处理 {len(self.ink_targets)} 个气泡，最多 {len(self.ink_targets)} 次图像请求。"
                                   f"其中 {len(self.plan.targets)} 处需先精翻（{len(self.plan.requests)} 批），其余使用已有译文。")
            else:
                self.count.setText(f"待翻译 {len(self.plan.targets)} 句，分 {len(self.plan.requests)} 批。"
                                   f"跳过 {self.plan.skipped} 句，保留手写和已定稿的译文。")
                if self.affected is not None:
                    ids = "、".join(f"B{i}" for i in self.plan.targets)
                    scope_note = f"将重译 {ids}。" if ids else "当前目标语言没有可重译的对白。"
                    if self.plan.skipped:
                        scope_note += f" 跳过 {self.plan.skipped} 处；已有其他语种机器稿时，请选择对应的目标语言。"
                    self.count.setText(scope_note)
        except ValueError as exc:
            self.count.setText(str(exc))
        need_text = bool(self.plan and self.plan.targets)
        if need_text and self.affected is None and scope in ("page", "chapter"):
            self.count.setText(self.count.text() + "\n若有漏字，先返回画布。按 N 框出漏掉的对白，再填原文。")
        self.main_form.setRowVisible(self.channel, not gen or need_text)
        self.api_box.setVisible(api and (not gen or need_text))
        self.summary.setText(self.describe())
        self.preview_button.setEnabled(bool(self.ink_targets) if gen else need_text)
        self.update_delivery()

    def update_delivery(self, *_):
        """Describe the actual recipients even when the service settings are folded."""
        gen = self.tier.currentData() == "generative"
        api = self.channel.currentData() == "api"
        workbuddy = bool(self.plan and self.plan.targets) and not api
        self.invalid_field = None
        self.ok.setText("下一步 · 复制提示" if workbuddy else ("发送并生成文字" if gen else "发送并翻译"))
        self.ok.setEnabled(self.preview_button.isEnabled())
        parts = []
        issue = ""
        if not self.preview_button.isEnabled():
            self.ok.setText("暂无可处理的对白")
            if not self.plan:
                parts.append("请先检查目标语言与翻译范围。")
            elif gen:
                parts.append("请更换翻译范围，或在设置里勾选重新生成已有的生成字层。")
            elif self.affected is None:
                parts.append("这个范围没有待译原文。请换个范围，或返回画布补全原文。已有机器译文可在设置里勾选重译。")
        else:
            if workbuddy:
                parts.append("文字翻译无需 API 密钥。下一步把提示复制到 WorkBuddy，再把完整回复粘贴回来。")
            elif self.plan.targets:
                host, issue, self.invalid_field = _check_service(
                    validate_config, ModelConfig(self.endpoint.text(), self.model.text(), self.key.text()),
                    self.endpoint, self.model, self.key)
                if host:
                    parts.append(f"对白和相关资料将发给 {host}。")
            if gen:
                host, image_issue, field = _check_service(
                    validate_image_config,
                    ImageConfig(self.image_endpoint.text(), self.image_model.text(), self.image_key.text()),
                    self.image_endpoint, self.image_model, self.image_key)
                if host:
                    parts.append(f"译文、角色资料和文字参考图将发给 {host}，按气泡收费。")
                elif not issue:
                    issue, self.invalid_field = image_issue, field
            elif api and not issue:
                parts.append("只发送文字，不发送漫画图片。服务商可能收费。")
        self.destination.setText("".join(parts))
        self.destination.setVisible(bool(parts))
        self.issue.setText(issue)
        self.issue.setVisible(bool(issue))
        if issue:
            self.ok.setText("填写" + self.invalid_field.accessibleName())
        self.ok.setAccessibleDescription(issue or self.destination.text())
        self.fit_settings()

    def preview(self):
        if not self.plan or not (self.plan.requests or self.ink_targets):
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("预览发送内容")
        dialog.resize(760, 520)
        layout = QVBoxLayout(dialog)
        choices, view = QComboBox(), QPlainTextEdit()
        choices.setAccessibleName("选择要预览的批次")
        view.setAccessibleName("待发送的文字")
        view.setReadOnly(True)
        view.setTabChangesFocus(True)
        contents = []
        for i, req in enumerate(self.plan.requests, 1):
            choices.addItem(f"文字翻译 · 第 {i} 批 · {len(req.ids)} 处对白")
            if self.channel.currentData() == "workbuddy":
                from workbuddy_exchange import render_prompt
                contents.append(render_prompt(req.messages))
            else:
                contents.append("\n\n".join(m["content"] for m in req.messages))
        if self.ink_targets:
            metadata = self.project.translation_metadata()
            for bubble in self.ink_targets:
                choices.addItem(f"图像生成 · 对白 {bubble.id}")
                contents.append(build_ink_prompt(bubble, metadata, self.project.get_translation_advice(bubble),
                                                 target_language=self.plan.language)
                                if bubble.translation.strip() else "补齐译文后，将按该句译文、实际字体与角色上下文构造图像提示。")
        def show(index):
            view.setPlainText(contents[index])
        choices.currentIndexChanged.connect(show)
        if self.ink_targets:
            note = _paragraph()
            note.setText("这里只预览文字。生成时会附上每个气泡的文字参考图，实际提示会根据最终译文和排字调整。")
            layout.addWidget(note)
        layout.addWidget(choices)
        layout.addWidget(view)
        back = QPushButton("返回翻译设置")
        back.clicked.connect(dialog.reject)
        layout.addWidget(back, alignment=Qt.AlignmentFlag.AlignRight)
        show(0)
        dialog.exec()

    def submit(self):
        self.refresh()
        if not self.ok.isEnabled():
            return
        if self.invalid_field is not None:
            self.expand()
            self.invalid_field.setFocus()
            self.options.ensureWidgetVisible(self.invalid_field)
            return
        if self.tier.currentData() == "generative":
            self.image_config = ImageConfig(self.image_endpoint.text().strip(), self.image_model.text().strip(),
                                            self.image_key.text().strip())
        if self.plan.targets and self.channel.currentData() == "api":
            self.config = ModelConfig(self.endpoint.text().strip(), self.model.text().strip(), self.key.text().strip())
            for key, value in (("endpoint", self.config.base_url), ("model", self.config.model)):
                self.settings.setValue(key, value)
            self.keep_key("text", self.config.base_url, self.config.api_key, self.remember_key.isChecked())
            self.settings.setValue("remember_keys", self.remember_key.isChecked())
        if self.image_config:
            self.settings.setValue("image_endpoint", self.image_config.base_url)
            self.settings.setValue("image_model", self.image_config.model)
            self.keep_key("image", self.image_config.base_url, self.image_config.api_key,
                          self.remember_image_key.isChecked())
            self.settings.setValue("remember_keys", self.remember_image_key.isChecked())
        self.settings.setValue("channel", self.channel.currentData())
        if self.affected is None:
            self.settings.setValue("tier", self.tier.currentData())
            self.settings.setValue("language", self.plan.language)
        self.accept()
