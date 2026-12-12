"""Edit a sound effect with a live preview on its original page."""

from dataclasses import replace

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFormLayout, QGridLayout, QLabel, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
    QToolButton, QVBoxLayout,
)

from lettering_fonts import FONT_MENU, register_fonts
from storage import SoundEffect


class SoundEffectDialog(QDialog):
    def __init__(self, parent, effect, preview):
        super().__init__(parent)
        self.setWindowTitle("编辑拟声词")
        self.original = effect
        self.color = effect.color
        root = QVBoxLayout(self)
        form = QFormLayout()
        root.addLayout(form)
        self.words = QPlainTextEdit(effect.text)
        self.words.setPlaceholderText("输入拟声词，例如：咔哒")
        self.words.setMaximumHeight(78)
        form.addRow("文字", self.words)
        self.family = QComboBox()
        available = register_fonts()
        for language, choices in FONT_MENU.items():
            for label, family in choices:
                if family in available and self.family.findData(family) == -1:
                    self.family.addItem(f"{language} · {label}", family)
        if self.family.findData(effect.font_family) == -1:
            self.family.addItem(effect.font_family, effect.font_family)
        self.family.setCurrentIndex(self.family.findData(effect.font_family))
        form.addRow("字体", self.family)
        self.size = QSpinBox()
        self.size.setRange(1, max(1000, effect.font_size))
        self.size.setSuffix(" px")
        self.size.setValue(effect.font_size)
        form.addRow("字号上限", self.size)
        self.color_button = QPushButton(self.color)
        self.color_button.clicked.connect(self.choose_color)
        form.addRow("文字颜色", self.color_button)
        bounds = QGridLayout()
        self.dimensions = {}
        for index, (name, label) in enumerate((("x", "左"), ("y", "上"), ("width", "宽"), ("height", "高"))):
            value = getattr(effect, name)
            field = QDoubleSpinBox()
            field.setDecimals(2)
            field.setRange(min(-1000000, value) if index < 2 else 0.01, max(1000000, value))
            field.setValue(value)
            bounds.addWidget(QLabel(label), index // 2, (index % 2) * 2)
            bounds.addWidget(field, index // 2, (index % 2) * 2 + 1)
            self.dimensions[name] = field
        form.addRow("位置与大小（px）", bounds)
        self.visible_check = QCheckBox("在画布和导出中显示")
        self.visible_check.setChecked(effect.visible)
        form.addRow("", self.visible_check)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        root.addWidget(buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.submit = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.preview = preview
        for signal in (self.words.textChanged, self.family.currentIndexChanged, self.size.valueChanged,
                       self.visible_check.toggled, *(field.valueChanged for field in self.dimensions.values())):
            signal.connect(self.refresh)
        self.refresh()
        self.words.setFocus()

    def effect(self):
        return replace(self.original, text=self.words.toPlainText(), color=self.color,
                       font_family=self.family.currentData(), font_size=self.size.value(),
                       visible=self.visible_check.isChecked(),
                       **{name: field.value() for name, field in self.dimensions.items()})

    def refresh(self, *_):
        effect = self.effect()
        self.submit.setEnabled(bool(effect.text.strip()))
        self.preview(effect)

    def choose_color(self):
        color = QColorDialog.getColor(QColor(self.color), self, "拟声词颜色")
        if color.isValid():
            self.color = color.name()
            self.color_button.setText(self.color)
            self.refresh()


class SoundEffectControls(QToolButton):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.effects = []
        self.version = None
        self.layer_visible = True
        self.setText("拟声词图层")
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self)
        menu.aboutToShow.connect(self.populate)
        self.setMenu(menu)

    def reload(self):
        window = self.window
        if window.page_id is None:
            self.effects, self.version = [], None
            self.layer_visible = True
        else:
            with window.project.transaction():
                self.version = window.project.active_version(window.page_id)
                self.effects = window.project.sound_effects(window.page_id)
                self.layer_visible = window.project.sound_effect_layer_visible(window.page_id)
        self.preview(self.effects)
        suffix = " · 已隐藏" if not self.layer_visible else f" · {len(self.effects)}" if self.effects else ""
        self.setText(f"拟声词图层{suffix}")

    def preview(self, effects):
        self.window.canvas.set_sound_effects(effects if self.layer_visible else ())

    def set_visible(self, visible):
        try:
            self.window.project.set_sound_effect_layer_visible(self.window.page_id, visible,
                                                               expected_version=self.version)
        except (ValueError, KeyError) as exc:
            self.window.show_page(self.window.pages_list.currentItem())
            self.window.error(exc)
            return
        self.reload()
        self.window.schedule_flow()

    def populate(self):
        menu = self.menu()
        menu.clear()
        menu.addAction("圈选并添加拟声词…", lambda: self.draw(None))
        eye = menu.addAction("显示整个拟声词图层")
        eye.setCheckable(True)
        eye.setChecked(self.layer_visible)
        eye.triggered.connect(self.set_visible)
        if self.effects:
            menu.addSeparator()
        for effect in self.effects:
            title = " ".join(effect.text.split()) or "（空文字）"
            group = menu.addMenu(("" if effect.visible else "已隐藏 · ") + title[:36].replace("&", "&&"))
            group.addAction("编辑文字和样式…", lambda checked=False, e=effect: self.edit(e))
            group.addAction("重新圈定位置…", lambda checked=False, e=effect: self.draw(e))
            toggle = group.addAction("显示在画布和导出中")
            toggle.setCheckable(True)
            toggle.setChecked(effect.visible)
            toggle.triggered.connect(lambda checked, e=effect: self.commit(e, replace(e, visible=checked)))
            group.addAction("删除拟声词…", lambda checked=False, e=effect: self.remove(e))

    def draw(self, effect):
        self.window.draw_button.setChecked(True)
        self.window.draw_target = (effect, "sound_effect")
        self.window.statusBar().showMessage("沿拟声词要放的位置圈一圈，松开后使用外接文字框。Esc 取消。")

    def drawn(self, original, points):
        xs, ys = zip(*points)
        box = dict(x=min(xs), y=min(ys), width=max(xs) - min(xs), height=max(ys) - min(ys))
        if min(box["width"], box["height"]) <= 0:
            return
        if original is not None:
            self.commit(original, replace(original, **box))
            return
        draft = SoundEffect(max((e.id for e in self.effects), default=0) + 1,
                            self.window.page_id, self.version, **box)
        self.edit(draft, new=True)

    def edit(self, original, new=False):
        others = [e for e in self.effects if new or e.id != original.id]
        def preview(effect):
            self.preview([*others, effect])
        dialog = SoundEffectDialog(self.window, original, preview)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.commit(None if new else original, dialog.effect())
            else:
                self.preview(self.effects)
        finally:
            dialog.deleteLater()

    def remove(self, effect):
        if QMessageBox.question(self.window, "删除拟声词", f"删除「{effect.text}」？",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.commit(effect, None)

    def commit(self, original, change):
        project = self.window.project
        try:
            if change is None:
                project.delete_sound_effect(original)
            elif original is None:
                project.add_sound_effect(change.page_id, change.x, change.y, change.width, change.height,
                                         text=change.text, font_family=change.font_family, font_size=change.font_size,
                                         color=change.color, visible=change.visible, expected_version=change.version_id)
            else:
                project.update_sound_effect(original, change)
        except (ValueError, KeyError) as exc:
            self.window.show_page(self.window.pages_list.currentItem())
            self.window.error(exc)
            return
        self.reload()
        self.window.schedule_flow()
        self.window.statusBar().showMessage("拟声词图层已保存")
