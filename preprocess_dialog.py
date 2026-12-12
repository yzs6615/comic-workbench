"""Preview and confirm non-destructive preparation of one screenshot."""

from PySide6.QtCore import QRect, Qt, QThread, Slot
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPushButton,
    QSpinBox, QVBoxLayout,
)

from preprocessing import PreparedPage, suggest_crop, upscale_2x


class UpscaleJob(QThread):
    def __init__(self, source, parent):
        super().__init__(parent)
        self.source = source
        self.result = None
        self.error = ""

    def run(self):
        try:
            self.result = upscale_2x(self.source, self.isInterruptionRequested)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class PreparationDialog(QDialog):
    def __init__(self, parent, image):
        super().__init__(parent)
        self.source = image
        self.prepared = None
        self.job = None
        self.cancel_pending = False
        self.suggestion = None
        self.setWindowTitle("截图处理")
        self.thumbnail = image.scaled(680, 410, Qt.AspectRatioMode.KeepAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation)
        layout = QVBoxLayout(self)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(420, 210)
        layout.addWidget(self.preview, 1)
        self.crop_toggle = QCheckBox("裁剪边框")
        self.crop_toggle.toggled.connect(self.toggle_crop)
        self.auto_button = QPushButton("重新建议")
        self.auto_button.clicked.connect(self.guess_margins)
        crop_row = QHBoxLayout()
        crop_row.addWidget(self.crop_toggle)
        crop_row.addWidget(self.auto_button)
        crop_row.addStretch(1)
        layout.addLayout(crop_row)
        margins = QHBoxLayout()
        self.margins = []
        for name, total in (("左", image.width()), ("上", image.height()),
                            ("右", image.width()), ("下", image.height())):
            margins.addWidget(QLabel(name))
            spin = QSpinBox()
            spin.setRange(0, total - 1)
            spin.setSuffix(" px")
            spin.valueChanged.connect(self.update_preview)
            self.margins.append(spin)
            margins.addWidget(spin)
        layout.addLayout(margins)
        self.upscale = QCheckBox("本地 AI 超分 ×2（FSRCNN）")
        self.upscale.toggled.connect(self.update_preview)
        layout.addWidget(self.upscale)
        self.info = QLabel()
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("应用到当前页")
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        self.buttons.accepted.connect(self.apply)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.toggle_crop(False)

    def toggle_crop(self, enabled):
        self.auto_button.setEnabled(enabled)
        for editor in self.margins:
            editor.setEnabled(enabled)
        if enabled and self.suggestion is None:
            self.guess_margins()
        else:
            self.update_preview()

    def guess_margins(self):
        try:
            self.suggestion = suggest_crop(self.source)
        except Exception as exc:
            self.update_preview()
            self.info.setText(f"边框建议失败，可手动输入四边距离。{exc}")
            return
        r = self.suggestion
        for editor, value in zip(self.margins, (
            r.x(), r.y(), self.source.width() - r.x() - r.width(),
            self.source.height() - r.y() - r.height(),
        )):
            editor.blockSignals(True)
            editor.setValue(value)
            editor.blockSignals(False)
        self.update_preview()
        if r == self.source.rect():
            self.info.setText(self.info.text() + "　未发现明确边框，可手动调整。")

    def crop_rect(self):
        if not self.crop_toggle.isChecked():
            return self.source.rect()
        left, top, right, bottom = [box.value() for box in self.margins]
        return self.source.rect().adjusted(left, top, -right, -bottom)

    def update_preview(self, *_):
        crop = self.crop_rect()
        preview = QPixmap.fromImage(self.thumbnail)
        painter = QPainter(preview)
        painter.scale(preview.width() / self.source.width(), preview.height() / self.source.height())
        outside = QColor(14, 28, 25, 142)
        if crop.isEmpty():
            painter.fillRect(self.source.rect(), outside)
        elif crop != self.source.rect():
            w, h = self.source.width(), self.source.height()
            for edge in (QRect(0, 0, w, crop.top()), QRect(0, crop.bottom() + 1, w, h - crop.bottom() - 1),
                         QRect(0, crop.y(), crop.x(), crop.height()),
                         QRect(crop.right() + 1, crop.y(), w - crop.right() - 1, crop.height())):
                painter.fillRect(edge, outside)
            pen = QPen(QColor("#30be91"))
            pen.setCosmetic(True)
            pen.setWidth(2)
            painter.setPen(pen)
            painter.drawRect(crop)
        painter.end()
        self.preview.setPixmap(preview)
        scale = 2 if self.upscale.isChecked() else 1
        if crop.isEmpty():
            self.info.setText("四边的裁剪量过大，请保留至少一个像素。")
        else:
            self.info.setText(f"原图 {self.source.width()} × {self.source.height()}　"
                              f"输出 {crop.width() * scale} × {crop.height() * scale} 像素")
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            not crop.isEmpty() and (crop != self.source.rect() or scale == 2))

    def apply(self):
        crop = self.crop_rect()
        if crop.isEmpty() or self.job is not None:
            return
        output = self.source if crop == self.source.rect() else self.source.copy(crop)
        if output.isNull():
            self.info.setText("可用内存不足，无法生成裁剪结果。")
            return
        if not self.upscale.isChecked():
            self.prepared = PreparedPage(output, crop, 1)
            self.accept()
            return
        self.job = UpscaleJob(output, self)
        self.job.finished.connect(self.upscale_finished)
        for control in (self.crop_toggle, self.auto_button, self.upscale, *self.margins,
                        self.buttons.button(QDialogButtonBox.StandardButton.Ok)):
            control.setEnabled(False)
        self.info.setText("正在本机运行两倍超分…")
        self.job.start()

    @Slot()
    def upscale_finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        if self.cancel_pending:
            super().reject()
        elif job.error:
            self.crop_toggle.setEnabled(True)
            self.upscale.setEnabled(True)
            self.toggle_crop(self.crop_toggle.isChecked())
            self.info.setText(f"超分失败，可调整设置后重试。{job.error}")
        else:
            self.prepared = PreparedPage(job.result, self.crop_rect(), 2)
            self.accept()

    def reject(self):
        if self.job is not None:
            self.cancel_pending = True
            self.job.requestInterruption()
            self.info.setText("正在取消…")
            return
        super().reject()

    def closeEvent(self, event):
        if self.job is not None:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)


def prepare_page(parent, image: QImage) -> PreparedPage | None:
    dialog = PreparationDialog(parent, image)
    return dialog.prepared if dialog.exec() == QDialog.DialogCode.Accepted else None
