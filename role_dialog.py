"""Review independent speaker and listener proposals against the actual comic page."""

from PySide6.QtCore import QObject, QPointF, QRunnable, QThreadPool, Qt, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGraphicsScene,
    QGraphicsView, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QPlainTextEdit, QPushButton,
    QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)
from pathlib import Path

from role_vision import build_role_request, parse_roles, request_roles
from variant_dialog import _api_config


class _Signals(QObject):
    done = Signal(object, str)


class _VisionJob(QRunnable):
    def __init__(self, config, request, signals):
        super().__init__()
        self.config, self.request = config, request
        self.signals = signals
        self.cancelled = False

    def run(self):
        try:
            answers = request_roles(self.config, self.request)
        except Exception as exc:
            if not self.cancelled:
                try:
                    self.signals.done.emit(None, str(exc))
                except RuntimeError:
                    pass
        else:
            if not self.cancelled:
                try:
                    self.signals.done.emit(answers, "")
                except RuntimeError:
                    pass


class _PageView(QGraphicsView):
    clicked = Signal(object)

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(self.ViewportAnchor.AnchorUnderMouse)
        self.setDragMode(self.DragMode.ScrollHandDrag)
        self.setAccessibleName("带对白编号的漫画页")
        self.setToolTip("点击气泡定位对白，滚轮缩放，拖动平移。")
        self._start = None
        self._fit = True
        self.outline = None

    def show_request(self, req):
        image = QImage.fromData(req.image_png)
        if image.isNull():
            raise ValueError("无法显示这张编号页图。")
        self.scene().clear()
        self.scene().addPixmap(QPixmap.fromImage(image))
        self.outline = self.scene().addPolygon(QPolygonF(), QPen(QColor("#e07419"), 2))
        self.setSceneRect(0, 0, image.width(), image.height())
        self.scale_x, self.scale_y = image.width()/req.width, image.height()/req.height
        if self._fit:
            self.fit_page()

    def highlight(self, bubble):
        if self.outline is not None:
            self.outline.setPolygon(QPolygonF([QPointF(x*self.scale_x, y*self.scale_y)
                                               for x, y in bubble.points]))

    def fit_page(self):
        self._fit = True
        if not self.sceneRect().isEmpty():
            self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._fit:
            self.fit_page()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta and .015 < self.transform().m11() * (1.2 if delta > 0 else 1/1.2) < 12:
            self._fit = False
            factor = 1.2 if delta > 0 else 1/1.2
            self.scale(factor, factor)
        event.accept()

    def mousePressEvent(self, event):
        self._start = event.position() if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        click = self._start is not None and (event.position()-self._start).manhattanLength() < 6
        self._start = None
        super().mouseReleaseEvent(event)
        if click:
            p = self.mapToScene(event.position().toPoint())
            if self.sceneRect().contains(p):
                self.clicked.emit(QPointF(p.x()/self.scale_x, p.y()/self.scale_y))


class WorkBuddyRoleExchange(QDialog):
    def __init__(self, request, parent):
        super().__init__(parent)
        self.request = request
        self.answers = None
        self.setWindowTitle("用 WorkBuddy 看图")
        self.resize(580, 470)
        layout = QVBoxLayout(self)
        guide = QLabel("在支持看图的 WorkBuddy 新任务里，先粘贴编号页图，再粘贴提示并发送。"
                       "也可以将 PNG 保存后作为附件上传。")
        guide.setWordWrap(True)
        layout.addWidget(guide)
        row = QHBoxLayout()
        layout.addLayout(row)
        for title, slot in (("复制编号页图", self.copy_image), ("保存 PNG…", self.save_image),
                            ("复制提示", self.copy_prompt)):
            button = QPushButton(title)
            button.clicked.connect(slot)
            row.addWidget(button)
        self.prompt = QPlainTextEdit(request.prompt)
        self.prompt.setReadOnly(True)
        layout.addWidget(self.prompt, 1)
        self.reply = QPlainTextEdit()
        self.reply.setPlaceholderText("粘贴 WorkBuddy 的完整 JSON 回复")
        layout.addWidget(self.reply, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("核对识别建议")
        buttons.accepted.connect(self.validate_reply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def copy_image(self):
        QApplication.clipboard().setImage(QImage.fromData(self.request.image_png))
        self.status.setText("已复制页图，请先粘贴到 WorkBuddy 对话。")

    def save_image(self):
        path, _ = QFileDialog.getSaveFileName(self, "保存编号页图", "看图判角.png", "PNG 图片 (*.png)")
        if path:
            try:
                Path(path).write_bytes(self.request.image_png)
                self.status.setText("编号页图已保存。")
            except OSError as exc:
                self.status.setText(str(exc))

    def copy_prompt(self):
        QApplication.clipboard().setText(self.request.prompt)
        self.status.setText("已复制文字提示。")

    def validate_reply(self):
        try:
            self.answers = parse_roles(self.reply.toPlainText(), self.request)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.accept()


def _label(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class RoleDialog(QDialog):
    def __init__(self, project, page_id, parent=None, *, model_config=None):
        super().__init__(parent)
        self.project, self.page_id, self.model_config = project, page_id, model_config
        self.anchors = []
        self.request = build_role_request(project, page_id)
        self.originals = {b.id: b for b in self.request.bubbles}
        self.drafts = {b.id: [b.speaker, b.listener] for b in self.request.bubbles}
        self.changes = {}
        self.answers = {}
        self._loading = self._closed = False
        self.touched = set()
        self._task = None
        self.setWindowTitle("看图校对说话人与听话人")
        self.resize(1030, 720)

        layout = QVBoxLayout(self)
        split = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(split, 1)
        left = QWidget()
        lcol = QVBoxLayout(left)
        self.page = _PageView()
        self.page.show_request(self.request)
        self.page.clicked.connect(self.page_clicked)
        lcol.addWidget(self.page, 1)
        tools = QHBoxLayout()
        lcol.addLayout(tools)
        fit = QPushButton("适合整页")
        fit.clicked.connect(self.page.fit_page)
        tools.addWidget(fit)
        self.anchor = QPushButton("在图上标记人物")
        self.anchor.setCheckable(True)
        self.anchor.toggled.connect(self.anchor_mode)
        tools.addWidget(self.anchor)
        self.undo_anchor = QPushButton("撤销人物标记")
        self.undo_anchor.clicked.connect(self.remove_anchor)
        self.undo_anchor.setEnabled(False)
        tools.addWidget(self.undo_anchor)
        split.addWidget(left)

        right = QWidget()
        column = QVBoxLayout(right)
        self.table = QTreeWidget()
        self.table.setHeaderLabels(["气泡", "原文", "校对"])
        self.table.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setRootIsDecorated(False)
        self.items = {}
        for b in self.request.bubbles:
            item = QTreeWidgetItem([f"B{b.id}", b.source, ""])
            item.setData(0, Qt.ItemDataRole.UserRole, b.id)
            item.setToolTip(1, b.source)
            self.table.addTopLevelItem(item)
            self.items[b.id] = item
        self.table.setColumnWidth(0, 53)
        self.table.setColumnWidth(2, 95)
        self.table.currentItemChanged.connect(self.select)
        column.addWidget(self.table, 1)

        self.line = _label()
        column.addWidget(self.line)
        form = QFormLayout()
        column.addLayout(form)
        self.fields, self.proposals, self.use_buttons = [], [], []
        names = sorted(set(self.request.names) | {v for sides in self.drafts.values() for v in sides if v})
        for side, title in enumerate(("说话人", "听话人")):
            field = QComboBox()
            field.setAccessibleName(title)
            field.setEditable(True)
            field.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            field.addItems(["", *names])
            field.lineEdit().setPlaceholderText("未知，可选择或输入人物名")
            field.currentTextChanged.connect(self.edited)
            self.fields.append(field)
            form.addRow(title, field)
            info = _label()
            self.proposals.append(info)
            form.addRow(info)
            button = QPushButton(f"采用{title}建议")
            button.setProperty("roleSide", side)
            button.clicked.connect(self.use_proposal)
            self.use_buttons.append(button)
            form.addRow(button)
        self.voice = _label()
        column.addWidget(self.voice)
        revert = QPushButton("这句恢复原标注")
        revert.clicked.connect(self.reset_line)
        column.addWidget(revert)
        split.addWidget(right)
        split.setSizes([560, 420])
        self.status = _label()
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.api = QPushButton("发送页图给视觉模型…")
        self.api.clicked.connect(self.run_api)
        actions.addWidget(self.api)
        self.workbuddy = QPushButton("用 WorkBuddy 看图…")
        self.workbuddy.clicked.connect(self.run_workbuddy)
        actions.addWidget(self.workbuddy)
        actions.addStretch()
        self.fill_clear = QPushButton("填入明确的空缺")
        self.fill_clear.clicked.connect(self.fill_confident)
        actions.addWidget(self.fill_clear)
        self.apply = QPushButton("确认角色修改")
        self.apply.setProperty("primary", True)
        self.apply.clicked.connect(self.apply_changes)
        actions.addWidget(self.apply)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.table.setCurrentItem(self.table.topLevelItem(0))
        self.refresh()

    def current_id(self):
        item = self.table.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def select(self, *_):
        ident = self.current_id()
        if ident is None:
            return
        self._loading = True
        try:
            for field, text in zip(self.fields, self.drafts[ident]):
                field.setCurrentText(text)
        finally:
            self._loading = False
        self.page.highlight(self.originals[ident])
        self.refresh()

    def edited(self):
        ident = self.current_id()
        if self._loading or ident is None:
            return
        for side, field in enumerate(self.fields):
            if self.sender() is field:
                self.touched.add((ident, side))
            self.drafts[ident][side] = field.currentText().strip()
        self.refresh()

    def reset_line(self):
        ident = self.current_id()
        if ident is not None:
            b = self.originals[ident]
            self.drafts[ident] = [b.speaker, b.listener]
            self.touched.update(((ident, 0), (ident, 1)))
            self.select()

    def use_proposal(self):
        side = self.sender().property("roleSide")
        suggestion = self.answers[self.current_id()]
        role = (suggestion.speaker, suggestion.listener)[side]
        if role.name:
            self.fields[side].setCurrentText(role.name)

    def confident_blanks(self):
        for ident, suggestion in self.answers.items():
            for side, role in enumerate((suggestion.speaker, suggestion.listener)):
                if (role.confidence == "high" and role.name and not self.drafts[ident][side]
                        and (ident, side) not in self.touched):
                    yield ident, side, role.name

    def fill_confident(self):
        for ident, side, name in self.confident_blanks():
            self.drafts[ident][side] = name
        self.select()

    def refresh(self):
        self.changes = {i: tuple(pair) for i, pair in self.drafts.items()
                        if tuple(pair) != (self.originals[i].speaker, self.originals[i].listener)}
        for i, item in self.items.items():
            suggestion = self.answers.get(i)
            warnings = []
            if suggestion and any(role.confidence != "high" for role in (suggestion.speaker, suggestion.listener)):
                warnings.append("待判断")
            elif suggestion:
                warnings.append("较确定")
            if i in self.changes:
                warnings.append("已修改")
            item.setText(2, " · ".join(warnings))
        self.apply.setEnabled(bool(self.changes))
        self.fill_clear.setEnabled(any(self.confident_blanks()))
        self.apply.setText(f"确认 {len(self.changes)} 处角色修改" if self.changes else "确认角色修改")
        ident = self.current_id()
        if ident is None:
            return
        b = self.originals[ident]
        self.line.setText(f"B{ident}　{b.source or b.translation}")
        suggestion = self.answers.get(ident)
        for side, (label, button) in enumerate(zip(self.proposals, self.use_buttons)):
            role = (suggestion.speaker, suggestion.listener)[side] if suggestion else None
            label.setVisible(role is not None)
            button.setVisible(bool(role and role.name))
            if role:
                level = {"high": "较确定", "low": "需人工判断", "unknown": "未知"}[role.confidence]
                label.setText(f"{level} · {role.name or '人物未定'}　{role.evidence}")
        self.voice.setText("画外音 · 请结合相邻分镜确认发声者。" if suggestion and suggestion.offscreen else "")
        self.voice.setVisible(bool(self.voice.text()))

    def anchor_mode(self, checked):
        self.status.setText("点击画面中的人物，再选择或输入名字。" if checked else "")

    def page_clicked(self, point):
        if self.anchor.isChecked():
            name, ok = QInputDialog.getItem(self, "标记人物", "人物名称", list(self.request.names), editable=True)
            self.anchor.setChecked(False)
            if ok and name.strip():
                self.set_anchors([*self.anchors, (name.strip(), round(point.x()), round(point.y()))])
            return
        for b in reversed(self.request.bubbles):
            polygon = QPolygonF([QPointF(x, y) for x, y in b.points])
            if polygon.containsPoint(point, Qt.FillRule.OddEvenFill):
                self.table.setCurrentItem(self.items[b.id])
                break

    def remove_anchor(self):
        if self.anchors:
            self.set_anchors(self.anchors[:-1])

    def set_anchors(self, anchors):
        try:
            request = build_role_request(self.project, self.page_id, anchors=anchors)
            if tuple(request.bubbles) != tuple(self.originals.values()):
                raise ValueError("页面对白已经变化，请重新打开校对。")
        except (ValueError, OSError, KeyError) as exc:
            self.status.setText(str(exc))
            return
        self.anchors, self.request, self.answers = anchors, request, {}
        self.undo_anchor.setEnabled(bool(anchors))
        self.page.show_request(request)
        for field in self.fields:
            for name in request.names:
                if field.findText(name) < 0:
                    field.addItem(name)
        self.select()
        self.status.setText("人物标记已更新，下次看图时一起发送。")

    def run_workbuddy(self):
        if self._task:
            return
        box = WorkBuddyRoleExchange(self.request, self)
        if box.exec():
            self.receive(box.answers, "")
        box.deleteLater()

    def run_api(self):
        if self._task:
            return
        config = _api_config(self, self.model_config, title="看图判断对白角色", submit_text="发送编号页图和对白")
        if config is None:
            return
        self.model_config = config
        signals = _Signals(self)
        signals.done.connect(self.receive)
        self._task = _VisionJob(config, self.request, signals)
        for control in (self.api, self.workbuddy, self.anchor, self.undo_anchor):
            control.setEnabled(False)
        self.anchor.setChecked(False)
        self.status.setText("视觉模型正在判断。仍可手动校对。")
        QThreadPool.globalInstance().start(self._task)

    @Slot(object, str)
    def receive(self, answers, error):
        self._task = None
        if self._closed:
            return
        for control in (self.api, self.workbuddy, self.anchor):
            control.setEnabled(True)
        self.undo_anchor.setEnabled(bool(self.anchors))
        if error:
            self.status.setText(error)
            return
        try:
            latest = build_role_request(self.project, self.page_id, anchors=self.anchors)
            if (latest.prompt != self.request.prompt or latest.image_png != self.request.image_png
                    or latest.bubbles != self.request.bubbles):
                raise ValueError("判断期间页图、人物或对白已有变化，请重新打开校对。")
        except (ValueError, OSError, KeyError) as exc:
            self.answers = {}
            self.refresh()
            self.status.setText(str(exc))
            return
        self.answers = answers
        self.refresh()
        self.status.setText("建议已到。请分别核对说话人、听话人；可以保留原标注或手动选择。")

    def apply_changes(self):
        if self.changes:
            self.accept()

    def done(self, result):
        self._closed = True
        if self._task is not None:
            self._task.cancelled = True
            self._task = None
        super().done(result)
