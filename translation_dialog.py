from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

import secret_store

from gen_provider import ImageConfig, build_ink_prompt, validate_image_config
from generative_jobs import plan_ink
from translation_jobs import SCOPES, TIERS, plan_translation
from translation_notes_dialog import language_combo, language_value
from translation_provider import ModelConfig


DESCRIPTIONS = {
    "quick": "每句带前后各一句，以及相关称呼和术语。适合先读懂剧情。",
    "standard": "参考整页对白、作品简介和当页人物口吻，统一页内语气。",
    "fine": "通读整章对白和剧情摘要，按说话人、听话人和两人的关系处理敬语、俚语与伏笔。",
    "generative": "先补齐缺失译文，再把每处文字参考图和角色语气发给图像模型。按气泡收费，拒绝或字稿校验失败时自动使用本地嵌字。",
}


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
        self.resize(560, 380)
        self.setMinimumWidth(500)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        scope_form = QFormLayout()
        layout.addLayout(scope_form)
        self.tier, self.scope, self.channel = QComboBox(), QComboBox(), QComboBox()
        for key, label in TIERS.items():
            self.tier.addItem(label, key)
        initial_language = self.settings.value("language", "zh-Hans")
        if affected is None:
            self.tier.addItem("第四档 · 生成式嵌字", "generative")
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
        self.channel.addItem("WorkBuddy 桌面对话", "workbuddy")
        self.channel.addItem("模型 API（兼容 Chat Completions）", "api")
        self.channel.setCurrentIndex(max(0, self.channel.findData(self.settings.value("channel", "workbuddy"))))
        initial_tier = "fine" if affected is not None else self.settings.value("tier", "quick")
        self.tier.setCurrentIndex(max(0, self.tier.findData(initial_tier)))
        scope_form.addRow("翻译范围", self.scope)
        self.count = QLabel()
        self.count.setWordWrap(True)
        self.count.setObjectName("translationCount")
        layout.addWidget(self.count)

        # Folded: one line saying how it will be translated, and a button to change it.
        self.summary_box = QFrame()
        self.summary_box.setObjectName("translationSummary")
        summary_row = QHBoxLayout(self.summary_box)
        summary_row.setContentsMargins(12, 9, 8, 9)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        summary_row.addWidget(self.summary, 1)
        change = QPushButton("更改设置")
        change.setProperty("subtle", True)
        change.setCursor(Qt.CursorShape.PointingHandCursor)
        change.clicked.connect(self.expand)
        summary_row.addWidget(change)
        layout.addWidget(self.summary_box)

        self.settings_box = QWidget()
        settings_layout = QVBoxLayout(self.settings_box)
        settings_layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        settings_layout.addLayout(form)
        self.main_form = form
        for label, field in (("档位", self.tier), ("目标语言", self.target), ("文字翻译通道", self.channel)):
            form.addRow(label, field)
        self.description = QLabel()
        self.description.setWordWrap(True)
        settings_layout.addWidget(self.description)
        remember = self.settings.value("remember_keys", True, type=bool)
        self.api_box = QWidget()
        api = QFormLayout(self.api_box)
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
            api.addRow(label, field)
        api.addRow("", self.remember_key)
        settings_layout.addWidget(self.api_box)
        self.image_box = QWidget()
        image_form = QFormLayout(self.image_box)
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
            image_form.addRow(label, field)
        image_form.addRow("", self.remember_image_key)
        settings_layout.addWidget(self.image_box)
        self.redo = QCheckBox("重新翻译范围内已有的机器译文")
        self.redo.setChecked(self.scope.currentData() == "selected")
        self.redo.setVisible(affected is None)
        settings_layout.addWidget(self.redo)
        note = QLabel("翻译时自动应用模型选中的字体。手填或已确认的译文、手动调整过的排字会保留。")
        note.setWordWrap(True)
        settings_layout.addWidget(note)
        layout.addWidget(self.settings_box)
        buttons = QHBoxLayout()
        preview = QPushButton("查看待发送内容")
        preview.clicked.connect(self.preview)
        buttons.addWidget(preview)
        buttons.addStretch()
        self.ok = QPushButton()
        self.ok.setProperty("primary", True)
        self.ok.clicked.connect(self.submit)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        buttons.addWidget(self.ok)
        layout.addLayout(buttons)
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
        self.settings_box.hide()
        self.resize(520, 10)
        self.adjustSize()

    def expand(self):
        self.summary_box.hide()
        self.settings_box.show()
        self.resize(560, 10)
        self.adjustSize()

    def refresh(self, *_):
        tier = self.tier.currentData()
        gen = tier == "generative"
        self.description.setText(DESCRIPTIONS[tier])
        self.image_box.setVisible(gen)
        self.redo.setText("重新生成已有的生成字层" if gen else "重新翻译范围内已有的机器译文")
        api = self.channel.currentData() == "api"
        self.ok.setText("开始生成式嵌字" if gen else ("发送翻译请求" if api else "打开 WorkBuddy 对接窗口"))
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
                self.count.setText(f"待译 {len(self.plan.targets)} 处，分 {len(self.plan.requests)} 批，跳过 {self.plan.skipped} 处。")
                if self.affected is not None:
                    ids = "、".join(f"B{i}" for i in self.plan.targets)
                    scope_note = f"将重译 {ids}。" if ids else "当前目标语言没有可重译的对白。"
                    if self.plan.skipped:
                        scope_note += f" 跳过 {self.plan.skipped} 处；已有其他语种机器稿时，请选择对应的目标语言。"
                    self.count.setText(scope_note)
        except ValueError as exc:
            self.count.setText(str(exc))
        need_text = bool(self.plan and self.plan.targets)
        self.main_form.setRowVisible(self.channel, not gen or need_text)
        self.api_box.setVisible(api and (not gen or need_text))
        self.ok.setEnabled(bool(self.ink_targets) if gen else need_text)
        if hasattr(self, "summary"):
            self.summary.setText(self.describe())

    def preview(self):
        if not self.plan or not (self.plan.requests or self.ink_targets):
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("实际发送给模型的文字")
        dialog.resize(760, 520)
        layout = QVBoxLayout(dialog)
        choices, view = QComboBox(), QPlainTextEdit()
        view.setReadOnly(True)
        contents = []
        for i, req in enumerate(self.plan.requests, 1):
            choices.addItem(f"文字翻译 · 第 {i} 批 · {len(req.ids)} 处对白")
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
        layout.addWidget(choices)
        layout.addWidget(view)
        show(0)
        dialog.exec()

    def submit(self):
        self.refresh()
        if not self.ok.isEnabled():
            return
        if self.tier.currentData() == "generative":
            self.image_config = ImageConfig(self.image_endpoint.text().strip(), self.image_model.text().strip(),
                                            self.image_key.text().strip())
            try:
                validate_image_config(self.image_config)
            except ValueError as exc:
                self.expand()
                QMessageBox.warning(self, "检查图像服务设置", str(exc))
                return
        if self.plan.targets and self.channel.currentData() == "api":
            from translation_provider import validate_config
            self.config = ModelConfig(self.endpoint.text().strip(), self.model.text().strip(), self.key.text().strip())
            try:
                validate_config(self.config)
            except ValueError as exc:
                self.expand()
                QMessageBox.warning(self, "检查模型设置", str(exc))
                return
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
