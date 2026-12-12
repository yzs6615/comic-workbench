"""Edit the currently adopted line, then return to its place in the reader."""

from dataclasses import replace

from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QPlainTextEdit, QVBoxLayout,
)

from canvas import BubblePreviewCanvas
from review_data import check_bubble_secret_constraint
from storage import Project
from variant_fit import preview_bubble


class ReaderEditDialog(QDialog):
    def __init__(self, project, page_id, bubble_id, parent=None):
        super().__init__(parent)
        self.project = project
        with project.transaction():
            self.bubbles = project.bubbles(page_id)
            self.original = next((b for b in self.bubbles if b.id == bubble_id), None)
            if self.original is None:
                raise ValueError("这处对白已移动或删除，请重新选择。")
            image = QImage.fromData(project.image_bytes(page_id))
            effects = project.sound_effects(page_id) if project.sound_effect_layer_visible(page_id) else []
        self.setWindowTitle("校改这句对白")
        self.resize(640, 590)
        layout = QVBoxLayout(self)
        self.preview = BubblePreviewCanvas(self.original)
        self.preview.set_page(image, self.bubbles)
        self.preview.set_sound_effects(effects)
        layout.addWidget(self.preview, 1)
        form = QFormLayout()
        layout.addLayout(form)
        self.source = QPlainTextEdit(self.original.source)
        self.translation = QPlainTextEdit(self.original.translation)
        for label, editor in (("原文", self.source), ("当前译文", self.translation)):
            editor.setMaximumHeight(74)
            form.addRow(label, editor)
        self.speaker = QLineEdit(self.original.speaker)
        self.listener = QLineEdit(self.original.listener)
        form.addRow("说话人", self.speaker)
        form.addRow("听话人", self.listener)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存并继续阅读")
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        for editor in (self.source, self.translation, self.speaker, self.listener):
            editor.textChanged.connect(self.update_preview)
        self.update_preview()
        self.translation.setFocus()

    def draft(self):
        source = self.source.toPlainText()
        return replace(self.original, source=source, translation=self.translation.toPlainText(),
                       speaker=self.speaker.text().strip(), listener=self.listener.text().strip(),
                       source_origin="manual" if source != self.original.source else self.original.source_origin)

    def update_preview(self):
        draft = self.draft()
        changed = draft != self.original
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(changed)
        bubble = preview_bubble(self.original, draft.translation) if changed else self.original
        self.preview.set_bubbles([bubble if b.id == bubble.id else b for b in self.bubbles])
        fit = self.preview.lettering_fit(bubble.id)
        if fit and fit.complete:
            self.status.setText(f"实际 {fit.pixels} px · {fit.lines} 行")
        elif fit:
            self.status.setText("译文未能完整排入气泡。")
        else:
            self.status.setText("生成字层" if bubble.gen_mode == "generated" else "")

    def save(self):
        try:
            draft = self.draft()
            project = Project.open(self.project.path)
            try:
                with project.transaction():
                    check_bubble_secret_constraint(project, self.original.id, draft.translation)
                    project.update_bubble(draft, expected=self.original)
            finally:
                project.close()
        except Exception as exc:
            self.status.setText(str(exc))
            return
        self.accept()
