"""Edit the chapter notes that the translation context builder reads."""

import sqlite3

from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QPlainTextEdit, QPushButton, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)


_LANGUAGES = [
    ("简体中文", "zh-Hans"), ("繁體中文", "zh-Hant"), ("英语", "en"), ("日语", "ja"),
    ("韩语", "ko"), ("法语", "fr"), ("德语", "de"), ("西班牙语", "es"),
    ("葡萄牙语", "pt"), ("意大利语", "it"), ("俄语", "ru"), ("泰语", "th"),
    ("印尼语", "id"), ("越南语", "vi"), ("阿拉伯语", "ar"),
]


def language_name(value: str) -> str:
    return next((label for label, tag in _LANGUAGES if tag.casefold() == value.casefold()), value) if value else ""


def language_combo(value: str = "") -> QComboBox:
    combo = QComboBox()
    combo.setEditable(True)
    combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    combo.lineEdit().setPlaceholderText("选择或输入语言")
    value = value.strip()
    combo.addItem("", "")
    for label, tag in _LANGUAGES:
        combo.addItem(label, tag)
    for index in range(combo.count()):
        if value.casefold() in (combo.itemText(index).casefold(), combo.itemData(index).casefold()):
            combo.setCurrentIndex(index)
            break
    else:
        combo.setEditText(value)
    return combo


def language_value(combo: QComboBox) -> str:
    text = combo.currentText().strip()
    for label, tag in _LANGUAGES:
        if text.casefold() in (label.casefold(), tag.casefold()):
            return tag
    return text


class NotesTable(QWidget):
    def __init__(self, fields, labels, rows, hint):
        super().__init__()
        self.fields = fields
        layout = QVBoxLayout(self)
        hint_label = QLabel(hint)
        hint_label.setWordWrap(True)
        layout.addWidget(hint_label)
        self.table = QTableWidget(0, len(fields))
        self.table.setHorizontalHeaderLabels(labels)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)
        buttons = QHBoxLayout()
        self.insert_button = QPushButton("添加一行")
        self.delete_button = QPushButton("删除选中行")
        for button in (self.insert_button, self.delete_button):
            button.setAutoDefault(False)
            buttons.addWidget(button)
        buttons.addStretch()
        layout.addLayout(buttons)
        for values in rows:
            self.append_row(values)
        self.insert_button.clicked.connect(self.add_row)
        self.delete_button.clicked.connect(self.delete_rows)
        self.table.itemSelectionChanged.connect(self.update_selection)
        self.update_selection()

    def append_row(self, values):
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, field in enumerate(self.fields):
            self.table.setItem(row, column, QTableWidgetItem(values.get(field, "")))
        return row

    def add_row(self):
        row = self.append_row({})
        self.table.setCurrentCell(row, 0)
        self.table.editItem(self.table.item(row, 0))

    def delete_rows(self):
        selected = {idx.row() for idx in self.table.selectedIndexes()}
        for row in sorted(selected, reverse=True):
            self.table.removeRow(row)
        self.update_selection()

    def update_selection(self):
        self.delete_button.setEnabled(bool(self.table.selectedIndexes()))

    def values(self):
        result = []
        for row in range(self.table.rowCount()):
            value = {key: self.table.item(row, col).text().strip() for col, key in enumerate(self.fields)}
            if any(value.values()):
                result.append(value)
        return result


class ChapterNotesDialog(QDialog):
    def __init__(self, parent, project):
        super().__init__(parent)
        self.project = project
        self.original = project.translation_metadata()
        self.setWindowTitle("章节资料")
        self.resize(730, 510)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        overview = QWidget()
        form = QFormLayout(overview)
        self.synopsis = QPlainTextEdit(self.original["synopsis"])
        self.chapter_summary = QPlainTextEdit(self.original["chapter_summary"])
        self.synopsis.setPlaceholderText("作品设定、背景和主要人物")
        self.chapter_summary.setPlaceholderText("本章发生了什么？可记下场景变化、伏笔和结尾揭示。")
        form.addRow("作品简介", self.synopsis)
        form.addRow("本章剧情", self.chapter_summary)
        self.language = language_combo(self.original["reference_language"])
        form.addRow("称呼与术语的译入语言", self.language)
        self.tabs.addTab(overview, "作品与剧情")
        self.tables = {}
        for key, title, fields, labels, hint in [
            ("characters", "人物口吻", ("name", "voice"), ("角色名", "说话习惯"),
             "角色名应与气泡里的名字一致。可记录角色在正式或亲密场合的说话习惯。"),
            ("relationships", "对话关系", ("speaker", "listener", "relationship", "address"),
             ("说话人", "听话人", "两人的关系", "对听话人的称呼"),
             "按说话方向填写，例如小林对陈老师称“老师”。陈老师对小林的称呼可以另加一行。"),
            ("glossary", "术语表", ("source", "target"), ("原词", "约定译法"),
             "填写作品里的地名、组织或专有词及约定译法。译入语言在「作品与剧情」中选择。"),
        ]:
            table = NotesTable(fields, labels, self.original[key], hint)
            self.tables[key] = table
            self.tabs.addTab(table, title)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setStyleSheet("color: #8e302a;")
        self.error.hide()
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存资料")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self):
        # Commit an active cell editor before collecting its item text (e.g. Enter to save).
        if self.focusWidget():
            self.focusWidget().clearFocus()
        values = {key: table.values() for key, table in self.tables.items()}
        values.update(synopsis=self.synopsis.toPlainText().strip(),
                      chapter_summary=self.chapter_summary.toPlainText().strip(),
                      reference_language=language_value(self.language))
        try:
            for row in values["glossary"]:
                if not row["target"]:
                    self.tabs.setCurrentWidget(self.tables["glossary"])
                    raise ValueError(f"请填写术语「{row['source']}」的约定译法。")
            if values != self.original:
                with self.project.transaction():
                    if self.project.translation_metadata() != self.original:
                        raise ValueError("章节资料已在其他窗口修改，请取消后重新打开。")
                    self.project.save_translation_metadata(values)
        except (ValueError, sqlite3.Error, OSError) as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        super().accept()


def edit_chapter_notes(parent, project) -> bool:
    dialog = ChapterNotesDialog(parent, project)
    try:
        return dialog.exec() == QDialog.DialogCode.Accepted
    finally:
        dialog.deleteLater()
