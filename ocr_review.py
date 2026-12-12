"""Review OCR lines in original page coordinates before writing them to a project."""

from dataclasses import dataclass

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPainterPath, QPolygonF
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from canvas import ComicCanvas
from storage import Bubble


@dataclass
class Candidate:
    id: int
    points: list[tuple[float, float]]
    text: str
    bounds: tuple[float, float, float, float]
    blocked: bool
    checked: bool


def polygon_path(points):
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
    path.closeSubpath()
    return path


def path_area(path):
    total = 0.0
    for polygon in path.toFillPolygons():
        points = list(polygon)
        pairs = zip(points, points[1:] + points[:1])
        total += abs(sum(a.x() * b.y() - a.y() * b.x() for a, b in pairs)) / 2
    return total


def prepare_candidates(lines, existing):
    occupied = [polygon_path(b.points) for b in existing]
    geometry = [(p, p.boundingRect(), path_area(p)) for p in occupied]
    candidates = []
    for line in lines:
        path = polygon_path(line.points)
        bounds = path.boundingRect()
        area = path_area(path)
        if area <= 0 or not line.text.strip():
            continue
        blocked = any(
            other_area > 0 and rect.intersects(bounds)
            and path_area(path.intersected(other)) >= 0.65 * min(area, other_area)
            for other, rect, other_area in geometry
        )
        candidates.append(Candidate(len(candidates) + 1, list(line.points), line.text,
                                    bounds.getCoords(), blocked, not blocked))
    return candidates


def reading_order(candidates, right_to_left=False):
    """Group intersecting text rows, then order horizontally within each row."""
    remaining = sorted(candidates, key=lambda c: (c.bounds[1], c.bounds[0]))
    ordered = []
    while remaining:
        anchor, *rest = remaining
        top, bottom = anchor.bounds[1], anchor.bounds[3]
        row, remaining = [anchor], []
        for candidate in rest:
            y1, y2 = candidate.bounds[1], candidate.bounds[3]
            overlap = min(bottom, y2) - max(top, y1)
            if overlap >= 0.5 * min(bottom - top, y2 - y1):
                row.append(candidate)
            else:
                remaining.append(candidate)
        row.sort(key=lambda c: -c.bounds[2] if right_to_left else c.bounds[0])
        ordered.extend(row)
    return ordered


class OcrReviewDialog(QDialog):
    def __init__(self, parent, image, lines, existing):
        super().__init__(parent)
        self.setWindowTitle("校对本页识别结果")
        self.resize(980, 680)
        self.candidates = {c.id: c for c in prepare_candidates(lines, existing)}
        layout = QVBoxLayout(self)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.preview = ComicCanvas()
        self.preview.set_page(image, [Bubble(c.id, 0, c.points) for c in self.candidates.values()])
        split.addWidget(self.preview)
        panel = QWidget()
        side = QVBoxLayout(panel)
        side.addWidget(QLabel("阅读顺序"))
        self.direction = QComboBox()
        self.direction.addItems(["从上到下，同排从左到右", "从上到下，同排从右到左"])
        side.addWidget(self.direction)
        self.list = QListWidget()
        side.addWidget(self.list, 2)
        move = QHBoxLayout()
        self.move_up = QPushButton("上移")
        self.move_down = QPushButton("下移")
        self.move_up.clicked.connect(self.move_current_up)
        self.move_down.clicked.connect(self.move_current_down)
        for button in (self.move_up, self.move_down):
            button.setAutoDefault(False)
            move.addWidget(button)
        side.addLayout(move)
        side.addWidget(QLabel("原文"))
        self.source = QPlainTextEdit()
        side.addWidget(self.source, 1)
        note = QLabel("遇到两个气泡被识别为一条，可取消勾选，回到页面分别圈选识别。")
        note.setWordWrap(True)
        side.addWidget(note)
        split.addWidget(panel)
        split.setSizes([600, 340])
        layout.addWidget(split)
        footer = QHBoxLayout()
        self.status = QLabel()
        footer.addWidget(self.status, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("添加所选对白")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        footer.addWidget(buttons)
        layout.addLayout(footer)
        self.source.textChanged.connect(self.edit_text)
        self.list.currentRowChanged.connect(self.select_row)
        self.list.itemChanged.connect(self.check_row)
        self.preview.regionSelected.connect(self.select_on_page)
        self.direction.currentIndexChanged.connect(self.reorder)
        self.reorder()

    def current_candidate(self):
        item = self.list.currentItem()
        return self.candidates[item.data(Qt.ItemDataRole.UserRole)] if item else None

    @staticmethod
    def caption(candidate):
        text = " ".join(candidate.text.split()) or "（空白原文）"
        return "已有区域 · " + text if candidate.blocked else text

    def reorder(self):
        selected = self.current_candidate()
        ordered = reading_order(self.candidates.values(), self.direction.currentIndex() == 1)
        self.list.blockSignals(True)
        self.list.clear()
        for candidate in ordered:
            item = QListWidgetItem(self.caption(candidate))
            item.setData(Qt.ItemDataRole.UserRole, candidate.id)
            if candidate.blocked:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                item.setToolTip("与工程中已有的对白区域重合，本次跳过。")
            else:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if candidate.checked else Qt.CheckState.Unchecked)
            self.list.addItem(item)
        row = next((i for i, c in enumerate(ordered) if selected and c.id == selected.id), 0)
        self.list.setCurrentRow(row if ordered else -1)
        self.list.blockSignals(False)
        self.select_row()
        self.update_status()

    def move_current(self, offset):
        row = self.list.currentRow()
        dest = row + offset
        if row < 0 or not 0 <= dest < self.list.count():
            return
        item = self.list.takeItem(row)
        self.list.insertItem(dest, item)
        self.list.setCurrentRow(dest)

    def move_current_up(self):
        self.move_current(-1)

    def move_current_down(self):
        self.move_current(1)

    def select_row(self):
        candidate = self.current_candidate()
        self.source.blockSignals(True)
        self.source.setPlainText(candidate.text if candidate else "")
        self.source.setEnabled(bool(candidate and not candidate.blocked))
        self.source.blockSignals(False)
        self.preview.select_bubble(candidate.id if candidate else None)
        row = self.list.currentRow()
        self.move_up.setEnabled(row > 0)
        self.move_down.setEnabled(0 <= row < self.list.count() - 1)

    def select_on_page(self, candidate_id):
        for row in range(self.list.count()):
            if self.list.item(row).data(Qt.ItemDataRole.UserRole) == candidate_id:
                self.list.setCurrentRow(row)
                return
        self.list.setCurrentRow(-1)

    def check_row(self, item):
        candidate = self.candidates[item.data(Qt.ItemDataRole.UserRole)]
        candidate.checked = not candidate.blocked and item.checkState() == Qt.CheckState.Checked
        self.update_status()

    def edit_text(self):
        candidate = self.current_candidate()
        if candidate and not candidate.blocked:
            candidate.text = self.source.toPlainText()
            self.list.currentItem().setText(self.caption(candidate))
            self.update_status()

    def selected_lines(self):
        selected = []
        for row in range(self.list.count()):
            candidate = self.candidates[self.list.item(row).data(Qt.ItemDataRole.UserRole)]
            text = candidate.text.strip()
            if candidate.checked and not candidate.blocked and text:
                selected.append((list(candidate.points), text))
        return selected

    def update_status(self):
        count = len(self.selected_lines())
        blocked = sum(c.blocked for c in self.candidates.values())
        self.status.setText(f"将添加 {count} 条对白" + (f"　跳过 {blocked} 条已有区域" if blocked else ""))
        self.confirm.setEnabled(count > 0)


def review_lines(parent, image, lines, existing):
    dialog = OcrReviewDialog(parent, image, lines, existing)
    try:
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return dialog.selected_lines()
        return None
    finally:
        dialog.deleteLater()
