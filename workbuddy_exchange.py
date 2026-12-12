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
        self.resize(780, 640)
        layout = QVBoxLayout(self)
        instructions = QLabel(
            "每批请在 WorkBuddy 新建一个任务，粘贴这一批提示，避免混用其他批次或档位的语境。"
            "提示内已包含翻译正文和所需资料，无需添加文件。")
        instructions.setWordWrap(True)
        layout.addWidget(instructions)

        steps = QHBoxLayout()
        steps.addWidget(QLabel(f"{TIERS[plan.tier]} · {plan.language}"))
        self.batch = QComboBox()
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
        copy_row.addWidget(QLabel("发给 WorkBuddy 的提示"), 1)
        copy_button = QPushButton("复制本批提示")
        copy_button.clicked.connect(self.copy_prompt)
        copy_row.addWidget(copy_button)
        layout.addLayout(copy_row)
        self.prompt = QPlainTextEdit()
        self.prompt.setReadOnly(True)
        layout.addWidget(self.prompt, 1)
        paste_row = QHBoxLayout()
        paste_row.addWidget(QLabel("WorkBuddy 返回的译文、角色与排字建议（JSON）"), 1)
        paste_button = QPushButton("从剪贴板粘贴")
        paste_button.clicked.connect(self.paste_reply)
        paste_row.addWidget(paste_button)
        layout.addLayout(paste_row)
        self.reply = QPlainTextEdit()
        self.reply.setPlaceholderText("粘贴本批完整回复，可在这里修正格式或译文。")
        layout.addWidget(self.reply, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.submit = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.submit.setText("使用全部译文")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.batch.currentIndexChanged.connect(self.show_batch)
        self.reply.textChanged.connect(self.check_reply)
        self.show_batch(0)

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
        self.status.setText("已复制本批提示，请在 WorkBuddy 的新任务中粘贴。")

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
        detail = "等待粘贴本批回复。"
        if content.strip():
            try:
                reply = decode_model_reply(content, request.ids, language=self.language)
                self.replies[key] = reply
                detail = f"本批 {len(reply.texts)} 处对白的译文、角色与排字字段已核对。"
            except ModelError as exc:
                detail = str(exc)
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
