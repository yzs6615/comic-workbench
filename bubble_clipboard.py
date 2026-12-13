"""Copy a dialogue and its lettering without sharing database identity or review links."""
from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

from PySide6.QtCore import QMimeData
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox, QPlainTextEdit, QTextEdit


_MIME = "application/x-comic-workbench-dialogue"


def _bounds(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def _place(source, page, existing, target):
    """Move all three outlines together. Shrink only if they cannot fit the page."""
    paths = (source.points, source.erase_points, source.layout_points)
    x, y, right, bottom = _bounds(p for path in paths if path for p in path)
    width, height = page.width(), page.height()
    scale = min(1., width / max(1., right - x), height / max(1., bottom - y))
    left, top, last_x, last_y = _bounds(source.points)
    dx, dy = (left - x) * scale, (top - y) * scale
    anchor_x, anchor_y = x, y
    if target is not None:
        anchor_x = target.x() - ((left + last_x) / 2 - x) * scale
        anchor_y = target.y() - ((top + last_y) / 2 - y) * scale
    # Repeated paste and Ctrl+D should not hide a copy exactly behind the original.
    occupied = {(round(a), round(b)) for a, b, _, _ in (_bounds(r.points) for r in existing)}
    max_x = max(0., width - (right - x) * scale)
    max_y = max(0., height - (bottom - y) * scale)
    base_x = min(max(0., round(anchor_x)), max_x)
    base_y = min(max(0., round(anchor_y)), max_y)
    for i in range(len(existing) + 1):
        for direction_x, direction_y in ((1, 1), (-1, -1), (1, -1), (-1, 1)):
            nx = min(max(0., base_x + direction_x * 24 * i), max_x)
            ny = min(max(0., base_y + direction_y * 24 * i), max_y)
            if (round(nx + dx), round(ny + dy)) not in occupied:
                break
        else:
            continue
        break
    else:
        raise ValueError("这里没有足够的空位。请将鼠标移到页面其他位置，再按 Ctrl+V。")

    def move(path):
        if path is not None:
            return [(nx + (px - x) * scale, ny + (py - y) * scale) for px, py in path]

    return replace(source, points=move(source.points), erase_points=move(source.erase_points),
                   layout_points=move(source.layout_points), font_size=max(1, round(source.font_size * scale)),
                   font_base_size=max(1, round(source.font_base_size * scale)) if source.font_base_size else None)


class BubbleClipboard:
    # Only an opaque token and ordinary pasteable text leave this process.
    # Keep a single independent snapshot, usable across workbench windows.
    _copied = None

    def _can_copy_dialogue(self):
        if not self.adds_to_current() or self.page_id is None:
            self.statusBar().showMessage("请先打开要编辑的漫画页。")
            return False
        if self.job is not None or self.canvas.is_busy():
            self.statusBar().showMessage("请等当前操作结束后再试。")
            return False
        return self.finish_role_input()

    def _copy_selection(self):
        if not self._can_copy_dialogue():
            return None
        bubble = self.current_region()
        if bubble is None:
            self.statusBar().showMessage("先单击画布上的对白，再复制。")
        return bubble

    def copy_bubble(self):
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit)):
            focus.copy()
            return
        bubble = self._copy_selection()
        if bubble is None:
            return
        token = uuid4().hex.encode("ascii")
        BubbleClipboard._copied = (token, deepcopy(bubble))
        mime = QMimeData()
        mime.setData(_MIME, token)
        mime.setText(bubble.translation or bubble.source)
        QApplication.clipboard().setMimeData(mime)
        self.statusBar().showMessage("已复制对白和排版。将鼠标移到目标位置，按 Ctrl+V 粘贴。")

    def duplicate_bubble(self):
        if isinstance(QApplication.focusWidget(), (QLineEdit, QTextEdit, QPlainTextEdit)):
            return
        bubble = self._copy_selection()
        if bubble is not None:
            self._insert_copy(bubble, None, "创建对白副本")

    def paste_copied_bubble(self, mime):
        if not mime.hasFormat(_MIME):
            return False
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit)):
            focus.paste()
            return True
        if not self.adds_to_current():
            QMessageBox.information(self, "先选择粘贴位置",
                                    "剪贴板里是一处对白。请先打开工程或导入漫画，再在画布上按 Ctrl+V。")
            return True
        if not self._copied or bytes(mime.data(_MIME)) != self._copied[0]:
            self.statusBar().showMessage("这份对白副本已过期，请重新复制。")
            return True
        if self._can_copy_dialogue():
            view = self.canvas.viewport()
            # A context menu moves the pointer away from the intended paste site.
            origin = getattr(self, "_paste_origin", None)
            pos = view.mapFromGlobal(origin if origin is not None else QCursor.pos())
            point = self.canvas.mapToScene(pos)
            inside = view.rect().contains(pos) and self.canvas.sceneRect().contains(point)
            self._insert_copy(self._copied[1], point if inside else None, "粘贴对白")
        return True

    def _insert_copy(self, source, target, label):
        try:
            with self.project.transaction():
                current = self.project.bubbles(self.page_id)
                if current != self.regions:
                    raise ValueError("本页对白已在其他窗口更改，请重新载入本页再粘贴。")
                positioned = _place(source, self.canvas.sceneRect(), current, target)
                new = self.project.add_bubble(self.page_id, positioned.points)
                bubble = replace(positioned, id=new.id, page_id=new.page_id, version_id=new.version_id,
                                 review_revision=0)
                self.project.update_bubble(bubble, preserve_translation_state=True)
                self.project.set_shape_manual(bubble.id)
                if source.gen_mode:
                    bubble = self.project.set_generated_lettering(
                        bubble, source.generated_ink, model=source.gen_model, note=source.gen_note)
            self.remember({"kind": "create", "page": new.page_id, "version": new.version_id,
                           "ids": [new.id], "before_order": [b.id for b in current], "label": label})
            self.draw_button.setChecked(False)
            self.set_mode("normal")
            self.regions = current + [bubble]
            self.canvas.set_bubbles(self.regions)
            self.refresh_regions(new.id)
            self.canvas.reveal(new.id)
            self.canvas.setFocus()
            self.statusBar().showMessage("已创建独立对白。双击可编辑译文，按 Ctrl+Z 撤销。")
        except Exception as exc:
            self.error(exc)
