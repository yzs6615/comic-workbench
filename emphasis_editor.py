"""Mark a selection in the plain-text translation editor without changing its text."""

from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtWidgets import QMenu, QTextEdit, QToolButton

from emphasis import python_offset, qt_offset, validate_ranges


class EmphasisMenu(QToolButton):
    def __init__(self, editor, save, parent=None):
        super().__init__(parent)
        self.editor = editor
        self.save = save
        self.region = None
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setToolTip("在译文中选中文字，可加粗或取消所选部分。下划线标出当前强调词。")
        menu = QMenu(self)
        self.add_selection = menu.addAction("加粗选中文字", lambda: self.edit("add"))
        self.remove_selection = menu.addAction("取消选中文字的加粗", lambda: self.edit("remove"))
        self.clear = menu.addAction("整句取消局部强调", lambda: self.save(()))
        menu.addSeparator()
        self.unlock = menu.addAction("下次翻译允许模型选择强调词", lambda: self.save(None))
        menu.aboutToShow.connect(self.update_actions)
        self.setMenu(menu)
        self.set_region(None)

    def set_region(self, region):
        self.region = region
        spans = region.emphasis if region else ()
        marks = []
        for start, end in spans:
            mark = QTextEdit.ExtraSelection()
            mark.cursor = self.editor.textCursor()
            mark.cursor.setPosition(qt_offset(region.translation, start))
            mark.cursor.setPosition(qt_offset(region.translation, end), QTextCursor.MoveMode.KeepAnchor)
            mark.format.setFontUnderline(True)
            mark.format.setUnderlineColor(QColor("#116854"))
            marks.append(mark)
        self.editor.setExtraSelections(marks)
        count = f" · {len(spans)}" if spans else ""
        self.setText(f"句内强调{count} ▾")
        self.setEnabled(bool(region and region.translation.strip()))

    def selection(self):
        cursor = self.editor.textCursor()
        if not self.region or not cursor.hasSelection():
            return None
        text = self.region.translation
        start, end = python_offset(text, cursor.selectionStart()), python_offset(text, cursor.selectionEnd())
        validate_ranges(text, [(start, end)])
        return start, end

    def update_actions(self):
        try:
            selection = self.selection()
        except ValueError:
            selection = None
        self.add_selection.setEnabled(bool(selection))
        self.remove_selection.setEnabled(bool(selection and any(
            a < selection[1] and b > selection[0] for a, b in self.region.emphasis)))
        self.clear.setEnabled(bool(self.region and (self.region.emphasis or self.region.emphasis_source != "manual")))
        self.unlock.setEnabled(bool(self.region and self.region.emphasis_source == "manual"))

    def edit(self, operation):
        selection = self.selection()
        if not selection:
            return
        start, end = selection
        spans = []
        for left, right in self.region.emphasis:
            if right <= start or end <= left:
                spans.append((left, right))
            elif operation == "add":
                start, end = min(start, left), max(end, right)
            else:
                if left < start:
                    spans.append((left, start))
                if right > end:
                    spans.append((end, right))
        if operation == "add":
            spans.append((start, end))
        self.save(tuple(sorted((a, b) for a, b in spans if self.region.translation[a:b].strip())))
