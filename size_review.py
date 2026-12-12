"""Chapter index for dialogue which may be too small to read."""

from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
)


class SizeReviewDialog(QDialog):
    def __init__(self, parent, rows, open_bubble):
        super().__init__(parent)
        self.setWindowTitle("字太小 · 章节校对")
        self.resize(860, 450)
        self.rows = rows
        self.open_bubble = open_bubble
        layout = QVBoxLayout(self)
        filters = QHBoxLayout()
        filters.addWidget(QLabel("实际字号低于"))
        self.min_px = QSpinBox()
        self.min_px.setRange(0, 1000)
        self.min_px.setSuffix(" px")
        self.min_px.setValue(16)
        filters.addWidget(self.min_px)
        filters.addWidget(QLabel("或低于设定字号的"))
        self.min_percent = QSpinBox()
        self.min_percent.setRange(0, 100)
        self.min_percent.setSuffix("%")
        self.min_percent.setValue(80)
        filters.addWidget(self.min_percent)
        filters.addStretch()
        layout.addLayout(filters)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["位置", "说话人", "实际字号", "设定字号", "行数", "当前译文"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.preview = QPushButton("在气泡里比较两版…")
        buttons.addButton(self.preview, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.preview.clicked.connect(self.compare)
        self.table.cellDoubleClicked.connect(lambda *_: self.compare())
        self.table.itemSelectionChanged.connect(lambda: self.preview.setEnabled(self.table.currentRow() >= 0))
        self.min_px.valueChanged.connect(self.refresh)
        self.min_percent.valueChanged.connect(self.refresh)
        self.refresh()

    def refresh(self, *_):
        rows = [r for r in self.rows if r.needs_review(self.min_px.value(), self.min_percent.value())]
        self.filtered = sorted(rows, key=lambda r: (r.fit.complete, r.fit.pixels / r.requested, r.page_number, r.order))
        self.table.setRowCount(len(rows))
        for i, r in enumerate(self.filtered):
            cells = (f"第 {r.page_number} 页 · 第 {r.order} 句", r.speaker or "—",
                     f"{r.fit.pixels} px" if r.fit.complete else "未完整排入", f"{r.requested} px",
                     str(r.fit.lines), " ".join(r.text.split()))
            for j, value in enumerate(cells):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.table.setItem(i, j, item)
        if rows:
            self.table.selectRow(0)
        self.preview.setEnabled(bool(rows))
        message = f"共 {len(self.rows)} 句有译文，{len(rows)} 句需要校对。字号使用原图像素。"
        generated = sum(r.fit is None for r in self.rows)
        if generated:
            message += f" 其中 {generated} 句为生成位图，无法读取实际字号，可从对应气泡打开本地试排。"
        self.summary.setText(message)

    def compare(self):
        index = self.table.currentRow()
        if not 0 <= index < len(self.filtered):
            return
        row = self.filtered[index]
        # Remeasure the page after returning from the editor so a resolved issue
        # drops out immediately. The callback also handles a changed page version.
        page_rows = self.open_bubble(row, self)
        if page_rows is not None:
            self.rows = [r for r in self.rows if r.page_id != row.page_id] + page_rows
            self.refresh()
