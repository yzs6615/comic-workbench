"""Hand one translation batch to a desktop chat using the user's clipboard."""

from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
    QPlainTextEdit, QPushButton, QVBoxLayout,
)

from translation_jobs import TIERS
from translation_provider import ModelError, ModelReply, decode_model_reply


def render_prompt(messages) -> str:
    names = {"system": "翻译要求", "user": "作品资料"}
    sections = ["仅在对话回复、不要调用工具或读写文件。"]
    for message in messages:
        sections.append(names.get(message["role"], message["role"]) + "\n" + message["content"])
    return "\n\n".join(sections)


class WorkBuddyExchange(QDialog):
    def __init__(self, parent, plan):
        super().__init__(parent)
        self.requests = plan.requests
        self.language = plan.language
        self.drafts = [""] * len(self.requests)
        self.replies = {}
        self.setWindowTitle("WorkBuddy 桌面对话")
        self.resize(710, 480)
        layout = QVBoxLayout(self)
        instructions = QLabel(
            "每批在 WorkBuddy 新建一个任务，粘贴提示并发送。收到回复后，复制完整回复，回到这里粘贴。"
            "不用上传漫画文件。")
        instructions.setWordWrap(True)
        layout.addWidget(instructions)

        steps = QHBoxLayout()
        steps.addWidget(QLabel(f"{TIERS[plan.tier]} · {plan.language}"))
        self.batch = QComboBox()
        self.batch.setAccessibleName("当前翻译批次")
        for index, request in enumerate(self.requests, 1):
            self.batch.addItem(f"第 {index} / {len(self.requests)} 批 · {len(request.ids)} 处对白")
        steps.addWidget(self.batch, 1)
        self.previous = QPushButton("上一批")
        self.following = QPushButton("下一批")
        self.previous.clicked.connect(self.previous_batch)
        self.following.clicked.connect(self.next_batch)
        steps.addWidget(self.previous)
        steps.addWidget(self.following)
        layout.addLayout(steps)

        copy_row = QHBoxLayout()
        copy_row.addWidget(QLabel("1. 复制提示，发给 WorkBuddy"), 1)
        preview = QPushButton("查看提示")
        preview.setCheckable(True)
        copy_row.addWidget(preview)
        self.copy_button = QPushButton("复制本批提示")
        self.copy_button.clicked.connect(self.copy_prompt)
        copy_row.addWidget(self.copy_button)
        layout.addLayout(copy_row)
        self.prompt = QPlainTextEdit()
        self.prompt.setAccessibleName("发给 WorkBuddy 的翻译提示")
        self.prompt.setReadOnly(True)
        self.prompt.setTabChangesFocus(True)
        self.prompt.hide()
        preview.toggled.connect(self.prompt.setVisible)
        preview.toggled.connect(lambda on: preview.setText("收起提示" if on else "查看提示"))
        layout.addWidget(self.prompt, 1)
        paste_row = QHBoxLayout()
        paste_row.addWidget(QLabel("2. 粘贴 WorkBuddy 的完整回复"), 1)
        paste_button = QPushButton("从剪贴板粘贴")
        paste_button.clicked.connect(self.paste_reply)
        paste_row.addWidget(paste_button)
        layout.addLayout(paste_row)
        self.reply = QPlainTextEdit()
        self.reply.setAccessibleName("WorkBuddy 的完整回复")
        self.reply.setTabChangesFocus(True)
        self.reply.setPlaceholderText("粘贴本批完整回复，可在这里修正格式或译文。")
        layout.addWidget(self.reply, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.submit = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.submit.setText("使用全部译文")
        self.submit.setProperty("primary", True)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.batch.currentIndexChanged.connect(self.show_batch)
        self.reply.textChanged.connect(self.check_reply)
        self.show_batch(0)
        self.copy_button.setFocus()

    def previous_batch(self):
        self.batch.setCurrentIndex(self.batch.currentIndex() - 1)

    def next_batch(self):
        self.batch.setCurrentIndex(self.batch.currentIndex() + 1)

    def show_batch(self, index):
        self.previous.setEnabled(index > 0)
        self.following.setEnabled(index + 1 < len(self.requests))
        self.prompt.setPlainText(render_prompt(self.requests[index].messages))
        self.reply.blockSignals(True)
        self.reply.setPlainText(self.drafts[index])
        self.reply.blockSignals(False)
        self.check_reply()

    def copy_prompt(self):
        QApplication.clipboard().setText(self.prompt.toPlainText())
        self.reply.setFocus()
        self.status.setText("已复制。请粘贴到 WorkBuddy 的新任务中发送，再复制完整回复，回来按 Ctrl+V。")

    def paste_reply(self):
        text = QApplication.clipboard().text()
        if text.strip():
            self.reply.setPlainText(text)
        else:
            self.status.setText("剪贴板里没有文字。")

    def check_reply(self):
        index = self.batch.currentIndex()
        request = self.requests[index]
        content = self.reply.toPlainText()
        self.drafts[index] = content
        key = request.ids[0]
        self.replies.pop(key, None)
        detail = "先点「复制本批提示」，再去 WorkBuddy 翻译。"
        if content.strip():
            try:
                reply = decode_model_reply(content, request.ids, language=self.language)
                self.replies[key] = reply
                remaining = [i + 1 for i, req in enumerate(self.requests) if req.ids[0] not in self.replies]
                detail = (f"本批格式正确。请选择第 {remaining[0]} 批继续翻译。" if remaining
                          else "回复格式正确。点「使用全部译文」回到画布校对。")
            except ModelError as exc:
                detail = f"{exc} 请核对批次，重新复制完整回复。"
        count = len(self.replies)
        self.status.setText(f"已就绪 {count} / {len(self.requests)} 批。{detail}")
        self.submit.setEnabled(count == len(self.requests))


def collect_workbuddy_replies(parent, plan) -> dict[int, ModelReply] | None:
    if not plan.requests:
        return {}
    dialog = WorkBuddyExchange(parent, plan)
    try:
        if dialog.exec() == QDialog.DialogCode.Accepted and len(dialog.replies) == len(plan.requests):
            return dict(dialog.replies)
        return None
    finally:
        dialog.deleteLater()
