"""The chapter's way through the workbench, shown in the header: 导入 → 找对白 → 翻译 → 校对 → 导出.

Each step shows how far it has come. Clicking a step does its main job; its ▾ holds the rest.
The first step not yet done is marked as the one to do next.
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, Signal, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QApplication, QHBoxLayout, QMenu, QStyle, QWidget

PALETTES = {
    "day": dict(ink="#2F241D", muted="#6D594B", faint="#947D6B", rule="#E3D7C8", hover="#F4EBE0",
                accent="#AD330C", accent_soft=QColor(217, 67, 18, 22), accent_line=QColor(217, 67, 18, 90),
                done="#08753A", done_soft=QColor(22, 163, 74, 30), chip="#FFFFFF"),
    "night": dict(ink="#F7ECEF", muted="#A8949E", faint="#6E5D66", rule="#3A2C33", hover="#2A1F25",
                  accent="#FF92CC", accent_soft=QColor(224, 36, 159, 34), accent_line=QColor(224, 36, 159, 120),
                  done="#3DD68C", done_soft=QColor(61, 214, 140, 36), chip="#1C1418"),
}
HEIGHT = 42
MENU_ZONE = 22


class FlowStep(QAbstractButton):
    activated = Signal()

    def __init__(self, number: int, title: str, parent=None):
        super().__init__(parent)
        self.number = number
        self.title = title
        super().setText(title)
        self.clicked.connect(lambda: self.activated.emit())
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.caption = ""
        self.state = "todo"          # done, next or todo
        self.fraction = 0.0
        self.menu: QMenu | None = None
        self.mode = "day"
        self._hover = None           # "main", "menu" or None
        self._pressed = False
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(HEIGHT)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.completion = QVariantAnimation(self)
        self.completion.setDuration(180)
        self.completion.setStartValue(0.0)
        self.completion.setEndValue(1.0)
        self.completion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.completion.valueChanged.connect(lambda _: self.update())

    # -- state

    def set_menu(self, menu: QMenu):
        self.menu = menu
        self.updateGeometry()
        self.update()

    def set_progress(self, caption: str, state: str, fraction: float = 0.0, tip: str = ""):
        changed = (caption, state, round(fraction, 3)) != (self.caption, self.state, round(self.fraction, 3))
        if state != self.state:
            self.completion.stop()
            if (self.state == "next" and state == "done" and self.isVisible()
                    and QApplication.isEffectEnabled(Qt.UIEffect.UI_General)
                    and self.style().styleHint(QStyle.StyleHint.SH_Widget_Animate, None, self)):
                self.completion.start()
        self.caption, self.state, self.fraction = caption, state, max(0.0, min(1.0, fraction))
        self.setToolTip(tip)
        status = {"done": "已完成", "next": "当前步骤", "todo": "待完成"}[state]
        self.setAccessibleName(f"第 {self.number} 步，{self.title}，{status}，{caption}")
        self.setAccessibleDescription(f"{tip}。回车执行，向下键展开操作菜单。")
        if changed:
            self.updateGeometry()
            self.update()

    def set_theme(self, mode: str):
        self.mode = "night" if mode == "night" else "day"
        self.update()

    def setText(self, text: str):      # the window's old header buttons took text
        self.caption = text
        self.update()

    def text(self) -> str:
        return self.title

    def keyPressEvent(self, event):
        if event.modifiers() == Qt.KeyboardModifier.NoModifier:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if not event.isAutoRepeat():
                    self.click()
                event.accept()
                return
            if event.key() == Qt.Key.Key_Down:
                self.show_menu()
                event.accept()
                return
        super().keyPressEvent(event)

    def show_menu(self):
        if self.menu is not None and self.isEnabled():
            self.menu.popup(self.mapToGlobal(self.rect().bottomLeft()) + QPointF(0, 4).toPoint())

    # -- size

    def _fonts(self):
        title = QFont(self.font())
        title.setPixelSize(13)
        title.setWeight(QFont.Weight.DemiBold)
        caption = QFont(self.font())
        caption.setPixelSize(11)
        return title, caption

    def sizeHint(self):
        title, caption = self._fonts()
        text = max(QFontMetrics(title).horizontalAdvance(self.title),
                   QFontMetrics(caption).horizontalAdvance(self.caption), 44)
        return QSize(11 + 20 + 10 + text + 10 + (MENU_ZONE if self.menu else 0), HEIGHT)

    def minimumSizeHint(self):
        return QSize(41 + QFontMetrics(self._fonts()[0]).horizontalAdvance(self.title)
                     + (MENU_ZONE if self.menu else 8), HEIGHT)

    # -- mouse

    def _zone(self, x) -> str:
        return "menu" if self.menu is not None and x >= self.width() - MENU_ZONE else "main"

    def mouseMoveEvent(self, event):
        zone = self._zone(event.position().x())
        if zone != self._hover:
            self._hover = zone
            self.update()

    def leaveEvent(self, event):
        self._hover = None
        self._pressed = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not self._pressed:
            return
        self._pressed = False
        self.update()
        if not self.rect().contains(event.position().toPoint()):
            return
        if self._zone(event.position().x()) == "menu":
            self.show_menu()
        else:
            self.click()

    def contextMenuEvent(self, event):
        self.show_menu()

    # -- drawing

    def paintEvent(self, event):
        pal = PALETTES[self.mode]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        enabled = self.isEnabled()
        box = QRectF(self.rect()).adjusted(0.5, 3.5, -0.5, -3.5)
        is_next = self.state == "next" and enabled
        if is_next:
            p.setPen(QPen(pal["accent_line"], 1))
            p.setBrush(pal["accent_soft"])
            p.drawRoundedRect(box, 9, 9)
        if enabled and self._hover:
            p.setPen(Qt.PenStyle.NoPen)
            hover = QColor(pal["hover"]) if not is_next else QColor(pal["accent_soft"])
            if self._hover == "menu":
                part = QRectF(box.right() - MENU_ZONE, box.top(), MENU_ZONE, box.height())
                path = QPainterPath()
                path.addRoundedRect(part, 9, 9)
                p.setBrush(hover)
                p.drawPath(path)
            elif not is_next:
                p.setBrush(hover)
                p.drawRoundedRect(box, 9, 9)
            else:
                p.setBrush(pal["accent_soft"])
                p.drawRoundedRect(box, 9, 9)

        # the number, or a tick once done
        circle = QRectF(box.left() + 11, box.center().y() - 10, 20, 20)
        done = self.state == "done"
        if not enabled:
            p.setPen(QPen(QColor(pal["faint"]), 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
        elif done:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pal["done"]))
        elif is_next:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pal["accent"]))
        else:
            p.setPen(QPen(QColor(pal["faint"]), 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(circle)
        if enabled and not done and 0 < self.fraction < 1:
            ring = circle.adjusted(-3, -3, 3, 3)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(pal["rule"]), 2))
            p.drawEllipse(ring)
            arc = QPen(QColor(pal["accent"] if is_next else pal["muted"]), 2)
            arc.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(arc)
            p.drawArc(ring, 90 * 16, -int(360 * 16 * self.fraction))
        if done and enabled:
            pen = QPen(QColor("#FFFFFF" if self.mode == "day" else "#15241D"), 2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            c = circle.center()
            tick = QPainterPath(QPointF(c.x() - 4.5, c.y() + 0.2))
            corner = QPointF(c.x() - 1.2, c.y() + 3.4)
            tick.lineTo(corner)
            first_length = tick.length()
            tick.lineTo(c.x() + 4.8, c.y() - 3.2)
            if self.completion.state() == QVariantAnimation.State.Running:
                # Draw the two strokes only once as the step completes, without delaying input.
                end = tick.pointAtPercent(self.completion.currentValue())
                stroke = QPainterPath(tick.pointAtPercent(0))
                if self.completion.currentValue() > first_length / tick.length():
                    stroke.lineTo(corner)
                stroke.lineTo(end)
                tick = stroke
            p.drawPath(tick)
        else:
            number_font = QFont(self.font())
            number_font.setPixelSize(11)
            number_font.setWeight(QFont.Weight.Bold)
            p.setFont(number_font)
            p.setPen(QColor("#FFFFFF" if self.mode == "day" else "#361529") if is_next else QColor(pal["faint"] if not enabled else pal["muted"]))
            p.drawText(circle, Qt.AlignmentFlag.AlignCenter, str(self.number))

        # title and caption
        title_font, caption_font = self._fonts()
        left = circle.right() + 10
        right = box.right() - (MENU_ZONE if self.menu else 8)
        width = right - left
        p.setFont(title_font)
        p.setPen(QColor(pal["faint"] if not enabled else pal["accent"] if is_next else pal["ink"]))
        p.drawText(QRectF(left, box.top() + 3, width, 18), Qt.AlignmentFlag.AlignVCenter, self.title)
        p.setFont(caption_font)
        p.setPen(QColor(pal["faint"] if not enabled else pal["done"] if done else pal["muted"]))
        caption = QFontMetrics(caption_font).elidedText(self.caption, Qt.TextElideMode.ElideRight, int(width))
        p.drawText(QRectF(left, box.top() + 19, width, 14), Qt.AlignmentFlag.AlignVCenter, caption)

        # the menu chevron
        if self.menu is not None:
            x = box.right() - MENU_ZONE / 2
            y = box.center().y()
            shown = self._hover is not None or is_next
            pen = QPen(QColor(pal["muted"] if shown and enabled else pal["faint"]), 1.3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            chevron = QPainterPath(QPointF(x - 3, y - 1.2))
            chevron.lineTo(x, y + 1.8)
            chevron.lineTo(x + 3, y - 1.2)
            p.drawPath(chevron)
        if self.hasFocus():
            p.setPen(QPen(QColor(pal["ink"]), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(box.adjusted(1, 0, -1, 0), 9, 9)
        p.end()


class FlowBar(QWidget):
    """The five steps in a row, joined by short rules."""

    GAP = 20

    def __init__(self, titles: list[str], parent=None):
        super().__init__(parent)
        self.setObjectName("flowBar")
        self.mode = "day"
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(self.GAP)
        self.steps = [FlowStep(i, title, self) for i, title in enumerate(titles, 1)]
        for step in self.steps:
            layout.addWidget(step)

    def set_theme(self, mode: str):
        self.mode = "night" if mode == "night" else "day"
        for step in self.steps:
            step.set_theme(self.mode)
        self.update()

    def paintEvent(self, event):
        pal = PALETTES[self.mode]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for a, b in zip(self.steps, self.steps[1:]):
            y = a.geometry().center().y() + 0.5
            x1, x2 = a.geometry().right() + 6, b.geometry().left() - 6
            colour = QColor(pal["done"]) if a.state == "done" and a.isEnabled() else QColor(pal["rule"])
            pen = QPen(colour, 1.4)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(x1, y), QPointF(x2, y))
        p.end()
