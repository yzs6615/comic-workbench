"""Launch screen: painted screentone backdrop, hero artwork, recent projects."""

from __future__ import annotations

import json
import math
import os
import random
import tempfile
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSettings, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QIcon, QImage, QLinearGradient, QPainter,
    QPainterPath, QPainterPathStroker, QPen, QPixmap, QPolygonF, QRadialGradient, QTransform,
)
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QToolButton,
    QVBoxLayout, QWidget,
)

from lettering_fonts import qt_family, register_fonts


ICON_ROOT = Path(__file__).resolve().parent / "ui_icons"
RECENT_KEY = "ui/recent_projects"
RECENT_LIMIT = 8

PALETTES = {
    "day": {
        "bg": ("#FBF7F0", "#F6EFE5", "#F0E6D9"),
        "tone": (205, 92, 40), "tone_alpha": 46,
        "glows": (((255, 140, 80), 64, 0.68, 0.50, 0.42),),
        "ink": "#14100C", "muted": "#7D6D60",
        "accent": "#D94312",
        "headline": ("#FF8A4A", "#E24A16", "#B9350A"),
        "paper": "#FFFDF9", "page_ink": "#1A1410",
        "card": "#FFFDF8", "card_border": "#E8DED1",
        "shadow": (90, 52, 24, 96),
        "select": "#D94312", "tag_bg": "#D94312", "tag_text": "#FFFFFF",
        "sfx": "#E24A16",
    },
    "night": {
        "bg": ("#1A1219", "#141015", "#0F1016"),
        "tone": (214, 31, 181), "tone_alpha": 58,
        "glows": (((214, 31, 181), 58, 0.62, 0.40, 0.36),
                  ((59, 182, 236), 42, 0.86, 0.80, 0.30)),
        "ink": "#FAF0F3", "muted": "#A8939D",
        "accent": "#E04BC4",
        "headline": ("#F15A29", "#D61FB5", "#3BB6EC"),
        "paper": "#F6F1EE", "page_ink": "#1A1214",
        "card": "#201820", "card_border": "#3A2B35",
        "shadow": (0, 0, 0, 170),
        "select": "#3BB6EC", "tag_bg": "#3BB6EC", "tag_text": "#07202C",
        "sfx": "#D61FB5",
    },
}


def _mode(theme: str) -> str:
    return "night" if theme == "night" else "day"


def _font(family: str, pixel: float, weight=QFont.Weight.Normal, spacing: float = 0.0) -> QFont:
    font = QFont(qt_family(family))
    font.setPixelSize(max(1, round(pixel)))
    font.setWeight(weight)
    if spacing:
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


# ---------------------------------------------------------------- recent projects

def _settings() -> QSettings:
    return QSettings("ComicWorkbench", "Workbench")


def _stored_recent() -> list[dict]:
    raw = _settings().value(RECENT_KEY, "")
    try:
        data = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        return []
    return [item for item in data if isinstance(item, dict) and "path" in item]


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _is_temporary(path: Path) -> bool:
    try:
        return path.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    except (OSError, ValueError):
        return False


def remember_recent_project(path) -> None:
    """Put a project at the top of the launch screen's list (temp folders are ignored)."""
    path = Path(path)
    if _is_temporary(path):
        return
    try:
        path = path.resolve()
    except OSError:
        pass
    items = [item for item in _stored_recent() if not _same_path(str(item["path"]), str(path))]
    items.insert(0, {"path": str(path), "opened": time.time()})
    _settings().setValue(RECENT_KEY, json.dumps(items[:RECENT_LIMIT], ensure_ascii=False))


def load_recent_projects(limit: int = 4) -> list[tuple[Path, float]]:
    entries = []
    for item in _stored_recent():
        try:
            path, opened = Path(item["path"]), float(item.get("opened", 0))
        except (TypeError, ValueError):
            continue
        if path.is_file():
            entries.append((path, opened))
        if len(entries) >= limit:
            break
    return entries


def relative_time(stamp: float, now: float | None = None) -> str:
    now = time.time() if now is None else now
    delta = max(0, now - stamp)
    if delta < 60:
        return "刚刚"
    if delta < 3600:
        return f"{int(delta // 60)} 分钟前"
    if delta < 86400:
        return f"{int(delta // 3600)} 小时前"
    if delta < 2 * 86400:
        return "昨天"
    if delta < 7 * 86400:
        return f"{int(delta // 86400)} 天前"
    day = datetime.fromtimestamp(stamp)
    return f"{day.month}月{day.day}日"


def _elide_middle(text: str, limit: int = 44) -> str:
    if len(text) <= limit:
        return text
    head = limit // 3
    return f"{text[:head]}…{text[-(limit - head - 1):]}"


# ---------------------------------------------------------------- small widgets

class _LayoutButton(QPushButton):
    """A push button whose size follows the labels laid out inside it."""

    minimum_height = 40

    def sizeHint(self):
        hint = self.layout().sizeHint()
        return QSize(hint.width(), max(self.minimum_height, hint.height()))

    def minimumSizeHint(self):
        return self.sizeHint()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return) and not event.modifiers():
            if not event.isAutoRepeat():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def _passive(self, *labels):
        for label in labels:
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


class CtaButton(_LayoutButton):
    minimum_height = 42

    def __init__(self, text: str, keys: str = "", *, primary: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("ctaButton")
        if primary:
            self.setProperty("primary", True)
        self.setAccessibleName(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        tone = "primary" if primary else "secondary"
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 0, 12 if keys else 20, 0)
        row.setSpacing(14)
        label = QLabel(text)
        label.setObjectName("ctaText")
        label.setProperty("tone", tone)
        row.addWidget(label, 0, Qt.AlignmentFlag.AlignVCenter)
        self._passive(label)
        if keys:
            kbd = QLabel(keys)
            kbd.setObjectName("ctaKbd")
            kbd.setProperty("tone", tone)
            row.addWidget(kbd, 0, Qt.AlignmentFlag.AlignVCenter)
            self._passive(kbd)
            self.setToolTip(f"{text}（{keys}）")


class RecentRow(_LayoutButton):
    minimum_height = 50

    def __init__(self, path: Path, opened: float, now: float | None = None, parent=None):
        super().__init__(parent)
        self.path = path
        self.setObjectName("recentRow")
        self.setAccessibleName(f"打开最近的工程 {path.stem}")
        self.setToolTip(str(path))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 7, 14, 7)
        row.setSpacing(12)
        glyph = QLabel(path.stem[:1].upper() or "漫")
        glyph.setObjectName("recentGlyph")
        glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        glyph.setFixedSize(32, 32)
        row.addWidget(glyph)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(1)
        name = QLabel(path.stem)
        name.setObjectName("recentName")
        folder = QLabel(_elide_middle(str(path.parent)))
        folder.setObjectName("recentPath")
        text.addWidget(name)
        text.addWidget(folder)
        row.addLayout(text, 1)
        when = QLabel(relative_time(opened, now))
        when.setObjectName("recentTime")
        row.addWidget(when, 0, Qt.AlignmentFlag.AlignVCenter)
        self._passive(glyph, name, folder, when)


class RecentPanel(QWidget):
    openRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        head = QHBoxLayout()
        head.setContentsMargins(2, 0, 2, 0)
        caption = QLabel("最近打开")
        caption.setObjectName("sectionCaption")
        head.addWidget(caption)
        rule = QFrame()
        rule.setObjectName("captionRule")
        head.addWidget(rule, 1, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(head)
        self.rows = QVBoxLayout()
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(2)
        layout.addLayout(self.rows)
        self.empty = QLabel("打开过的漫画会显示在这里。\n没有素材？点「试用示例」，练习修改译文和导出。")
        self.empty.setObjectName("recentEmpty")
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty)
        self.limit = 4

    def set_entries(self, entries, now: float | None = None):
        while self.rows.count():
            widget = self.rows.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        for path, opened in entries:
            row = RecentRow(Path(path), opened, now)
            row.clicked.connect(lambda _=False, target=row.path: self.openRequested.emit(target))
            self.rows.addWidget(row)
        self.empty.setVisible(not entries)
        self.set_limit(self.limit)

    def set_limit(self, limit: int):
        self.limit = limit
        for index in range(self.rows.count()):
            self.rows.itemAt(index).widget().setVisible(index < limit)


class ThemeSegment(QFrame):
    themeChosen = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("themeSegment")
        self.mode = "day"
        row = QHBoxLayout(self)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(2)
        group = QButtonGroup(self)
        group.setExclusive(True)
        self.buttons = {}
        for mode, text, tip in (("day", "白天", "白昼主题 · 高能增长"), ("night", "夜间", "夜晚主题 · 声波霓虹")):
            button = QToolButton()
            button.setObjectName("themeSegBtn")
            button.setText(text)
            button.setToolTip(f"{tip}（Ctrl+Shift+T 切换）")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setIconSize(QSize(14, 14))
            button.clicked.connect(lambda _=False, chosen=mode: self._choose(chosen))
            group.addButton(button)
            row.addWidget(button)
            self.buttons[mode] = button

    def _choose(self, mode):
        if mode != self.mode:
            self.themeChosen.emit(mode)
        else:
            self.buttons[mode].setChecked(True)

    def set_mode(self, mode: str):
        self.mode = _mode(mode)
        for name, button in self.buttons.items():
            button.setChecked(name == self.mode)
            icon = ICON_ROOT / self.mode / ("sun.svg" if name == "day" else "moon.svg")
            button.setIcon(QIcon(str(icon)))


class GradientHeadline(QWidget):
    """Display headline: ink lines, last line filled with the theme's accent gradient."""

    def __init__(self, lines, parent=None):
        super().__init__(parent)
        self.lines = tuple(lines)
        self.palette_ = PALETTES["day"]
        self.display = _font("Smiley Sans", 60, QFont.Weight.Normal, 1.0)
        self.gap = 4

    def set_pixel_size(self, pixel: int):
        if self.display.pixelSize() != pixel:
            self.display = _font("Smiley Sans", pixel, QFont.Weight.Normal, 1.0)
            self.updateGeometry()
            self.update()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("".join(self.lines))

    def set_theme(self, mode):
        self.palette_ = PALETTES[_mode(mode)]
        self.update()

    def sizeHint(self):
        metrics = QFontMetricsF(self.display)
        width = max(metrics.horizontalAdvance(line) for line in self.lines) + 16
        height = metrics.height() * len(self.lines) + self.gap * (len(self.lines) - 1)
        return QSize(math.ceil(width), math.ceil(height))

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setFont(self.display)
        metrics = QFontMetricsF(self.display)
        baseline = metrics.ascent()
        for index, line in enumerate(self.lines):
            if index == len(self.lines) - 1:
                width = metrics.horizontalAdvance(line)
                gradient = QLinearGradient(0, 0, width, 0)
                stops = self.palette_["headline"]
                for i, color in enumerate(stops):
                    gradient.setColorAt(i / (len(stops) - 1), QColor(color))
                painter.setPen(QPen(QBrush(gradient), 1))
            else:
                painter.setPen(QColor(self.palette_["ink"]))
            painter.drawText(QPointF(0, baseline), line)
            baseline += metrics.height() + self.gap


# ---------------------------------------------------------------- hero artwork

PAGE_W, PAGE_H = 280.0, 392.0
DESIGN_W, DESIGN_H = 610.0, 560.0
PANELS = (QRectF(14, 14, 252, 150), QRectF(14, 172, 120, 206), QRectF(142, 172, 124, 206))
BUBBLE_TOP = QRectF(150, 26, 102, 118)
BUBBLE_LOW = QRectF(156, 194, 98, 120)


def _bubble_path(rect: QRectF, tail) -> QPainterPath:
    path = QPainterPath()
    path.addEllipse(rect)
    spike = QPainterPath()
    spike.addPolygon(QPolygonF([QPointF(x, y) for x, y in tail]))
    spike.closeSubpath()
    return path.united(spike)


def _halftone(painter: QPainter, rect: QRectF, color: QColor, spacing: float, radius_at):
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    row = 0
    y = rect.top()
    while y <= rect.bottom() + spacing:
        x = rect.left() + (spacing / 2 if row % 2 else 0)
        while x <= rect.right() + spacing:
            radius = radius_at(x, y)
            if radius > 0.25:
                painter.drawEllipse(QPointF(x, y), radius, radius)
            x += spacing
        y += spacing * 0.866
        row += 1


def _vertical_text(painter: QPainter, center_x: float, top: float, text: str, step: float):
    metrics = QFontMetricsF(painter.font())
    for index, char in enumerate(text):
        width = metrics.horizontalAdvance(char)
        painter.drawText(QPointF(center_x - width / 2, top + metrics.ascent() + index * step), char)


def _centered_lines(painter: QPainter, rect: QRectF, lines, leading: float):
    metrics = QFontMetricsF(painter.font())
    total = leading * (len(lines) - 1) + metrics.height()
    y = rect.center().y() - total / 2 + metrics.ascent()
    for line in lines:
        width = metrics.horizontalAdvance(line)
        painter.drawText(QPointF(rect.center().x() - width / 2, y), line)
        y += leading


def _outlined_text(painter: QPainter, origin: QPointF, text: str, font: QFont, fill: QColor,
                   outline: QColor, width: float):
    path = QPainterPath()
    path.addText(origin, font, text)
    stroker = QPainterPathStroker()
    stroker.setWidth(width)
    stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(outline)
    painter.drawPath(stroker.createStroke(path).united(path))
    painter.setBrush(fill)
    painter.drawPath(path)


def _draw_page(painter: QPainter, pal: dict, translated: bool):
    ink = QColor(pal["page_ink"])
    paper = QColor(pal["paper"])
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(paper)
    painter.drawRoundedRect(QRectF(0, 0, PAGE_W, PAGE_H), 3, 3)

    top, left, right = PANELS
    tone = QColor(ink)
    tone.setAlpha(150)

    # Panel 1: a graded screentone sky.
    painter.save()
    painter.setClipRect(top)
    _halftone(painter, top, tone, 6.2,
              lambda x, y: 2.5 * max(0.0, 1 - (y - top.top()) / (top.height() * 0.92)) ** 1.25)
    painter.restore()

    # Panel 2: speed lines bursting around the sound effect.
    painter.save()
    painter.setClipRect(left)
    rng = random.Random(11)
    centre = left.center() + QPointF(0, 6)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(ink)
    for i in range(64):
        angle = i * math.tau / 64 + rng.uniform(-0.03, 0.03)
        inner = 34 + rng.uniform(0, 18)
        half = rng.uniform(0.012, 0.03)
        outer = 190
        a = QPointF(centre.x() + math.cos(angle) * inner, centre.y() + math.sin(angle) * inner)
        b = QPointF(centre.x() + math.cos(angle - half) * outer, centre.y() + math.sin(angle - half) * outer)
        c = QPointF(centre.x() + math.cos(angle + half) * outer, centre.y() + math.sin(angle + half) * outer)
        painter.drawPolygon(QPolygonF([a, b, c]))
    painter.restore()

    # Panel 3: flat light tone along the floor.
    painter.save()
    floor = QRectF(right.left(), right.top() + 140, right.width(), right.height() - 140)
    painter.setClipRect(floor)
    light = QColor(ink)
    light.setAlpha(110)
    _halftone(painter, floor, light, 4.6, lambda x, y: 1.05)
    painter.restore()

    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(ink, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.SquareCap, Qt.PenJoinStyle.MiterJoin))
    for panel in PANELS:
        painter.drawRect(panel)

    bubble_pen = QPen(ink, 1.7)
    bubble_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(bubble_pen)
    painter.setBrush(QColor("#FFFFFF"))
    painter.drawPath(_bubble_path(BUBBLE_TOP, ((168, 126), (146, 156), (186, 134))))
    painter.drawPath(_bubble_path(BUBBLE_LOW, ((176, 204), (150, 180), (194, 198))))

    painter.setPen(ink)
    if translated:
        painter.setFont(_font("Noto Sans CJK SC", 15, QFont.Weight.Bold))
        _centered_lines(painter, BUBBLE_TOP.adjusted(0, -2, 0, -2), ("我们", "走吧！"), 20)
        _centered_lines(painter, BUBBLE_LOW, ("还没", "结束呢"), 20)
        sfx_font = _font("ZCOOL KuaiLe", 46)
        sfx = "怦！"
        sfx_fill = QColor(pal["sfx"])
    else:
        painter.setFont(_font("Shippori Antique", 14))
        _vertical_text(painter, BUBBLE_TOP.center().x(), BUBBLE_TOP.top() + 22, "行こうか！", 15.5)
        _vertical_text(painter, BUBBLE_LOW.center().x() + 9, BUBBLE_LOW.top() + 28, "まだ終わ", 15.5)
        _vertical_text(painter, BUBBLE_LOW.center().x() - 9, BUBBLE_LOW.top() + 28, "ってない", 15.5)
        sfx_font = _font("Dela Gothic One", 30)
        sfx = "ドキッ"
        sfx_fill = ink

    metrics = QFontMetricsF(sfx_font)
    painter.save()
    painter.translate(centre)
    painter.rotate(-12)
    origin = QPointF(-metrics.horizontalAdvance(sfx) / 2, metrics.ascent() / 2 - 4)
    _outlined_text(painter, origin, sfx, sfx_font, sfx_fill, QColor("#FFFFFF"), 7)
    painter.restore()

    if translated:
        _draw_selection(painter, pal, BUBBLE_LOW.adjusted(-6, -6, 6, 6), "阿明 → 小悠")


def _draw_selection(painter: QPainter, pal: dict, rect: QRectF, tag: str):
    select = QColor(pal["select"])
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(select, 1.4))
    painter.drawRect(rect)
    painter.setBrush(QColor("#FFFFFF"))
    for corner in (rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight()):
        painter.drawRect(QRectF(corner.x() - 3, corner.y() - 3, 6, 6))
    font = _font("Noto Sans CJK SC", 9.5, QFont.Weight.Bold)
    metrics = QFontMetricsF(font)
    pill = QRectF(rect.left(), rect.top() - 19, metrics.horizontalAdvance(tag) + 12, 15)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(pal["tag_bg"]))
    painter.drawRoundedRect(pill, 3.5, 3.5)
    painter.setPen(QColor(pal["tag_text"]))
    painter.setFont(font)
    painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, tag)


def _draw_card(painter: QPainter, pal: dict, rect: QRectF):
    painter.setPen(QPen(QColor(pal["card_border"]), 1))
    painter.setBrush(QColor(pal["card"]))
    painter.drawRoundedRect(rect, 12, 12)
    ink, muted, accent = QColor(pal["ink"]), QColor(pal["muted"]), QColor(pal["accent"])
    x0, x1 = rect.left() + 18, rect.left() + rect.width() * 0.56
    caption = _font("Noto Sans CJK SC", 10, QFont.Weight.DemiBold, 0.6)
    painter.setFont(caption)
    painter.setPen(muted)
    painter.drawText(QPointF(x0, rect.top() + 24), "原文 · 日语")
    painter.drawText(QPointF(x1, rect.top() + 24), "译文 · 简体中文")
    painter.setFont(_font("Shippori Antique", 17))
    painter.setPen(ink)
    painter.drawText(QPointF(x0, rect.top() + 52), "行こうか！")
    painter.setFont(_font("Noto Sans CJK SC", 17, QFont.Weight.Bold))
    painter.setPen(accent)
    painter.drawText(QPointF(x1, rect.top() + 52), "我们走吧！")
    arrow_y = rect.top() + 45
    ax0, ax1 = x1 - 34, x1 - 14
    painter.setPen(QPen(muted, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.drawLine(QPointF(ax0, arrow_y), QPointF(ax1, arrow_y))
    painter.drawPolyline(QPolygonF([QPointF(ax1 - 4, arrow_y - 4), QPointF(ax1, arrow_y), QPointF(ax1 - 4, arrow_y + 4)]))
    rule = QColor(pal["card_border"])
    painter.setPen(QPen(rule, 1))
    painter.drawLine(QPointF(rect.left() + 16, rect.top() + 66), QPointF(rect.right() - 16, rect.top() + 66))
    painter.setFont(_font("Noto Sans CJK SC", 10))
    painter.setPen(muted)
    painter.setBrush(accent)
    painter.drawEllipse(QPointF(x0 + 3, rect.top() + 81), 3, 3)
    painter.drawText(QPointF(x0 + 12, rect.top() + 85), "阿明 → 小悠  ·  参考整章上下文  ·  语气：催促")


def _draw_fit_pill(painter: QPainter, pal: dict, rect: QRectF):
    painter.setPen(QPen(QColor(pal["card_border"]), 1))
    painter.setBrush(QColor(pal["card"]))
    painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
    centre = QPointF(rect.left() + 18, rect.center().y())
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(pal["accent"]))
    painter.drawEllipse(centre, 8, 8)
    painter.setPen(QPen(QColor("#FFFFFF"), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.drawPolyline(QPolygonF([centre + QPointF(-3.6, 0.2), centre + QPointF(-1, 2.8), centre + QPointF(3.8, -2.6)]))
    painter.setPen(QColor(pal["ink"]))
    painter.setFont(_font("Noto Sans CJK SC", 11, QFont.Weight.DemiBold))
    painter.drawText(QRectF(rect.left() + 32, rect.top(), rect.width() - 40, rect.height()),
                     Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "嵌字已贴合气泡 · 24 px")


class HeroArtwork(QWidget):
    """Original page behind, translated page in front, and the editor's cues on top."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = "day"
        self.cache = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(340, 360)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_theme(self, mode):
        self.mode = _mode(mode)
        self.cache = None
        self.update()

    def resizeEvent(self, event):
        self.cache = None
        super().resizeEvent(event)

    def paintEvent(self, _event):
        if self.cache is None or self.cache.deviceIndependentSize().toSize() != self.size():
            self.cache = self.render_art()
        QPainter(self).drawPixmap(0, 0, self.cache)

    def render_art(self) -> QPixmap:
        ratio = self.devicePixelRatioF()
        width, height = self.width(), self.height()
        pixmap = QPixmap(max(1, round(width * ratio)), max(1, round(height * ratio)))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        pal = PALETTES[self.mode]
        scale = min(width / DESIGN_W, height / DESIGN_H, 1.3)
        base = QTransform()
        base.translate((width - DESIGN_W * scale) / 2, (height - DESIGN_H * scale) / 2)
        base.scale(scale, scale)

        def placed(cx, cy, angle):
            transform = QTransform(base)
            transform.translate(cx, cy)
            transform.rotate(angle)
            transform.translate(-PAGE_W / 2, -PAGE_H / 2)
            return transform

        page = QPainterPath()
        page.addRoundedRect(QRectF(0, 0, PAGE_W, PAGE_H), 3, 3)
        back, front = placed(184, 232, -10), placed(396, 300, 4)
        card_rect = QRectF(40, 440, 300, 96)
        pill_rect = QRectF(414, 66, 176, 34)
        card_path = QPainterPath()
        card_path.addRoundedRect(card_rect, 12, 12)
        pill_path = QPainterPath()
        pill_path.addRoundedRect(pill_rect, 17, 17)

        painter = QPainter(pixmap)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                               | QPainter.RenderHint.SmoothPixmapTransform)
        for transform, path, blur, drop, draw in (
            (back, page, 22, 14, lambda: _draw_page(painter, pal, False)),
            (front, page, 26, 18, lambda: _draw_page(painter, pal, True)),
            (base, card_path, 18, 10, lambda: _draw_card(painter, pal, card_rect)),
            (base, pill_path, 14, 6, lambda: _draw_fit_pill(painter, pal, pill_rect)),
        ):
            self.drop_shadow(painter, pixmap, transform, path, pal["shadow"], blur * scale, drop * scale)
            painter.setTransform(transform)
            draw()
            painter.resetTransform()
        painter.end()
        return pixmap

    @staticmethod
    def drop_shadow(painter, pixmap, transform, path, rgba, blur, drop):
        ratio = pixmap.devicePixelRatio()
        size = pixmap.size()
        mask = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
        mask.fill(Qt.GlobalColor.transparent)
        shade = QPainter(mask)
        shade.setRenderHint(QPainter.RenderHint.Antialiasing)
        shade.setTransform(transform * QTransform.fromTranslate(0, drop) * QTransform.fromScale(ratio, ratio))
        shade.fillPath(path, QColor(*rgba))
        shade.end()
        factor = max(2.0, blur * ratio / 3)
        small = mask.scaled(max(1, round(size.width() / factor)), max(1, round(size.height() / factor)),
                            Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        small = small.scaled(max(1, round(size.width() / factor * 2)), max(1, round(size.height() / factor * 2)),
                             Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        soft = small.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        painter.resetTransform()
        painter.drawImage(QRectF(0, 0, size.width() / ratio, size.height() / ratio), soft)


# ---------------------------------------------------------------- launch screen

class HomeView(QWidget):
    importRequested = Signal()
    folderRequested = Signal()
    practiceRequested = Signal()
    helpRequested = Signal()
    newRequested = Signal()
    openRequested = Signal()
    libraryRequested = Signal()
    recentRequested = Signal(object)
    themeRequested = Signal(str)

    def __init__(self, theme: str = "day", parent=None):
        super().__init__(parent)
        register_fonts()
        self.setObjectName("homePage")
        self.mode = _mode(theme)
        self.backdrop = None

        root = QVBoxLayout(self)
        root.setContentsMargins(36, 22, 36, 20)
        root.setSpacing(0)

        header = QHBoxLayout()
        header.setSpacing(10)
        self.brand_mark = QLabel()
        self.brand_mark.setFixedSize(28, 28)
        header.addWidget(self.brand_mark)
        wordmark = QLabel("漫译工作台")
        wordmark.setObjectName("homeWordmark")
        header.addWidget(wordmark)
        wordmark_sub = QLabel("Comic Workbench")
        wordmark_sub.setObjectName("homeWordmarkSub")
        header.addWidget(wordmark_sub)
        header.addStretch(1)
        self.help_button = QPushButton("操作指南  F1")
        self.help_button.setObjectName("linkButton")
        self.help_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.help_button.clicked.connect(self.helpRequested)
        header.addWidget(self.help_button)
        self.theme_segment = ThemeSegment()
        self.theme_segment.themeChosen.connect(self.themeRequested)
        header.addWidget(self.theme_segment)
        root.addLayout(header)

        body = QHBoxLayout()
        body.setContentsMargins(30, 0, 0, 0)
        body.setSpacing(28)
        column = QWidget()
        column.setMinimumWidth(400)
        column.setMaximumWidth(480)
        left = QVBoxLayout(column)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(0)
        left.addStretch(3)

        eyebrow_row = QHBoxLayout()
        eyebrow_row.setSpacing(10)
        eyebrow_rule = QFrame()
        eyebrow_rule.setObjectName("homeEyebrowRule")
        eyebrow_row.addWidget(eyebrow_rule, 0, Qt.AlignmentFlag.AlignVCenter)
        eyebrow = QLabel("漫画翻译  ·  角色嵌字  ·  双语阅读")
        eyebrow.setObjectName("homeEyebrow")
        eyebrow.setFont(_font("Noto Sans CJK SC", 12.5, QFont.Weight.Bold, 1.6))
        eyebrow_row.addWidget(eyebrow)
        eyebrow_row.addStretch(1)
        left.addLayout(eyebrow_row)
        left.addSpacing(14)

        self.headline = GradientHeadline(("译好每一句，", "嵌回每一格。"))
        left.addWidget(self.headline)
        left.addSpacing(18)

        body_text = QLabel("第一次用，选几张漫画图片或拖入文件夹。\n"
                           "工作台会自动保存，跟着顶部提示就能完成翻译和导出。")
        body_text.setObjectName("homeBody")
        body_text.setWordWrap(True)
        left.addWidget(body_text)
        left.addSpacing(30)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.import_button = import_button = CtaButton("导入图片…", "Ctrl+I", primary=True)
        import_button.setToolTip("选择一张或多张原图，自动建立工程（Ctrl+I）")
        import_button.clicked.connect(self.importRequested)
        actions.addWidget(import_button)
        self.folder_button = CtaButton("导入文件夹…")
        self.folder_button.setToolTip("选择单章或整部漫画，多章会分开保存到书架（Ctrl+Shift+I）")
        self.folder_button.clicked.connect(self.folderRequested)
        actions.addWidget(self.folder_button)
        open_button = CtaButton("打开工程…")
        open_button.setToolTip("继续编辑保存过的漫画工程（Ctrl+O）")
        open_button.clicked.connect(self.openRequested)
        actions.addWidget(open_button)
        shelf_button = QPushButton("作品书架")
        shelf_button.setObjectName("linkButton")
        shelf_button.setCursor(Qt.CursorShape.PointingHandCursor)
        shelf_button.clicked.connect(self.libraryRequested)
        header.insertWidget(header.indexOf(self.help_button), shelf_button)
        actions.addStretch(1)
        left.addLayout(actions)
        left.addSpacing(12)
        hint_row = QHBoxLayout()
        hint_row.setContentsMargins(2, 0, 0, 0)
        hint_row.setSpacing(4)
        hint = QLabel("粘贴截图  Ctrl+V")
        hint.setObjectName("homeHint")
        hint_row.addWidget(hint)
        blank_button = QPushButton("新建空工程")
        blank_button.setObjectName("homeHintLink")
        blank_button.setCursor(Qt.CursorShape.PointingHandCursor)
        blank_button.setToolTip("先建一个空工程，之后再导入页面（Ctrl+N）")
        blank_button.clicked.connect(self.newRequested)
        hint_row.addSpacing(10)
        hint_row.addWidget(blank_button)
        hint_row.addSpacing(10)
        self.practice = QPushButton("试用示例")
        self.practice.setObjectName("homeHintLink")
        self.practice.setCursor(Qt.CursorShape.PointingHandCursor)
        self.practice.setToolTip("新建一份独立练习，改两句译文再导出，无需联网。")
        self.practice.clicked.connect(self.practiceRequested)
        hint_row.addWidget(self.practice)
        hint_row.addStretch(1)
        left.addLayout(hint_row)
        left.addSpacing(10)
        self.chain = QCheckBox("自动接续    识别后打开翻译设置，发送前由你确认")
        self.chain.setToolTip("本次使用有效。发送前由你确认，导出时可选择格式。")
        left.addWidget(self.chain)
        left.addSpacing(16)

        self.recent = RecentPanel()
        self.recent.openRequested.connect(self.recentRequested)
        left.addWidget(self.recent)
        left.addStretch(4)
        body.addWidget(column, 0)

        self.artwork = HeroArtwork()
        body.addWidget(self.artwork, 1)
        root.addLayout(body, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(30, 0, 0, 0)
        features = QLabel("随时按 F1 查看操作指南，按 F6 定位下一步")
        features.setObjectName("homeFooter")
        footer.addWidget(features)
        footer.addStretch(1)
        hint = QLabel("Ctrl+Shift+T  切换昼夜")
        hint.setObjectName("homeFooter")
        footer.addWidget(hint)
        root.addLayout(footer)

        self.set_theme(self.mode)

    # -- theme & data

    def set_theme(self, mode: str, icon: QIcon | None = None):
        self.mode = _mode(mode)
        self.backdrop = None
        if icon is not None:
            self.brand_mark.setPixmap(icon.pixmap(28, 28))
        self.theme_segment.set_mode(self.mode)
        self.headline.set_theme(self.mode)
        self.artwork.set_theme(self.mode)
        self.update()

    def set_recent(self, entries, now: float | None = None):
        self.recent.set_entries(entries, now)

    # -- painting

    def resizeEvent(self, event):
        self.backdrop = None
        height = event.size().height()
        self.headline.set_pixel_size(60 if height >= 720 else 50)
        self.recent.set_limit(4 if height >= 800 else 3 if height >= 740 else 2)
        super().resizeEvent(event)

    def paintEvent(self, _event):
        if self.backdrop is None or self.backdrop.deviceIndependentSize().toSize() != self.size():
            self.backdrop = self.render_backdrop()
        QPainter(self).drawPixmap(0, 0, self.backdrop)

    def render_backdrop(self) -> QPixmap:
        ratio = self.devicePixelRatioF()
        width, height = max(1, self.width()), max(1, self.height())
        pixmap = QPixmap(round(width * ratio), round(height * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pal = PALETTES[self.mode]
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        wash = QLinearGradient(0, 0, width, height)
        for i, color in enumerate(pal["bg"]):
            wash.setColorAt(i / (len(pal["bg"]) - 1), QColor(color))
        painter.fillRect(QRectF(0, 0, width, height), wash)

        for rgb, alpha, fx, fy, fr in pal["glows"]:
            centre = QPointF(width * fx, height * fy)
            glow = QRadialGradient(centre, max(width, height) * fr)
            glow.setColorAt(0.0, QColor(*rgb, alpha))
            glow.setColorAt(0.55, QColor(*rgb, alpha // 3))
            glow.setColorAt(1.0, QColor(*rgb, 0))
            painter.fillRect(QRectF(0, 0, width, height), glow)

        focus = QPointF(width * 1.02, -height * 0.06)
        reach = math.hypot(width, height) * 0.56
        tone = QColor(*pal["tone"], pal["tone_alpha"])

        def dot(x, y):
            fade = 1 - math.hypot(x - focus.x(), y - focus.y()) / reach
            return 3.6 * fade ** 1.6 if fade > 0 else 0

        _halftone(painter, QRectF(width * 0.35, 0, width * 0.65, height * 0.75), tone, 13, dot)
        painter.end()
        return pixmap
