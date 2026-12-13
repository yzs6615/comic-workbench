"""The canvas's zoom at a glance: − 63% + , with the usual sizes one click away."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QToolButton


class ZoomControl(QFrame):
    zoomIn = Signal()
    zoomOut = Signal()
    fit = Signal()
    actual = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("zoomControl")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.out_button = self._button("−", "缩小（Ctrl+-）", self.zoomOut.emit, "zoomStep")
        self.value_button = self._button("100%", "缩放比例", None, "zoomValue")
        self.value_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.value_button)
        menu.addAction("适合窗口\tF / Ctrl+0", self.fit.emit)
        menu.addAction("原大 100%\tCtrl+1", lambda: self.actual.emit(1.0))
        menu.addAction("放大到 200%", lambda: self.actual.emit(2.0))
        menu.addSeparator()
        menu.addAction("滚轮翻页，放大后先滚动。Ctrl+滚轮缩放，拖动平移").setEnabled(False)
        self.value_button.setMenu(menu)
        self.in_button = self._button("+", "放大（Ctrl+=）", self.zoomIn.emit, "zoomStep")
        for button in (self.out_button, self.value_button, self.in_button):
            layout.addWidget(button)

    def _button(self, text, tip, slot, name):
        button = QToolButton(self)
        button.setObjectName(name)
        button.setText(text)
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setAutoRaise(True)
        if slot:
            button.clicked.connect(slot)
        return button

    def set_zoom(self, scale: float, fitted: bool = False):
        self.value_button.setText(f"{round(scale * 100)}%")
        self.value_button.setToolTip("缩放比例 · 适合窗口" if fitted else "缩放比例 · 点按选择常用大小")

    def text(self) -> str:
        return self.value_button.text()


class CornerFrame(QFrame):
    """A frame that keeps one small widget floating over its bottom-right corner."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.corner = None

    def set_corner(self, widget):
        self.corner = widget
        widget.setParent(self)
        widget.installEventFilter(self)
        self.place()

    def place(self):
        if self.corner is None:
            return
        hint = self.corner.sizeHint()
        self.corner.setGeometry(self.width() - hint.width() - 28, self.height() - hint.height() - 26,
                                hint.width(), hint.height())
        self.corner.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place()

    def eventFilter(self, obj, event):
        if obj is self.corner and event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Show,
                                                   QEvent.Type.StyleChange):
            self.place()
        return False
