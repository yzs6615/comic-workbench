"""Chapter delivery presets, using the editor's current theme."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout)

from exports import export_folder


FORMATS = (
    ("成品图片", (
        ("PNG", ".png", "保留清晰线条和透明背景，适合交稿或继续处理。"),
        ("JPEG", ".jpg", "用白色填充透明区域，适合快速分享。"),
        ("WebP", ".webp", "无损压缩并保留透明背景，适合网页阅读。"),
    )),
    ("阅读分享", (
        ("CBZ", ".cbz", "按页序打包无损图片，在漫画阅读器中打开。"),
        ("PDF", ".pdf", "每页按画面比例排版，方便在电脑和手机上预览。"),
        ("EPUB", ".epub", "固定版式电子书，保留原构图并生成分页目录。"),
    )),
    ("继续编辑", (
        ("PSD", ".psd", "每页保留原画与嵌字两个像素图层，可在修图软件中分开处理。"),
        ("JSON", ".json", "保留对白、长短译稿、角色、轮廓坐标和排版参数，不含图片。"),
        ("TXT", ".txt", "按阅读顺序整理每页的原文、译文和对话角色，方便文字校对。"),
    )),
)
PAGE_FORMATS = {".png", ".jpg", ".webp", ".psd"}


class ExportDialog(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setWindowTitle("导出整章")
        self.setMinimumWidth(540)
        self.folder = export_folder(project.path)
        self.stem = project.path.stem
        self.page_count = len(project.pages())
        body = QVBoxLayout(self)
        body.setContentsMargins(28, 24, 28, 24)
        body.setSpacing(15)
        title = QLabel("导出整章")
        title.setStyleSheet("font-size:22px;font-weight:700;")
        top = QHBoxLayout()
        top.addWidget(title)
        top.addStretch()
        top.addWidget(QLabel(f"共 {self.page_count} 页   ·   按当前版本和页序"))
        body.addLayout(top)
        self.group = QButtonGroup(self)
        for heading, options in FORMATS:
            row = QHBoxLayout()
            row.setSpacing(10)
            section = QLabel(heading)
            section.setMinimumWidth(77)
            row.addWidget(section)
            for name, extension, description in options:
                button = QPushButton(name)
                button.setToolTip(description)
                button.setCheckable(True)
                button.setAutoDefault(False)
                button.setProperty("extension", extension)
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.setMinimumHeight(32)
                self.group.addButton(button)
                row.addWidget(button, 1)
            body.addLayout(row)
        self.description = QLabel()
        self.description.setWordWrap(True)
        self.description.setMinimumHeight(42)
        self.description.setAlignment(Qt.AlignmentFlag.AlignTop)
        body.addWidget(self.description)
        self.direction = QComboBox()
        self.direction.addItem("翻页方向 · 根据原文自动判断", "auto")
        self.direction.addItem("从右向左翻页", "rtl")
        self.direction.addItem("从左向右翻页", "ltr")
        body.addWidget(self.direction)
        destination = QHBoxLayout()
        destination.addWidget(QLabel("保存到"))
        self.path_label = QLabel()
        self.path_label.setTextFormat(Qt.TextFormat.PlainText)
        self.path_label.setMinimumWidth(1)
        destination.addWidget(self.path_label, 1)
        change = QPushButton("更改位置…")
        change.setAutoDefault(False)
        change.clicked.connect(self.pick_folder)
        destination.addWidget(change)
        body.addLayout(destination)
        body.addSpacing(4)
        footer = QHBoxLayout()
        self.summary = QLabel()
        footer.addWidget(self.summary)
        footer.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        self.submit = QPushButton()
        self.submit.setDefault(True)
        self.submit.setProperty("primary", True)
        self.submit.clicked.connect(self.accept)
        footer.addWidget(self.submit)
        body.addLayout(footer)
        self.group.buttonClicked.connect(self.refresh)
        self.group.buttons()[0].setChecked(True)
        self.refresh()

    def pick_folder(self):
        chosen = QFileDialog.getExistingDirectory(self, "选择导出位置", str(self.folder))
        if chosen:
            self.folder = Path(chosen)
            self.refresh()

    def refresh(self):
        selected = self.group.checkedButton()
        self.extension = selected.property("extension")
        self.description.setText(selected.toolTip())
        self.direction.setVisible(self.extension == ".epub")
        if self.extension in PAGE_FORMATS:
            self.target = self.folder / selected.text() if self.extension != ".png" else self.folder
            self.summary.setText(f"每页一份   ·   {self.page_count} 个文件")
        else:
            self.target = self.folder / (self.stem + self.extension)
            self.summary.setText("整章合并为 1 个文件")
        self.path_label.setToolTip(str(self.target))
        self.path_label.setText(self.path_label.fontMetrics().elidedText(
            str(self.target), Qt.TextElideMode.ElideMiddle, 300))
        self.submit.setText(f"导出 {selected.text()}")
