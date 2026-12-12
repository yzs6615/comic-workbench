"""Ctrl+K: find any command by typing part of its name, jump to a page by number, or find a line of dialogue.

The window hands over its menus; every enabled action in them becomes a row. Typing filters the rows
(letters may be spread out, so 「导整」 finds 「导出整章图片」); Enter runs the chosen row.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import QEvent, QRectF, QSettings, QSize, Qt
from PySide6.QtGui import QAction, QColor, QFont, QFontMetrics, QKeySequence, QPainter
from PySide6.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QSizePolicy, QStyle,
    QStyledItemDelegate, QVBoxLayout, QWidget,
)

RUN_ROLE = Qt.ItemDataRole.UserRole
WHERE_ROLE = Qt.ItemDataRole.UserRole + 1
KEYS_ROLE = Qt.ItemDataRole.UserRole + 2
KIND_ROLE = Qt.ItemDataRole.UserRole + 3
RECENT_KEY = "palette/recent"

PALETTES = {
    "day": dict(card="#FFFDF8", line="#E6DACB", ink="#2F241D", muted="#8A7A6D", faint="#B5A698",
                selected="#FBE9DE", accent="#D94312", key="#F3EBE0", key_ink="#6B5B4E", field="#FFFFFF"),
    "night": dict(card="#1E161A", line="#3A2C33", ink="#F7ECEF", muted="#A8949E", faint="#6E5D66",
                  selected="#3A1530", accent="#E0249F", key="#2C2127", key_ink="#CDBAC4", field="#161013"),
}


@dataclass
class Command:
    title: str
    where: str
    run: Callable[[], None]
    keys: str = ""
    kind: str = "command"            # command, page or line
    words: str = field(default="")

    def __post_init__(self):
        self.words = f"{self.title} {self.where}".casefold()


def plain(text: str) -> str:
    """A menu label without its shortcut hint or trailing dots."""
    return text.split("\t")[0].replace("&", "").rstrip("…").rstrip(".").strip()


def commands_in(menu: QMenu, where: str, seen: set) -> list[Command]:
    if not menu.isEnabled():
        return []
    found = []
    for action in menu.actions():
        if action.isSeparator() or not action.isVisible():
            continue
        if action.menu() is not None:
            sub = action.menu()
            found += commands_in(sub, f"{where} › {plain(action.text())}", seen)
            continue
        if not action.isEnabled() or not plain(action.text()) or id(action) in seen:
            continue
        seen.add(id(action))
        found.append(command_for(action, where))
    return found


def command_for(action: QAction, where: str) -> Command:
    title = plain(action.text())
    if action.isCheckable():
        title += "（已开）" if action.isChecked() else "（已关）"
    keys = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
    if not keys and "\t" in action.text():
        keys = action.text().split("\t", 1)[1]
    return Command(title, where, action.trigger, keys)


def score(command: Command, query: str) -> float | None:
    """Higher is better; None when the letters of query are not all in the command, in order."""
    q = query.casefold().strip()
    if not q:
        return 0.0
    text = command.words
    title = command.title.casefold()
    if q in title:
        return 100 - title.index(q) - len(title) * 0.05
    if q in text:
        return 60 - text.index(q) * 0.1
    position, gaps = -1, 0
    for ch in q.replace(" ", ""):
        nxt = text.find(ch, position + 1)
        if nxt < 0:
            return None
        gaps += nxt - position - 1
        position = nxt
    return 30 - gaps * 0.5


class PaletteDelegate(QStyledItemDelegate):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner

    def sizeHint(self, option, index):
        if index.data(KIND_ROLE) == "header":
            return QSize(option.rect.width(), 28)
        return QSize(option.rect.width(), 40)

    def paint(self, painter: QPainter, option, index):
        pal = PALETTES[self.owner.mode]
        rect = QRectF(option.rect)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        base = QFont(option.font)
        if index.data(KIND_ROLE) == "header":
            font = QFont(base)
            font.setPixelSize(11)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor(pal["faint"]))
            painter.drawText(rect.adjusted(14, 8, -14, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             index.data(Qt.ItemDataRole.DisplayRole))
            painter.restore()
            return
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        card = rect.adjusted(6, 2, -6, -2)
        if selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal["selected"]))
            painter.drawRoundedRect(card, 8, 8)
            painter.setBrush(QColor(pal["accent"]))
            painter.drawRoundedRect(QRectF(card.left(), card.top() + 9, 3, card.height() - 18), 1.5, 1.5)
        right = card.right() - 10
        keys = index.data(KEYS_ROLE) or ""
        if keys:
            key_font = QFont(base)
            key_font.setPixelSize(11)
            metrics = QFontMetrics(key_font)
            painter.setFont(key_font)
            for part in reversed(keys.split("+") if len(keys) > 1 else [keys]):
                width = metrics.horizontalAdvance(part) + 12
                chip = QRectF(right - width, card.center().y() - 10, width, 20)
                painter.setPen(QColor(pal["line"]))
                painter.setBrush(QColor(pal["key"]))
                painter.drawRoundedRect(chip, 5, 5)
                painter.setPen(QColor(pal["key_ink"]))
                painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, part)
                right = chip.left() - 4
            right -= 8
        title_font = QFont(base)
        title_font.setPixelSize(14)
        painter.setFont(title_font)
        title_metrics = QFontMetrics(title_font)
        where_font = QFont(base)
        where_font.setPixelSize(12)
        where_metrics = QFontMetrics(where_font)
        left = card.left() + 16
        where = index.data(WHERE_ROLE) or ""
        where_width = min(where_metrics.horizontalAdvance(where), max(0, int((right - left) * 0.42)))
        title_width = right - left - (where_width + 12 if where else 0)
        title = title_metrics.elidedText(index.data(Qt.ItemDataRole.DisplayRole), Qt.TextElideMode.ElideRight,
                                         int(title_width))
        painter.setPen(QColor(pal["ink"]))
        painter.drawText(QRectF(left, card.top(), title_width, card.height()), Qt.AlignmentFlag.AlignVCenter, title)
        if where:
            painter.setFont(where_font)
            painter.setPen(QColor(pal["muted"]))
            x = left + title_metrics.horizontalAdvance(title) + 12
            painter.drawText(QRectF(x, card.top(), right - x, card.height()), Qt.AlignmentFlag.AlignVCenter,
                             where_metrics.elidedText(where, Qt.TextElideMode.ElideLeft, int(right - x)))
        painter.restore()


class CommandPalette(QFrame):
    """A floating card over the window: a search line and the matching commands under it."""

    WIDTH = 600

    def __init__(self, window: QWidget, find_more: Callable[[str], list[Command]] | None = None):
        super().__init__(window)
        self.window_ = window
        self.find_more = find_more
        self.mode = "day"
        self.commands: list[Command] = []
        self.setObjectName("commandPalette")
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 14, 18, 22)
        self.card = QFrame(self)
        self.card.setObjectName("paletteCard")
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(36)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 70))
        self.card.setGraphicsEffect(shadow)
        outer.addWidget(self.card)
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        self.field = QLineEdit()
        self.field.setObjectName("paletteField")
        self.field.setPlaceholderText("输入功能名、页码或对白里的字…")
        self.field.setClearButtonEnabled(True)
        self.field.textChanged.connect(self.refill)
        self.field.installEventFilter(self)
        layout.addWidget(self.field)
        self.list = QListWidget()
        self.list.setObjectName("paletteList")
        self.list.setItemDelegate(PaletteDelegate(self))
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.itemClicked.connect(self.run_item)
        layout.addWidget(self.list)
        self.hint = QFrame()
        self.hint.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        hint_row = QVBoxLayout(self.hint)
        hint_row.setContentsMargins(10, 2, 10, 2)
        self.hint_label = QLabel("↑↓ 选择　Enter 执行　Esc 关闭　·　输入数字可跳页")
        self.hint_label.setObjectName("paletteHint")
        hint_row.addWidget(self.hint_label)
        layout.addWidget(self.hint)
        self.set_theme("day")

    def set_theme(self, mode: str):
        self.mode = "night" if mode == "night" else "day"
        pal = PALETTES[self.mode]
        self.setStyleSheet(f"""
            QFrame#paletteCard {{ background: {pal['card']}; border: 1px solid {pal['line']}; border-radius: 14px; }}
            QLineEdit#paletteField {{ background: {pal['field']}; border: 1px solid {pal['line']}; border-radius: 9px;
                padding: 9px 12px; font-size: 15px; color: {pal['ink']}; selection-background-color: {pal['accent']}; }}
            QLineEdit#paletteField:focus {{ border-color: {pal['accent']}; }}
            QListWidget#paletteList {{ background: transparent; border: none; outline: none; }}
            QLabel#paletteHint {{ color: {pal['faint']}; font-size: 11px; }}
        """)
        self.list.viewport().update()

    # -- filling

    def open(self, commands: list[Command]):
        self.commands = commands
        self.field.blockSignals(True)
        self.field.clear()
        self.field.blockSignals(False)
        host = self.window_
        self.tallest = min(560, max(260, host.height() - 140))
        self.refill("")
        top_left = host.mapToGlobal(host.rect().topLeft())
        self.move(top_left.x() + (host.width() - self.WIDTH) // 2, top_left.y() + 64)
        self.show()
        self.raise_()
        self.activateWindow()
        self.field.setFocus()

    def recent(self) -> list[str]:
        value = QSettings("ComicWorkbench", "Workbench").value(RECENT_KEY, [])
        return [v for v in (value if isinstance(value, list) else [value] if value else []) if isinstance(v, str)]

    def add_header(self, text: str):
        item = QListWidgetItem(text)
        item.setData(KIND_ROLE, "header")
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        self.list.addItem(item)

    def add_command(self, command: Command):
        item = QListWidgetItem(command.title)
        item.setData(RUN_ROLE, command)
        item.setData(WHERE_ROLE, command.where)
        item.setData(KEYS_ROLE, command.keys)
        item.setData(KIND_ROLE, command.kind)
        self.list.addItem(item)

    def refill(self, text: str):
        self.list.clear()
        query = text.strip()
        if not query:
            by_title = {c.title: c for c in self.commands}
            recent = [by_title[t] for t in self.recent() if t in by_title][:5]
            if recent:
                self.add_header("最近用过")
                for command in recent:
                    self.add_command(command)
                self.add_header("全部功能")
            for command in self.commands:
                self.add_command(command)
        else:
            extra = self.find_more(query) if self.find_more else []
            ranked = sorted(((score(c, query), i, c) for i, c in enumerate(self.commands)),
                            key=lambda r: (-(r[0] if r[0] is not None else -1), r[1]))
            matches = [c for s, _, c in ranked if s is not None]
            pages = [c for c in extra if c.kind == "page"]
            lines = [c for c in extra if c.kind == "line"]
            for command in pages:
                self.add_command(command)
            if matches:
                if pages or lines:
                    self.add_header("功能")
                for command in matches[:40]:
                    self.add_command(command)
            if lines:
                self.add_header("对白")
                for command in lines:
                    self.add_command(command)
            if self.list.count() == 0:
                self.add_header(f"没有找到「{query}」")
        self.select_step(0, start=True)
        self.fit_height()

    def fit_height(self):
        """As tall as the rows need, up to the room the window gives."""
        rows = sum(40 if self.list.item(i).data(KIND_ROLE) != "header" else 28 for i in range(self.list.count()))
        frame = 14 + 22 + 8 + 8 + self.field.sizeHint().height() + 6 + 6 + self.hint.sizeHint().height()
        height = max(48, min(rows + 8, getattr(self, "tallest", 520) - frame))
        self.list.setFixedHeight(height)
        self.setFixedSize(self.WIDTH, frame + height)

    # -- keys

    def select_step(self, step: int, *, start=False):
        rows = [i for i in range(self.list.count()) if self.list.item(i).data(KIND_ROLE) != "header"]
        if not rows:
            return
        if start:
            self.list.setCurrentRow(rows[0])
            return
        current = self.list.currentRow()
        position = rows.index(current) if current in rows else -1
        self.list.setCurrentRow(rows[(position + step) % len(rows)])

    def eventFilter(self, obj, event):
        if obj is self.field and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Tab):
                self.select_step(1)
                return True
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Backtab):
                self.select_step(-1)
                return True
            if key in (Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
                self.select_step(8 if key == Qt.Key.Key_PageDown else -8)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.run_item(self.list.currentItem())
                return True
            if key == Qt.Key.Key_Escape:
                self.close()
                return True
        return super().eventFilter(obj, event)

    def run_item(self, item):
        command = item.data(RUN_ROLE) if item is not None else None
        if command is None:
            return
        self.close()
        if command.kind == "command":
            settings = QSettings("ComicWorkbench", "Workbench")
            recent = [command.title] + [t for t in self.recent() if t != command.title]
            settings.setValue(RECENT_KEY, recent[:8])
        command.run()
