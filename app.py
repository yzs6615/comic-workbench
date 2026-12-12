from __future__ import annotations

import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from time import monotonic

from PySide6.QtCore import (
    QBuffer, QDateTime, QEvent, QIODevice, QObject, QPointF, QRectF, QSettings, QSize, QStandardPaths, Qt, QThread,
    QTimer, QUrl, Signal,
)
from PySide6.QtGui import (
    QAction, QCloseEvent, QColor, QDesktopServices, QFont, QIcon, QImage, QKeySequence,
    QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractSlider, QApplication, QCheckBox, QDialog, QFileDialog, QFontComboBox, QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QProgressBar, QListWidgetItem, QMainWindow, QMenu, QInputDialog,
    QMessageBox, QPushButton, QPlainTextEdit, QSizePolicy, QSpinBox, QSplitter,
    QStackedWidget, QStatusBar, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from auto_dialogue import box_overlap, missing_models, polygon_box
from drop_ui import DropOverlay, EmptyCanvas
from canvas import STATUS_HINTS, STATUS_LABELS, STATUS_ORDER, ComicCanvas, reshape_points
from emphasis_editor import EmphasisMenu
from exports import export_chapter, export_effect_layer, export_folder, export_page, export_pages
from home_view import HomeView, load_recent_projects, remember_recent_project
from sound_effect_dialog import SoundEffectControls
from lettering_fonts import FONT_MENU, project_family, qt_family, register_fonts
from page_edits import store_prepared_page
from page_import import free_project_path, natural_order, read_drop
from region_list import RegionList
from flow_bar import FlowBar
from fold_section import FoldSection
from page_list import NAME_ROLE, PageList
from zoom_control import CornerFrame, ZoomControl
from command_palette import Command, CommandPalette, command_for, commands_in
from storage import Project


PROJECT_FILTER = "漫画工程 (*.comicproj)"
IMAGE_FILTER = "漫画图片 (*.png *.jpg *.jpeg *.bmp *.webp)"
USER_ROLE = Qt.ItemDataRole.UserRole


DRAG_EVENTS = (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.DragLeave, QEvent.Type.Drop)


class DropCatcher(QObject):
    """Sees files dragged over any part of the window before the widget under the pointer does.

    Without it a text box would take a dropped picture as its file name, and the canvas would refuse it.
    """

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, obj, event):
        if event.type() in DRAG_EVENTS and isinstance(obj, QWidget) and obj.window() is self.window:
            return self.window.drag_event(event)
        return False


class EditKeys(QObject):
    """Esc in a text field of the side panel hands the keyboard back to the canvas."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, obj, event):
        if (event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape
                and event.modifiers() == Qt.KeyboardModifier.NoModifier):
            self.window.focus_canvas()
            return True
        return False


class PageStack(QStackedWidget):
    """A stacked widget as large as the page it shows, so a short page leaves its room to others."""

    def sizeHint(self):
        current = self.currentWidget()
        return current.sizeHint() if current else super().sizeHint()

    def minimumSizeHint(self):
        current = self.currentWidget()
        return current.minimumSizeHint() if current else super().minimumSizeHint()


class InspectorSplit(QSplitter):
    """The dialogue list over the line editor; says when its height changes."""
    resized = Signal()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().height() != event.oldSize().height():
            self.resized.emit()


class ToolRow(QFrame):
    """The canvas's tool row; it tells the window when its width changes so the chips can fit."""
    resized = Signal()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()


def search_icon(colour: str) -> QIcon:
    pixmap = QPixmap(28, 28)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(colour), 2.6)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawEllipse(QRectF(4, 4, 15, 15))
    painter.drawLine(QPointF(17, 17), QPointF(24, 24))
    painter.end()
    return QIcon(pixmap)


def create_button(text, slot, primary=False, *, danger=False, subtle=False):
    button = QPushButton(text)
    if primary:
        button.setProperty("primary", True)
    if danger:
        button.setProperty("danger", True)
    if subtle:
        button.setProperty("subtle", True)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(slot)
    return button


def build_app_icon(theme: str = "day") -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    grad = QLinearGradient(4, 4, 60, 60)
    if theme == "night":
        grad.setColorAt(0.0, QColor("#5A138E"))
        grad.setColorAt(0.55, QColor("#D61FB5"))
        grad.setColorAt(1.0, QColor("#3BB6EC"))
        bubble_color = QColor("#FAF0F3")
        line_color = QColor("#C81FA8")
    else:
        grad.setColorAt(0.0, QColor("#FF7A33"))
        grad.setColorAt(0.6, QColor("#E24A16"))
        grad.setColorAt(1.0, QColor("#C2360A"))
        bubble_color = QColor("#FFFDF8")
        line_color = QColor("#D94312")
    painter.setBrush(grad)
    painter.drawRoundedRect(4, 4, 56, 56, 14, 14)
    bubble = QPainterPath()
    bubble.addRoundedRect(14, 15, 36, 26, 9, 9)
    bubble.moveTo(24, 41)
    bubble.lineTo(19, 50)
    bubble.lineTo(32, 41)
    painter.setBrush(bubble_color)
    painter.drawPath(bubble)
    painter.setBrush(line_color)
    painter.drawRoundedRect(21, 22, 22, 3.5, 1.5, 1.5)
    painter.drawRoundedRect(21, 29, 15, 3.5, 1.5, 1.5)
    painter.end()
    return QIcon(pixmap)


def saved_theme() -> str:
    value = QSettings("ComicWorkbench", "Workbench").value("ui/theme", "day")
    return "night" if value == "night" else "day"


def load_stylesheet(theme: str = "day") -> str:
    mode = "night" if theme == "night" else "day"
    root = Path(__file__).resolve().parent
    qss_path = root / "themes" / f"dashi_{mode}.qss"
    if not qss_path.exists():
        qss_path = root / "workbench.qss"
    qss = qss_path.read_text(encoding="utf-8")
    icons_dir = root / "ui_icons" / mode
    if not icons_dir.exists():
        icons_dir = root / "ui_icons"
    return qss.replace("__UI_ICONS__", icons_dir.as_posix())


class PaddedStatusBar(QStatusBar):
    stopRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._message = ""
        self._label = QLabel()
        self._label.setObjectName("statusText")
        self.addWidget(self._label, 1)
        self.progress_box = QWidget()
        row = QHBoxLayout(self.progress_box)
        row.setContentsMargins(0, 0, 12, 0)
        row.setSpacing(8)
        self.progress_text = QLabel()
        self.progress_text.setObjectName("statusProgressText")
        row.addWidget(self.progress_text)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("statusProgress")
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedSize(120, 6)
        row.addWidget(self.progress_bar)
        stop = QToolButton()
        stop.setObjectName("statusStop")
        stop.setText("停止")
        stop.setCursor(Qt.CursorShape.PointingHandCursor)
        stop.clicked.connect(self.stopRequested)
        row.addWidget(stop)
        self.addPermanentWidget(self.progress_box)
        self.progress_box.hide()
        self.action_button = QToolButton()
        self.action_button.setObjectName("statusAction")
        self.action_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action_button.hide()
        self.addPermanentWidget(self.action_button)
        self._action = None
        self.action_button.clicked.connect(lambda: self._action and self._action())
        self._action_timer = QTimer(self)
        self._action_timer.setSingleShot(True)
        self._action_timer.timeout.connect(self.action_button.hide)

    def offer(self, label, slot, seconds=30):
        """A button beside the message for the obvious next move, such as opening what was just written."""
        self._action = slot
        self.action_button.setText(label)
        self.action_button.show()
        self._action_timer.start(seconds * 1000)

    def show_progress(self, text, done, total):
        self.progress_text.setText(text)
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(done)
        self.progress_box.show()

    def hide_progress(self):
        self.progress_box.hide()

    def showMessage(self, message, timeout=0):
        self._message = str(message)
        self._label.setText(self._message)

    def clearMessage(self):
        self._message = ""
        self._label.setText("")

    def currentMessage(self):
        return self._message


class FileJob(QThread):
    """Each job owns its SQLite connection in the thread that uses it."""

    progress = Signal(str)

    def __init__(self, project_path, operation, parent):
        super().__init__(parent)
        self.project_path = project_path
        self.operation = operation
        self.error = ""
        self.result = None

    def run(self):
        try:
            project = Project.open(self.project_path)
            try:
                self.result = self.operation(project, self.progress.emit)
            finally:
                project.close()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class AutoDialogueJob(QThread):
    """Finds dialogue page by page; the window stores each page's results as they arrive."""

    pageFound = Signal(int, int, int, object)
    progressed = Signal(int, int, int)
    completed = Signal(int)

    def __init__(self, token, project_path, page_ids, parent):
        super().__init__(parent)
        self.token = token
        self.project_path = project_path
        self.page_ids = list(page_ids)
        self.cancelled = False
        self.error = ""
        self.failed_pages = 0
        self.done_pages = 0

    def run(self):
        from auto_dialogue import image_to_bgr, shared_finder
        try:
            finder = shared_finder()
            project = Project.open(self.project_path, readonly=True)
            try:
                for index, page_id in enumerate(self.page_ids, 1):
                    if self.cancelled:
                        break
                    try:
                        version = project.active_version(page_id)
                        image = image_to_bgr(project.image_bytes(page_id))
                        skip = [polygon_box(b.points) for b in project.bubbles(page_id)]
                        found = finder.find(image, skip)
                    except Exception:
                        self.failed_pages += 1
                    else:
                        if not self.cancelled:
                            self.pageFound.emit(self.token, page_id, version, found)
                    self.done_pages = index
                    self.progressed.emit(self.token, index, len(self.page_ids))
            finally:
                project.close()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
        finally:
            self.completed.emit(self.token)


class Workbench(QMainWindow):
    def __init__(self, *, library_path=None, theme=None):
        super().__init__()
        self.library_path = library_path
        self.theme_name = "night" if theme == "night" else ("day" if theme == "day" else saved_theme())
        self.project = None
        self.page_id = None
        self.selected_id = None
        self.regions = []
        self.loading = False
        self.job = None
        self.auto_job = None
        self.auto_token = 0
        self.auto_pending = []
        self.auto_found = 0
        self.undo_stack = []
        self.mode = "normal"
        self.draw_target = None
        self.ocr_language = None
        self.model_config = None
        self.role_model_config = None
        self.image_config = None
        self.setWindowTitle("漫译工作台 · Comic Workbench")
        self.setWindowIcon(build_app_icon(self.theme_name))
        self.resize(1340, 820)
        self.setMinimumSize(960, 650)
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)
        self.edit_keys = EditKeys(self)
        self.make_menu()
        self.home = self.make_home()
        self.editor = self.make_editor()
        self.make_shortcuts()
        self.stack.addWidget(self.home)
        self.stack.addWidget(self.editor)
        self.setStatusBar(PaddedStatusBar(self))
        self.statusBar().stopRequested.connect(self.stop_auto_dialogue)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().showMessage("就绪")
        self.stack.currentChanged.connect(self.sync_chrome)
        self.sync_chrome()
        self.setAcceptDrops(True)
        self.projects_dir = None        # where projects made from dropped pictures go; None: Documents
        self.dragged = None
        self.drop_overlay = DropOverlay(self)
        self.palette = CommandPalette(self, self.palette_extra)
        self.drag_left = QTimer(self, singleShot=True, interval=80)
        self.drag_left.timeout.connect(self.end_drag)
        QApplication.instance().installEventFilter(DropCatcher(self))
        self.apply_theme(self.theme_name, persist=False)
        self.update_actions()

    def sync_chrome(self, *_):
        self.statusBar().setVisible(self.stack.currentWidget() is self.editor)

    def show_home(self):
        self.home.set_recent(load_recent_projects())
        self.stack.setCurrentWidget(self.home)

    # -- bringing pages in: drag and drop, pasting, the import commands

    def adds_to_current(self) -> bool:
        """Pages brought in now join the open project; from the start page they begin a new one."""
        return self.project is not None and self.stack.currentWidget() is self.editor

    def project_home(self) -> Path:
        if self.projects_dir is not None:
            return Path(self.projects_dir)
        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        return Path(documents) / "漫译工作台"

    def dragged_files(self, mime):
        if self.job is not None or not mime.hasUrls():
            return None
        files = [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()]
        drop = read_drop(files) if files else None
        return drop if drop is not None and drop.usable else None

    def drop_message(self, drop) -> tuple[str, str]:
        if drop.project is not None:
            detail = "当前工程已自动保存，可以随时从开始页回来。" if self.project else "打开这个工程继续编辑。"
            return f"松开打开「{drop.project.stem}」", detail
        count = len(drop.images)
        found = "，导入后自动找出对白" if self.auto_import_action.isChecked() else ""
        if self.adds_to_current():
            return f"松开把 {count} 张图片加到「{self.project.path.stem}」", f"按文件名顺序排在最后一页之后{found}。"
        return (f"松开新建「{drop.name}」并导入 {count} 张图片",
                f"工程自动保存在 {self.project_home()}{found}。")

    def drag_event(self, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.DragEnter:
            self.drag_left.stop()
            self.dragged = self.dragged_files(event.mimeData())
            if self.dragged is None:
                self.drop_overlay.hide()
                return False
            event.acceptProposedAction()
            self.drop_overlay.show_message(*self.drop_message(self.dragged))
            return True
        if self.dragged is None:
            return False
        if kind == QEvent.Type.DragMove:
            event.acceptProposedAction()
            return True
        if kind == QEvent.Type.DragLeave:
            self.drag_left.start()      # crossing from one widget to the next leaves and re-enters at once
            return True
        drop, self.dragged = self.dragged, None
        self.drop_overlay.hide()
        event.acceptProposedAction()
        QTimer.singleShot(0, lambda: self.take_drop(drop))
        return True

    def end_drag(self):
        self.dragged = None
        self.drop_overlay.hide()

    def take_drop(self, drop):
        if drop.project is not None:
            self.open_path(drop.project)
        elif drop.images:
            self.bring_in(self.pages_from(drop.images), drop.name)

    @staticmethod
    def pages_from(paths):
        return [(path.name, path.read_bytes) for path in sorted(paths, key=natural_order)]

    def bring_in(self, pages, name):
        """Import pages into the open project, or into a new project when starting from the start page."""
        if not pages or self.job is not None:
            return
        if not self.adds_to_current():
            try:
                folder = self.project_home()
                folder.mkdir(parents=True, exist_ok=True)
                self.use_project(Project.create(free_project_path(folder, name)))
            except Exception as exc:
                self.error(exc)
                return
        self.import_pages(pages)

    def import_images(self):
        names, _ = QFileDialog.getOpenFileNames(self, "导入漫画图片", "", IMAGE_FILTER)
        if names:
            drop = read_drop(names)
            self.bring_in(self.pages_from(drop.images), drop.name)

    def import_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "导入整个文件夹的页面", "")
        if not folder:
            return
        drop = read_drop([folder])
        if not drop.images:
            QMessageBox.information(self, "没有找到页面", "这个文件夹里没有直接放着漫画图片。\n"
                                    "请选择放页面图片的那一层文件夹，例如 original 或「原图」。")
            return
        self.bring_in(self.pages_from(drop.images), drop.name)

    def paste_pages(self):
        """Pages from the clipboard: copied picture files, or a picture itself such as a screenshot."""
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData()
        files = [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()] if mime.hasUrls() else []
        drop = read_drop(files) if files else None
        if drop is not None and drop.usable:
            self.take_drop(drop)
            return
        image = clipboard.image()
        if image.isNull():
            self.statusBar().showMessage("剪贴板里没有图片。先截图或复制图片文件，再按 Ctrl+V。")
            return
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        data = bytes(buffer.data())
        stamp = QDateTime.currentDateTime()
        self.bring_in([(stamp.toString("粘贴 MM-dd HHmmss") + ".png", lambda: data)],
                      stamp.toString("截图 yyyy-MM-dd"))

    def show_project_folder(self):
        if self.project is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.project.path.parent)))

    def toggle_theme(self):
        self.apply_theme("night" if self.theme_name == "day" else "day", persist=True)

    def apply_theme(self, theme: str, *, persist: bool = True):
        mode = "night" if theme == "night" else "day"
        self.theme_name = mode
        if persist:
            QSettings("ComicWorkbench", "Workbench").setValue("ui/theme", mode)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(load_stylesheet(mode))
        icon = build_app_icon(mode)
        self.setWindowIcon(icon)
        if hasattr(self, "home"):
            self.home.set_theme(mode, icon)
        if hasattr(self, "app_menu_button"):
            self.app_menu_button.setIcon(icon)
        if hasattr(self, "flow_bar"):
            self.flow_bar.set_theme(mode)
            self.palette_button.setIcon(search_icon("#A8949E" if mode == "night" else "#9A8B7E"))
        if hasattr(self, "drop_overlay"):
            self.drop_overlay.set_theme(mode)
        if hasattr(self, "empty_canvas"):
            self.empty_canvas.set_theme(mode)
        if hasattr(self, "region_list"):
            self.region_list.set_theme(mode)
            self.pages_list.set_theme(mode)
            self.roles_section.set_theme(mode)
            self.lettering_section.set_theme(mode)
        if hasattr(self, "canvas"):
            self.canvas.set_theme(mode)
            if hasattr(self, "status_chips") and hasattr(self, "regions"):
                self.refresh_regions(self.selected_id, reselect=False)
        if hasattr(self, "inspector_empty_icon"):
            bubble_svg = Path(__file__).resolve().parent / "ui_icons" / mode / "bubble.svg"
            self.inspector_empty_icon.setPixmap(QIcon(str(bubble_svg)).pixmap(24, 24))
        if hasattr(self, "editor_theme_btn"):
            glyph = "sun.svg" if mode == "night" else "moon.svg"
            self.editor_theme_btn.setIcon(QIcon(str(Path(__file__).resolve().parent / "ui_icons" / mode / glyph)))
            self.editor_theme_btn.setToolTip("切换到白昼主题（Ctrl+Shift+T）" if mode == "night"
                                             else "切换到夜间主题（Ctrl+Shift+T）")
        if hasattr(self, "day_theme_action") and hasattr(self, "night_theme_action"):
            self.day_theme_action.setChecked(mode == "day")
            self.night_theme_action.setChecked(mode == "night")

    def make_home(self):
        page = HomeView(self.theme_name)
        page.importRequested.connect(self.import_images)
        page.newRequested.connect(self.new_project)
        page.openRequested.connect(self.open_project)
        page.libraryRequested.connect(self.open_library)
        page.recentRequested.connect(self.open_path)
        page.themeRequested.connect(lambda mode: self.apply_theme(mode, persist=True))
        page.set_recent(load_recent_projects())
        return page

    def make_editor(self):
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        topbar_frame = QFrame()
        topbar_frame.setObjectName("editorTopBar")
        toolbar = QHBoxLayout(topbar_frame)
        toolbar.setContentsMargins(12, 7, 14, 7)
        toolbar.setSpacing(6)

        self.app_menu_button = QToolButton()
        self.app_menu_button.setObjectName("appMenuBtn")
        self.app_menu_button.setIcon(build_app_icon(self.theme_name))
        self.app_menu_button.setIconSize(QSize(24, 24))
        self.app_menu_button.setToolTip("工程与工作台菜单")
        self.app_menu_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.app_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.app_menu_button.setMenu(self.file_menu)
        toolbar.addWidget(self.app_menu_button)

        brand_sep = QFrame()
        brand_sep.setObjectName("toolbarSeparator")
        toolbar.addWidget(brand_sep)

        self.project_title = QLabel()
        self.project_title.setObjectName("projectTitle")
        self.project_title.setIndent(0)
        self.project_title.setMaximumWidth(260)
        toolbar.addWidget(self.project_title)
        toolbar.addStretch(1)

        self.flow_bar = FlowBar(["导入", "找对白", "翻译", "校对", "导出"])
        self.import_button, self.find_button, self.translate_button, self.review_button, self.export_button = \
            self.flow_bar.steps
        import_menu = QMenu(self)
        import_menu.addAction(self.import_action)
        import_menu.addAction(self.folder_action)
        import_menu.addAction(self.paste_action)
        import_menu.addSeparator()
        self.auto_import_action = import_menu.addAction("导入后自动找对白")
        self.auto_import_action.setCheckable(True)
        self.auto_import_action.setChecked(
            QSettings("ComicWorkbench", "Workbench").value("auto/after_import", True, type=bool))
        self.auto_import_action.toggled.connect(
            lambda on: QSettings("ComicWorkbench", "Workbench").setValue("auto/after_import", on))
        self.import_button.set_menu(import_menu)
        self.import_button.activated.connect(self.import_images)

        find_menu = QMenu(self)
        find_menu.addAction("自动找对白 · 本页", lambda: self.find_dialogue([self.page_id]))
        find_menu.addAction("自动找对白 · 整章", lambda: self.find_dialogue(None))
        find_menu.addAction("重新找对白 · 本页", lambda: self.refind_dialogue([self.page_id]))
        find_menu.addAction("重新找对白 · 整章", lambda: self.refind_dialogue(None))
        find_menu.addSeparator()
        find_menu.addAction("Windows 文字识别 · 本页（逐条确认）…", lambda: self.start_ocr(False))
        self.find_button.set_menu(find_menu)
        self.find_button.activated.connect(self.flow_find)

        self.translate_button.set_menu(self.translation_menu)
        self.translate_button.activated.connect(self.translate_dialog)
        self.review_button.set_menu(self.review_menu)
        self.review_button.activated.connect(self.next_review)

        export_menu = QMenu(self)
        export_menu.addAction(self.chapter_export)
        export_menu.addAction("整章漫画包（CBZ）· 存到导出文件夹", self.export_book_here)
        export_menu.addAction(self.open_export_action)
        export_menu.addSeparator()
        export_menu.addAction(self.page_export)
        export_menu.addAction("当前页拟声词透明图层（PNG）…", self.export_sound_effects)
        export_menu.addAction(self.book_export)
        self.export_button.set_menu(export_menu)
        self.export_button.activated.connect(self.export_all)
        toolbar.addWidget(self.flow_bar)
        toolbar.addStretch(1)
        self.palette_button = QToolButton()
        self.palette_button.setObjectName("paletteButton")
        self.palette_button.setText("搜索功能、页码、对白…")
        self.palette_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.palette_button.setIconSize(QSize(14, 14))
        self.palette_button.setToolTip("搜索任何功能、跳到某页，或找含某句话的对白（Ctrl+K）")
        self.palette_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.palette_button.clicked.connect(self.open_palette)
        toolbar.addWidget(self.palette_button)
        self.flow_timer = QTimer(self)
        self.flow_timer.setSingleShot(True)
        self.flow_timer.setInterval(120)
        self.flow_timer.timeout.connect(self.update_flow)

        self.editor_theme_btn = QToolButton()
        self.editor_theme_btn.setObjectName("headerIconBtn")
        self.editor_theme_btn.setIconSize(QSize(16, 16))
        self.editor_theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.editor_theme_btn.clicked.connect(self.toggle_theme)
        toolbar.addWidget(self.editor_theme_btn)
        root.addWidget(topbar_frame)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(1)
        root.addWidget(split, 1)

        left = QFrame()
        left.setObjectName("sidePanel")
        left.setMinimumWidth(210)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(10, 12, 10, 10)
        left_layout.setSpacing(6)
        self.page_heading = QLabel("页面")
        self.page_heading.setObjectName("paneTitle")
        self.page_heading.setContentsMargins(6, 0, 4, 2)
        left_layout.addWidget(self.page_heading)
        self.pages_list = PageList()
        self.pages_list.setAlternatingRowColors(False)
        self.pages_list.currentItemChanged.connect(self.show_page)
        self.pages_list.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.pages_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.pages_list.model().rowsMoved.connect(lambda *_: QTimer.singleShot(0, self.pages_dragged))
        self.pages_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.pages_list.customContextMenuRequested.connect(self.show_page_menu)
        self.pages_list.setToolTip("拖动可调整页序，右键可改名、删除或在此页后插入图片")
        left_layout.addWidget(self.pages_list)
        split.addWidget(left)

        center = QWidget()
        cv = QVBoxLayout(center)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(0)
        canvas_bar = ToolRow()
        canvas_bar.setObjectName("canvasBar")
        # Its own width never squeezes the side panels; the status chips shrink to dots instead.
        canvas_bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        canvas_bar.setMinimumWidth(600)
        canvas_bar.resized.connect(self.fit_status_chips)
        self.canvas_bar = canvas_bar
        top = QHBoxLayout(canvas_bar)
        top.setContentsMargins(12, 7, 12, 7)
        top.setSpacing(8)
        self.draw_button = QPushButton("圈选对白")
        self.draw_button.setObjectName("toolToggle")
        self.draw_button.setCheckable(True)
        self.draw_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.draw_button.toggled.connect(self.set_drawing)
        self.draw_button.setToolTip("圈选一处新对白（N）")
        top.addWidget(self.draw_button)
        self.mode_buttons = {}
        for key, label, tip in (("cut", "切割", "切割模式（C）：圈住气泡溢出的部分，松开就切掉，可连续切。Esc 退出。"),
                                ("delete", "删除", "删除模式（D）：点哪处对白就删哪处，Ctrl+Z 撤回。Esc 退出。")):
            button = QPushButton(label)
            button.setObjectName("modeToggle")
            button.setProperty("mode", key)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(tip)
            button.toggled.connect(lambda checked, k=key: self.set_mode(k if checked else "normal"))
            self.mode_buttons[key] = button
            top.addWidget(button)
        self.sound_effects_button = SoundEffectControls(self)
        top.addWidget(self.sound_effects_button)
        self.process_button = QToolButton()
        self.process_button.setText("页面处理")
        self.process_button.setProperty("chrome", "headerMenu")
        self.process_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.process_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.process_button.setToolTip("本页的图片版本、裁边与超分、文字识别")
        tools_menu = QMenu(self.process_button)
        tools_menu.addAction("自动找对白 · 本页", lambda: self.find_dialogue([self.page_id]))
        tools_menu.addAction("重新找对白 · 本页", lambda: self.refind_dialogue([self.page_id]))
        tools_menu.addAction("Windows 文字识别 · 本页（逐条确认）…", lambda: self.start_ocr(False))
        tools_menu.addSeparator()
        tools_menu.addAction("裁边与超分…", self.prepare_image)
        self.versions_menu = tools_menu.addMenu("切换图片版本")
        self.versions_menu.aboutToShow.connect(self.populate_versions)
        self.process_button.setMenu(tools_menu)
        top.addWidget(self.process_button)
        top.addStretch()
        self.status_chips = {}
        for key in STATUS_ORDER:
            chip = QToolButton()
            chip.setObjectName("statusChip")
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            chip.setToolTip(f"{STATUS_HINTS[key]}\n点按跳到本页下一处。")
            chip.clicked.connect(lambda checked=False, k=key: self.jump_to_status(k))
            chip.hide()
            self.status_chips[key] = chip
            top.addWidget(chip)
        self.tint_button = QPushButton("着色")
        self.tint_button.setObjectName("toolToggle")
        self.tint_button.setCheckable(True)
        self.tint_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tint_button.setToolTip("按状态给对白区域整块着色。按住空格可临时看原图。")
        self.tint_button.setChecked(QSettings("ComicWorkbench", "Workbench").value("ui/tint", True, type=bool))
        self.tint_button.toggled.connect(self.set_tint)
        top.addWidget(self.tint_button)
        cv.addWidget(canvas_bar)

        canvas_frame = CornerFrame()
        canvas_frame.setObjectName("canvasFrame")
        self.zoom_control = ZoomControl()
        shadow = QGraphicsDropShadowEffect(self.zoom_control)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 3)
        shadow.setColor(QColor(40, 24, 12, 46))
        self.zoom_control.setGraphicsEffect(shadow)
        canvas_frame.set_corner(self.zoom_control)
        cf_layout = QVBoxLayout(canvas_frame)
        cf_layout.setContentsMargins(10, 10, 10, 10)
        self.canvas = ComicCanvas(allow_reshape=True)
        self.canvas.regionCreated.connect(self.create_region)
        self.canvas.regionSelected.connect(self.canvas_picked)
        self.canvas.contextRequested.connect(self.show_canvas_menu)
        self.canvas.modeExitRequested.connect(lambda: self.set_mode("normal"))
        self.canvas.regionReshaped.connect(self.reshape_region)
        self.canvas.drawCancelled.connect(lambda: self.draw_button.setChecked(False))
        self.canvas.regionActivated.connect(self.edit_region)
        self.canvas.zoomChanged.connect(self.zoom_control.set_zoom)
        self.canvas.pageTurnRequested.connect(self.wheel_page)
        self.zoom_control.zoomIn.connect(lambda: self.canvas.zoom_by(1.25))
        self.zoom_control.zoomOut.connect(lambda: self.canvas.zoom_by(0.8))
        self.zoom_control.fit.connect(lambda: self.canvas.zoom_fit())
        self.zoom_control.actual.connect(lambda scale: self.canvas.zoom_to(scale))
        self.canvas.set_tint(self.tint_button.isChecked())
        self.canvas_area = QStackedWidget()
        self.empty_canvas = EmptyCanvas()
        self.empty_canvas.pickImages.connect(self.import_images)
        self.empty_canvas.pickFolder.connect(self.import_folder)
        self.canvas_area.addWidget(self.empty_canvas)
        self.canvas_area.addWidget(self.canvas)
        cf_layout.addWidget(self.canvas_area)
        cv.addWidget(canvas_frame, 1)
        split.addWidget(center)

        right = QFrame()
        right.setObjectName("inspectorPanel")
        right.setMinimumWidth(330)
        form = QVBoxLayout(right)
        form.setContentsMargins(16, 12, 16, 12)
        form.setSpacing(9)
        self.regions_heading = QLabel("本页对白")
        self.regions_heading.setObjectName("paneTitle")
        form.addWidget(self.regions_heading)
        self.region_list = RegionList()
        self.region_list.setToolTip("点一条就在画布上选中它；[ 和 ] 键上下切换")
        self.region_list.currentIndexChanged.connect(self.region_index_changed)
        self.region_list.itemActivated.connect(lambda *_: self.edit_translation())
        self.fields = QWidget()
        fields = QVBoxLayout(self.fields)
        fields.setContentsMargins(0, 2, 0, 0)
        fields.setSpacing(8)
        region_tools = QHBoxLayout()
        region_tools.setSpacing(8)
        region_tools.addWidget(create_button("识别选区…", lambda: self.start_ocr(True)), 1)
        self.shape_button = QToolButton()
        self.shape_button.setText("编辑区域 ▾")
        self.shape_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shape_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        shape_menu = QMenu(self.shape_button)
        for label, target in (("重画气泡轮廓", "points"), ("画原文擦除区", "erase_points"),
                              ("画译文排版区", "layout_points")):
            shape_menu.addAction(label, lambda checked=False, key=target: self.draw_shape(key))
        shape_menu.addAction("擦除与排版恢复为气泡轮廓", self.reset_masks)
        shape_menu.addSeparator()
        shape_menu.addAction("切掉多余部分（圈出要去掉的）", lambda: self.draw_shape("cut"))
        shape_menu.addAction("补上一块（圈出要加进来的）", lambda: self.draw_shape("add"))
        self.undo_action = QAction("撤销", self)
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo_action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        self.undo_action.triggered.connect(self.undo_region_edit)
        self.addAction(self.undo_action)
        shape_menu.addAction(self.undo_action)
        shape_menu.addSeparator()
        shape_menu.addAction("拆成两处对白…", lambda: self.edit_group(False))
        shape_menu.addAction("合并两处对白…", lambda: self.edit_group(True))
        shape_menu.addSeparator()
        shape_menu.addAction("阅读顺序提前一位", lambda: self.move_region(-1))
        shape_menu.addAction("阅读顺序延后一位", lambda: self.move_region(1))
        self.shape_button.setMenu(shape_menu)
        region_tools.addWidget(self.shape_button)
        fields.addLayout(region_tools)
        for name, label, hint in (("source", "原文", "输入原对白"),
                                  ("translation", "译文", "输入译文 · Ctrl+Enter 定稿并跳到下一句 · Esc 回到画布")):
            caption = QLabel(label)
            caption.setProperty("role", "fieldLabel")
            if name == "source":
                self.source_label = caption
            else:
                self.translation_label = caption
            edit = QPlainTextEdit()
            if name == "translation":
                heading_row = QHBoxLayout()
                heading_row.addWidget(caption, 1)
                self.emphasis_menu = EmphasisMenu(edit, self.change_emphasis)
                self.emphasis_menu.setProperty("subtle", True)
                heading_row.addWidget(self.emphasis_menu)
                fields.addLayout(heading_row)
            else:
                fields.addWidget(caption)
            edit.setMinimumHeight(54 if name == "source" else 72)
            edit.setPlaceholderText(hint)
            edit.textChanged.connect(self.save_region)
            edit.installEventFilter(self.edit_keys)
            setattr(self, name, edit)
            fields.addWidget(edit, 2 if name == "source" else 3)
            if name == "source":
                fields.addWidget(self.build_source_check())

        line_actions = QHBoxLayout()
        line_actions.setSpacing(8)
        self.retranslate_button = create_button("重译这句", self.retranslate_selected, subtle=True)
        self.retranslate_button.setToolTip("按上次的翻译设置，只重译这一句")
        line_actions.addWidget(self.retranslate_button)
        line_actions.addStretch(1)
        self.confirm_hint = QLabel("Ctrl+Enter")
        self.confirm_hint.setObjectName("keyHint")
        line_actions.addWidget(self.confirm_hint)
        self.confirm_button = create_button("定稿 · 下一句", self.confirm_and_next, primary=True)
        self.confirm_button.setToolTip("把这句标为定稿，并跳到下一处还没定稿的对白（Ctrl+Enter）\n"
                                       "只换句不定稿：Alt+↓ / Alt+↑　回到画布：Esc")
        line_actions.addWidget(self.confirm_button)
        fields.addLayout(line_actions)

        ui = QSettings("ComicWorkbench", "Workbench")
        roles_body = QWidget()
        people = QHBoxLayout(roles_body)
        people.setContentsMargins(0, 0, 0, 2)
        people.setSpacing(8)
        for name, label in (("speaker", "说话人"), ("listener", "听话人")):
            col = QVBoxLayout()
            col.setSpacing(4)
            lbl = QLabel(label)
            lbl.setProperty("role", "fieldLabel")
            col.addWidget(lbl)
            edit = QLineEdit()
            edit.setPlaceholderText("角色名")
            edit.editingFinished.connect(self.finish_role_input)
            edit.installEventFilter(self.edit_keys)
            setattr(self, name, edit)
            col.addWidget(edit)
            people.addLayout(col)
        self.roles_section = FoldSection("角色", roles_body,
                                         expanded=ui.value("ui/fold_roles", False, type=bool))
        self.roles_section.toggled.connect(
            lambda on: QSettings("ComicWorkbench", "Workbench").setValue("ui/fold_roles", on))
        fields.addWidget(self.roles_section)

        lettering_body = QWidget()
        lettering = QVBoxLayout(lettering_body)
        lettering.setContentsMargins(0, 0, 0, 2)
        lettering.setSpacing(8)
        font_heading = QHBoxLayout()
        font_lbl = QLabel("字体与字号（原图像素）")
        font_lbl.setProperty("role", "fieldLabel")
        font_heading.addWidget(font_lbl, 1)
        font_picker = QToolButton()
        font_picker.setText("内置字体 ▾")
        font_picker.setProperty("subtle", True)
        font_picker.setCursor(Qt.CursorShape.PointingHandCursor)
        font_picker.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.bundled_font_menu = QMenu(font_picker)
        available = register_fonts()
        for language, choices in FONT_MENU.items():
            group = self.bundled_font_menu.addMenu(language)
            for label, family in choices:
                action = group.addAction(label)
                action.setData(family)
                action.setEnabled(family in available)
        self.bundled_font_menu.addSeparator()
        self.auto_font_action = self.bundled_font_menu.addAction("下次翻译允许自动选字", self.allow_auto_font)
        self.bundled_font_menu.triggered.connect(self.choose_bundled_font)
        font_picker.setMenu(self.bundled_font_menu)
        font_heading.addWidget(font_picker)
        lettering.addLayout(font_heading)
        fonts = QHBoxLayout()
        fonts.setSpacing(6)
        self.font_family = QFontComboBox()
        self.font_family.setEditable(False)
        self.font_family.setMinimumWidth(145)
        self.font_family.currentFontChanged.connect(self.save_region)
        self.font_size = QSpinBox()
        self.font_size.setRange(1, 1000)
        self.font_size.setMinimumWidth(68)
        self.font_size.valueChanged.connect(self.save_region)
        fonts.addWidget(self.font_family, 1)
        fonts.addWidget(self.font_size)
        self.font_bold = QCheckBox("整句粗体")
        self.font_bold.setToolTip("有局部强调时，只加粗标记的文字。")
        self.font_bold.toggled.connect(self.save_region)
        fonts.addWidget(self.font_bold)
        lettering.addLayout(fonts)
        self.lettering_status = QLabel()
        self.lettering_status.setObjectName("letteringStatus")
        self.lettering_status.setTextFormat(Qt.TextFormat.PlainText)
        self.lettering_status.setWordWrap(True)
        fit_row = QHBoxLayout()
        fit_row.setSpacing(8)
        fit_row.addWidget(self.lettering_status, 1)
        self.variants_button = create_button("长短译文试排…", self.open_selected_variants)
        fit_row.addWidget(self.variants_button)
        lettering.addLayout(fit_row)
        self.lettering_section = FoldSection("排字", lettering_body,
                                             expanded=ui.value("ui/fold_lettering", False, type=bool))
        self.lettering_section.toggled.connect(
            lambda on: QSettings("ComicWorkbench", "Workbench").setValue("ui/fold_lettering", on))
        fields.addWidget(self.lettering_section)

        div_footer = QFrame()
        div_footer.setObjectName("sectionDivider")
        fields.addWidget(div_footer)
        fields.addSpacing(2)

        bottom_actions = QHBoxLayout()
        bottom_actions.setSpacing(8)
        self.advice_button = create_button("角色与字体建议…", self.show_translation_advice)
        bottom_actions.addWidget(self.advice_button, 1)
        delete_button = create_button("删除选中区域", self.delete_region, danger=True)
        delete_button.setToolTip("删除这处对白（Delete 键直接删除，Ctrl+Z 撤回）")
        bottom_actions.addWidget(delete_button)
        fields.addLayout(bottom_actions)

        self.inspector_stack = PageStack()
        self.inspector_stack.setObjectName("inspectorStack")
        self.inspector_stack.addWidget(self.make_inspector_empty())
        self.inspector_stack.addWidget(self.fields)
        self.inspector_split = InspectorSplit(Qt.Orientation.Vertical)
        self.inspector_split.setObjectName("inspectorSplit")
        self.inspector_split.setChildrenCollapsible(False)
        self.inspector_split.addWidget(self.region_list)
        self.inspector_split.addWidget(self.inspector_stack)
        self.inspector_split.setSizes([230, 520])
        self.inspector_split.setStretchFactor(1, 1)
        self.inspector_split.splitterMoved.connect(self.remember_list_height)
        self.inspector_split.resized.connect(self.share_inspector)
        self.list_height = 230          # the dialogue list's share while a line is being edited
        self.inspector_editing = None
        form.addWidget(self.inspector_split, 1)
        split.addWidget(right)
        split.setSizes([228, 642, 370])
        split.setStretchFactor(1, 1)
        for i in range(3):
            split.setCollapsible(i, False)
        return page

    def show_inspector(self, editing: bool):
        """Show the line editor, or with no line selected give the dialogue list the room."""
        if self.inspector_editing is editing:
            return
        self.inspector_editing = editing
        self.inspector_stack.setCurrentIndex(1 if editing else 0)
        self.inspector_stack.updateGeometry()
        self.share_inspector()

    def share_inspector(self):
        """Split the panel: the list keeps its dragged height while editing, else all but the hint."""
        total = sum(self.inspector_split.sizes())
        if total <= 0 or self.inspector_editing is None:
            return
        if self.inspector_editing:
            top = self.list_height
        else:
            top = total - self.inspector_stack.minimumSizeHint().height()
        self.inspector_split.setSizes([max(0, top), max(0, total - top)])

    def remember_list_height(self, *_):
        if self.inspector_editing:
            self.list_height = self.inspector_split.sizes()[0]

    def make_inspector_empty(self):
        page = QWidget()
        page.setObjectName("inspectorEmpty")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 0, 18, 40)
        layout.setSpacing(0)
        layout.addStretch(2)
        self.inspector_empty_icon = QLabel()
        self.inspector_empty_icon.setObjectName("inspectorEmptyIcon")
        self.inspector_empty_icon.setFixedSize(52, 52)
        self.inspector_empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.inspector_empty_icon, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(16)
        title = QLabel("选择一处对白")
        title.setObjectName("inspectorEmptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        layout.addSpacing(8)
        body = QLabel("在画布上点击气泡，即可编辑原文、译文、\n说话人与字体；或用「圈选对白」框出新区域。")
        body.setObjectName("inspectorEmptyBody")
        body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.setWordWrap(True)
        layout.addWidget(body)
        layout.addStretch(3)
        return page

    def make_menu(self):
        # Hide legacy Win32 top menu strip; expose modern Figma-style menus in unified command bar
        self.menuBar().setVisible(False)
        self.menuBar().setMaximumHeight(0)

        self.file_menu = QMenu("工程", self)
        def add(title, shortcut, slot):
            action = QAction(title, self)
            if shortcut:
                action.setShortcut(QKeySequence(shortcut))
                action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
                self.addAction(action)
            action.triggered.connect(slot)
            self.file_menu.addAction(action)
            return action
        add("开始页", None, self.show_home)
        self.file_menu.addSeparator()
        add("新建工程…", "Ctrl+N", self.new_project)
        add("打开工程…", "Ctrl+O", self.open_project)
        self.library_action = add("作品书架与阅读器…", None, self.open_library)
        self.import_action = add("导入图片…", "Ctrl+I", self.import_images)
        self.folder_action = add("导入整个文件夹…", "Ctrl+Shift+I", self.import_folder)
        self.paste_action = add("粘贴截图或图片为新页", "Ctrl+V", self.paste_pages)
        self.reveal_action = add("在文件夹中显示工程", None, self.show_project_folder)
        self.file_menu.addSeparator()
        self.chapter_export = add("导出整章图片 · 存到导出文件夹", "Ctrl+Shift+E", self.export_all)
        self.page_export = add("导出当前页…", "Ctrl+E", self.export_current)
        self.book_export = add("整章漫画包（CBZ）· 另存到…", None, self.export_book)
        self.open_export_action = add("打开导出文件夹", None, self.open_export_folder)

        self.translation_menu = QMenu("翻译", self)
        self.translation_menu.addAction("章节资料与人物关系…", self.edit_notes)
        self.translation_menu.addAction("翻译对白…", self.translate_dialog)
        self.confirm_action = self.translation_menu.addAction("确认所选译文及语言…", self.confirm_translation)
        self.local_ink_action = self.translation_menu.addAction("所选生成字层改用本地嵌字", self.fallback_ink)
        self.translation_menu.addAction("查看翻译记录…", self.view_translation_history)

        self.review_menu = QMenu("校对", self)
        self.role_review_action = self.review_menu.addAction("看图校对说话人与听话人…", self.review_roles)
        self.role_retry_action = self.review_menu.addAction("重译本页已改角色的对白…", self.retry_role_translations)
        self.size_review_action = self.review_menu.addAction("字太小 · 检查整章…", self.review_text_sizes)
        self.source_check_action = self.review_menu.addAction("下一处原文疑点", self.next_source_check)
        self.variant_action = self.review_menu.addAction("所选气泡的长短译文…", self.open_selected_variants)
        self.variant_action.setEnabled(False)

        self.file_menu.addSeparator()
        self.appearance_menu = self.file_menu.addMenu("外观主题")
        self.day_theme_action = QAction("白昼 · 高能增长", self, checkable=True)
        self.day_theme_action.triggered.connect(lambda: self.apply_theme("day", persist=True))
        self.night_theme_action = QAction("夜间 · 声波霓虹", self, checkable=True)
        self.night_theme_action.triggered.connect(lambda: self.apply_theme("night", persist=True))
        self.appearance_menu.addAction(self.day_theme_action)
        self.appearance_menu.addAction(self.night_theme_action)
        self.appearance_menu.addSeparator()
        toggle_action = QAction("一键切换昼夜主题", self)
        toggle_action.setShortcut(QKeySequence("Ctrl+Shift+T"))
        toggle_action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        self.addAction(toggle_action)
        toggle_action.triggered.connect(self.toggle_theme)
        self.appearance_menu.addAction(toggle_action)

    def update_actions(self):
        has_page = self.page_id is not None
        self.reveal_action.setEnabled(self.project is not None)
        for control in (*self.mode_buttons.values(), self.tint_button):
            control.setEnabled(has_page)
        self.zoom_control.setVisible(has_page)
        self.translation_menu.setEnabled(self.project is not None)
        self.review_menu.setEnabled(has_page)
        self.import_button.setEnabled(True)
        for control in (self.find_button, self.translate_button, self.review_button, self.draw_button,
                        self.sound_effects_button, self.export_button, self.process_button,
                        self.page_export, self.book_export, self.chapter_export):
            control.setEnabled(has_page)
        self.open_export_action.setEnabled(self.project is not None)
        self.schedule_flow()

    def error(self, exc):
        QMessageBox.warning(self, "操作未完成", str(exc))

    def new_project(self):
        name, _ = QFileDialog.getSaveFileName(self, "新建漫画工程", "未命名漫画.comicproj", PROJECT_FILTER,
                                               options=QFileDialog.Option.DontConfirmOverwrite)
        if not name:
            return
        path = Path(name)
        if path.suffix.lower() != ".comicproj":
            path = Path(str(path) + ".comicproj")
        try:
            if path.exists():
                raise ValueError("这个工程已经存在。请使用其他名称，或通过「打开工程」继续编辑。")
            self.use_project(Project.create(path))
        except Exception as exc:
            self.error(exc)

    def open_project(self):
        name, _ = QFileDialog.getOpenFileName(self, "打开漫画工程", "", PROJECT_FILTER)
        if name:
            self.open_path(Path(name))

    def open_library(self):
        from library_store import LibraryStore
        from reader_dialog import ReaderDialog
        from shelf_dialog import ShelfDialog

        path = self.library_path
        if path is None:
            data_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
            path = Path(data_dir) / "漫译工作台" / "library.sqlite3"
        try:
            with closing(LibraryStore(path)) as library:
                shelf = ShelfDialog(library, self, current_project=self.project.path if self.project else None)
                font = shelf.font()
                font.setFamilies(list(dict.fromkeys([qt_family("Noto Sans CJK SC"), *font.families()])))
                shelf.setFont(font)
                try:
                    while shelf.exec() == QDialog.DialogCode.Accepted:
                        book_id, chapter_id = shelf.selection
                        reader = ReaderDialog(library, book_id, self.edit_reader_bubble, shelf, chapter_id=chapter_id)
                        try:
                            reader.exec()
                        finally:
                            reader.deleteLater()
                        shelf.refresh()
                finally:
                    shelf.deleteLater()
        except Exception as exc:
            self.error(exc)

    def edit_reader_bubble(self, path, page_id, bubble_id, parent):
        from reader_edit import ReaderEditDialog

        project = Project.open(path, readonly=True)
        try:
            dialog = ReaderEditDialog(project, page_id, bubble_id, parent)
            try:
                saved = dialog.exec() == QDialog.DialogCode.Accepted
            finally:
                dialog.deleteLater()
            if saved and self.project and self.project.path == project.path and self.page_id == page_id:
                selected = self.selected_id
                self.regions = self.project.bubbles(page_id)
                self.canvas.set_bubbles(self.regions)
                self.refresh_regions(selected)
            return saved
        finally:
            project.close()

    def open_path(self, path):
        try:
            self.use_project(Project.open(path))
        except Exception as exc:
            self.error(exc)

    def use_project(self, project):
        self.stop_auto_dialogue(wait=True)
        self.auto_pending = []
        if self.project:
            self.finish_role_input()
            self.project.close()
        self.project = project
        self.undo_stack = []
        remember_recent_project(project.path)
        self.home.set_recent(load_recent_projects())
        self.project_title.setText(self.project_title.fontMetrics().elidedText(
            project.path.stem, Qt.TextElideMode.ElideMiddle, 250))
        self.project_title.setToolTip(str(project.path))
        self.setWindowTitle(f"{project.path.stem} · 漫译工作台")
        self.stack.setCurrentWidget(self.editor)
        self.pages_list.thumbnails.reset(project.image_bytes)
        self.reload_pages()

    def reload_pages(self, select_id=None):
        pages = self.project.pages()
        self.pages_list.blockSignals(True)
        self.pages_list.clear()
        row = 0
        for index, page in enumerate(pages):
            item = QListWidgetItem(f"{index + 1}   {page.name}")
            item.setToolTip(page.name)
            item.setData(USER_ROLE, page.id)
            item.setData(NAME_ROLE, page.name)
            self.pages_list.addItem(item)
            if page.id == select_id:
                row = index
        if pages:
            self.pages_list.setCurrentRow(row)
        self.pages_list.set_states(self.project.page_overview())
        self.pages_list.blockSignals(False)
        self.page_heading.setText(f"页面 · {len(pages)}")
        self.show_page(self.pages_list.currentItem())

    def show_page(self, item, previous=None):
        self.finish_role_input()
        self.draw_button.setChecked(False)
        self.page_id = item.data(USER_ROLE) if item else None
        self.selected_id = None
        self.regions = []
        if item:
            image = QImage.fromData(self.project.image_bytes(self.page_id))
            versions = self.project.versions(self.page_id)
            number = versions.index(self.project.active_version(self.page_id))
            self.process_button.setText(f"处理版 {number}" if number else "页面处理")
            self.regions = self.project.bubbles(self.page_id)
            self.canvas.set_page(image, self.regions)
            self.canvas_area.setCurrentWidget(self.canvas)
        else:
            self.canvas_area.setCurrentIndex(0)
        self.sound_effects_button.reload()
        self.refresh_regions(None)
        self.update_actions()
        self.statusBar().showMessage("拖动鼠标圈选对白区域" if item else "先导入一张漫画或一组页面")
        if item and self.mode != "normal":
            self.canvas.set_mode(self.mode)
            self.statusBar().showMessage(self.mode_message())

    def set_drawing(self, checked):
        if checked and self.mode != "normal":
            self.set_mode("normal")
        if not checked:
            self.draw_target = None
        self.canvas.set_draw_mode(checked)
        if checked:
            self.statusBar().showMessage("沿对白区域按住并拖动鼠标，松开完成。Esc 取消。")

    def draw_shape(self, target):
        if self.selected_id is None:
            return
        self.draw_button.setChecked(True)
        self.draw_target = (self.selected_id, target)
        self.statusBar().showMessage({
            "cut": "圈出要切掉的部分（可以圈到气泡外），松开即切掉。Esc 取消，Ctrl+Z 撤销。",
            "add": "圈出要补进气泡的部分，松开即补上。Esc 取消，Ctrl+Z 撤销。",
        }.get(target, "沿新边界拖动，松开保存。Esc 取消。"))

    def reset_masks(self):
        region = next((r for r in self.regions if r.id == self.selected_id), None)
        if region:
            self.remember_shape(region, "恢复擦除与排版")
            self.persist_region(replace(region, erase_points=None, layout_points=None))

    def reshape_region(self, region_id, points):
        region = next((r for r in self.regions if r.id == region_id), None)
        if region:
            self.remember_shape(region, "拖动轮廓顶点")
            self.persist_region(replace(region, points=points))

    # -- modes, right-click menu, shortcuts

    def mode_message(self):
        return {"cut": "切割模式：圈住气泡溢出的部分，松开就切掉，可以一直切。Esc 或 V 退出，Ctrl+Z 撤回。",
                "delete": "删除模式：点哪处对白就删哪处。Esc 或 V 退出，Ctrl+Z 撤回。"}.get(self.mode, "")

    def set_mode(self, mode):
        """normal: select and edit; cut: keep cutting what is circled; delete: remove what is clicked."""
        mode = mode if mode in ("cut", "delete") else "normal"
        if mode != "normal" and self.draw_button.isChecked():
            self.draw_button.setChecked(False)
        self.mode = mode
        for key, button in self.mode_buttons.items():
            button.blockSignals(True)
            button.setChecked(key == mode)
            button.blockSignals(False)
        self.canvas.set_mode(mode)
        self.statusBar().showMessage(self.mode_message() or "已回到选择模式。")

    def toggle_mode(self, mode):
        if self.page_id is not None:
            self.set_mode("normal" if self.mode == mode else mode)

    def canvas_picked(self, region_id):
        if self.mode == "delete":
            if region_id is not None:
                self.select_region(region_id)
                self.delete_region(confirm=False)
            return
        self.select_region(region_id)

    def cut_where_circled(self, points):
        """Cut mode: take what was circled off the region it eats into most."""
        from canvas import _area
        best, removed = None, 0.0
        for region in self.regions:
            shaped = reshape_points(region.points, points, "cut")
            if shaped is not None and _area(region.points) - _area(shaped) > removed:
                best, removed = (region, shaped), _area(region.points) - _area(shaped)
        if best is None:
            self.statusBar().showMessage("没有切到任何区域：请圈住气泡溢出到画面上的部分。")
            return
        region, shaped = best
        self.remember_shape(region, "切掉溢出部分")
        self.persist_region(replace(region, points=shaped))
        self.canvas.set_mode("cut")
        self.statusBar().showMessage("已切掉。可以继续圈下一处，Esc 退出切割模式，Ctrl+Z 撤回。")

    def step_region(self, step, *, edit=False):
        """The next or previous dialogue in reading order, going on to the next page at the end of one."""
        place = self.neighbour_line(step)
        if place is None:
            if self.project is not None and self.project.line_order():
                self.statusBar().showMessage("已经是本章最后一句。" if step > 0 else "已经是本章第一句。")
            return
        self.go_to_line(*place, edit=edit)

    def neighbour_line(self, step, *, unfinished=False, wrap=False):
        """(page id, bubble id) step lines on from the selected one in reading order, or None."""
        if self.project is None:
            return None
        lines = self.project.line_order()
        rank = {page_id: i for i, page_id in enumerate(self.page_ids())}
        keys, seen = [], {}
        for page_id, bubble_id, final in lines:
            n = seen.get(page_id, 0)
            seen[page_id] = n + 1
            keys.append(((rank.get(page_id, -1), n), page_id, bubble_id, final))
        here = next((key for key, _page, bubble_id, _final in keys if bubble_id == self.selected_id), None)
        if here is None:            # nothing chosen: start before (or after) this page's first line
            page = rank.get(self.page_id, -1)
            here = (page, -0.5) if step > 0 else (page, float("inf"))
        wanted = [k for k in keys if not (unfinished and k[3])]
        ahead = [k for k in wanted if (k[0] > here if step > 0 else k[0] < here)]
        if not ahead and wrap:
            ahead = [k for k in wanted if k[0] != here]
        if not ahead:
            return None
        pick = ahead[0] if step > 0 else ahead[-1]
        return pick[1], pick[2]

    def go_to_line(self, page_id, bubble_id, *, edit=False):
        if page_id != self.page_id:
            self.go_to_page(page_id)
        self.select_region(bubble_id)
        self.canvas.reveal(bubble_id)
        if edit:
            self.edit_translation()

    def current_region(self):
        return next((r for r in self.regions if r.id == self.selected_id), None)

    def edit_translation(self):
        """Put the cursor at the end of the selected dialogue's translation, ready to type."""
        if self.selected_id is None:
            return
        self.translation.setFocus(Qt.FocusReason.ShortcutFocusReason)
        cursor = self.translation.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.translation.setTextCursor(cursor)

    def edit_region(self, region_id):
        if region_id != self.selected_id:
            self.select_region(region_id)
        self.edit_translation()

    def focus_canvas(self):
        self.finish_role_input()
        self.canvas.setFocus(Qt.FocusReason.ShortcutFocusReason)

    # -- finishing lines

    def confirm_lines(self, bubbles, label) -> int:
        """Mark these lines final in one undoable step; how many changed."""
        language = str(QSettings("ComicWorkbench", "Translation").value("language", "zh-Hans") or "zh-Hans")
        changed = []
        try:
            with self.project.transaction():
                for bubble in bubbles:
                    if not bubble.translation.strip() or bubble.translation_state == "confirmed":
                        continue
                    self.project.set_translation(bubble, bubble.translation, "confirmed",
                                                 bubble.translation_language or language)
                    changed.append((bubble.id, bubble.translation_state, bubble.translation_language,
                                    bubble.translation))
        except (KeyError, ValueError) as exc:
            changed = []
            self.error(exc)
        if changed:
            self.remember({"kind": "confirm", "page": self.page_id, "id": self.selected_id, "label": label,
                           "states": changed})
        self.regions = self.project.bubbles(self.page_id)
        self.canvas.set_bubbles(self.regions)
        self.refresh_regions(self.selected_id)
        return len(changed)

    def confirm_and_next(self):
        """Ctrl+Enter: this line is final; on to the next one that is not, across pages."""
        if self.project is None:
            return
        self.finish_role_input()
        region = self.current_region()
        if region is not None:
            if not region.translation.strip():
                self.statusBar().showMessage("这句还没有译文，写好后再定稿。")
                self.edit_translation()
                return
            if region.translation_state != "confirmed":
                self.confirm_lines([region], "定稿")
        place = self.neighbour_line(1, unfinished=True, wrap=True)
        if place is None:
            self.statusBar().showMessage("整章的对白都已定稿。")
            return
        self.go_to_line(*place, edit=True)
        left = sum(1 for *_ids, final in self.project.line_order() if not final)
        self.statusBar().showMessage(f"已定稿。还有 {left} 句没定稿，Ctrl+Z 可撤回刚才的定稿。"
                                     if region is not None else f"还有 {left} 句没定稿。")

    def confirm_page(self):
        if self.page_id is None:
            return
        self.finish_role_input()
        drafts = [b for b in self.regions if b.translation.strip() and b.translation_state == "machine"]
        count = self.confirm_lines(drafts, "本页全部定稿") if drafts else 0
        self.statusBar().showMessage(f"本页 {count} 句机器草稿已定稿。Ctrl+Z 可撤回。" if count
                                     else "本页没有待定稿的机器草稿。")

    def retranslate_selected(self):
        region = self.current_region()
        if region is None:
            return
        if not region.source.strip():
            self.statusBar().showMessage("这句还没有原文，先识别或填写原文再翻译。")
            return
        if region.translation_state in ("manual", "confirmed"):
            self.statusBar().showMessage("这句是人工写的或已定稿的译文，不会被重译；要重译请先清空译文。")
            return
        self.finish_role_input()
        self.open_translation(scope="selected", quick=True)

    def make_shortcuts(self):
        def shortcut(keys, slot, label):
            action = QAction(label, self)
            action.setShortcuts([QKeySequence(k) for k in keys])
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            action.triggered.connect(slot)
            self.addAction(action)
            return action
        self.shortcut_actions = {
            "delete": shortcut(["Delete", "Backspace"], lambda: self.delete_page() if self.pages_list.hasFocus()
                               else self.delete_region(confirm=False), "删除这处对白"),
            "page_next": shortcut(["PgDown"], lambda: self.page_key(1), "下一页"),
            "page_previous": shortcut(["PgUp"], lambda: self.page_key(-1), "上一页"),
            "rename_page": shortcut(["F2"], lambda: self.rename_page(), "重命名这一页"),
            "palette": shortcut(["Ctrl+K"], lambda: self.open_palette(), "搜索功能"),
            "draw": shortcut(["N"], lambda: self.page_id is not None and self.draw_button.setChecked(True), "圈选新对白"),
            "cut": shortcut(["C"], lambda: self.toggle_mode("cut"), "切割模式"),
            "remove": shortcut(["D"], lambda: self.toggle_mode("delete"), "删除模式"),
            "normal": shortcut(["V"], lambda: self.set_mode("normal"), "选择模式"),
            "next": shortcut(["]"], lambda: self.step_region(1), "下一处对白"),
            "previous": shortcut(["["], lambda: self.step_region(-1), "上一处对白"),
            "fit": shortcut(["F", "Ctrl+0"], lambda: self.canvas.zoom_fit(), "适合窗口"),
            "tint": shortcut(["T"], lambda: self.tint_button.toggle(), "区域着色开关"),
            "confirm_next": shortcut(["Ctrl+Enter", "Ctrl+Return"], self.confirm_and_next, "定稿并跳到下一句"),
            "line_next": shortcut(["Alt+Down"], lambda: self.step_region(1, edit=True), "下一句（光标进译文）"),
            "line_previous": shortcut(["Alt+Up"], lambda: self.step_region(-1, edit=True), "上一句（光标进译文）"),
            "zoom_in": shortcut(["Ctrl+=", "Ctrl++"], lambda: self.canvas.zoom_by(1.25), "放大画布"),
            "zoom_out": shortcut(["Ctrl+-"], lambda: self.canvas.zoom_by(0.8), "缩小画布"),
            "zoom_actual": shortcut(["Ctrl+1"], lambda: self.canvas.zoom_to(1.0), "画布原大 100%"),
        }
        keys = self.shortcut_actions
        self.translation_menu.insertAction(self.confirm_action, keys["confirm_next"])
        self.retranslate_action = QAction("重译所选这句", self)
        self.retranslate_action.triggered.connect(self.retranslate_selected)
        self.translation_menu.insertAction(self.confirm_action, self.retranslate_action)
        self.confirm_action.setText("定稿并指定语言…")
        self.review_menu.addSeparator()
        self.page_confirm_action = self.review_menu.addAction("本页机器草稿全部定稿", self.confirm_page)

    # -- the steps in the header

    def schedule_flow(self):
        if hasattr(self, "flow_timer"):
            self.flow_timer.start()

    def update_flow(self):
        steps = self.flow_bar.steps
        if self.project is None:
            for step, caption in zip(steps, ("拖进图片或文件夹", "", "", "", "")):
                step.set_progress(caption, "todo")
            steps[0].set_progress("拖进图片或文件夹", "next", 0, "导入漫画图片（Ctrl+I），也可以直接拖进窗口")
            return
        try:
            n = self.project.progress()
            self.pages_list.set_states(self.project.page_overview())
        except sqlite3.ProgrammingError:      # the project was closed meanwhile
            return
        pages, regions = n["pages"], n["regions"]
        done = [pages > 0,
                pages > 0 and n["scanned"] >= pages,
                regions > 0 and n["translated"] >= regions,
                regions > 0 and n["final"] >= regions and n["doubts"] == 0,
                False]
        if pages and done[1] and regions == 0:      # pages without any dialogue need no translation
            done[2] = done[3] = True
        upcoming = next((i for i, d in enumerate(done) if not d), None)
        state = lambda i: "done" if done[i] else "next" if i == upcoming else "todo"
        folder = export_folder(self.project.path)
        exported = ""
        if folder.is_dir() and any(folder.iterdir()):
            exported = "上次 " + QDateTime.fromSecsSinceEpoch(int(folder.stat().st_mtime)).toString("M月d日 HH:mm")
        steps[0].set_progress(f"{pages} 页" if pages else "拖进图片或文件夹", state(0), 1.0 if pages else 0,
                              "点按导入更多图片（Ctrl+I）；▾ 里有导入文件夹、粘贴截图")
        steps[1].set_progress(f"{n['scanned']}/{pages} 页" if not done[1] else f"共 {regions} 处",
                              state(1), n["scanned"] / pages if pages else 0,
                              "点按为还没找过的页面自动找对白；▾ 里可重新找、只找本页")
        steps[2].set_progress(f"{n['translated']}/{regions} 处" if regions else "等待对白", state(2),
                              n["translated"] / regions if regions else 0,
                              "点按翻译对白；▾ 里有章节资料、翻译记录")
        review = f"{n['final']}/{regions} 定稿" if regions else "等待译文"
        if n["doubts"]:
            review = f"{n['doubts']} 处疑点 · " + review
        steps[3].set_progress(review, state(3), n["final"] / regions if regions else 0,
                              "点按跳到下一处要看的对白：先原文疑点，再机器草稿")
        steps[4].set_progress(exported or "整章存为图片", "next" if upcoming == 4 else "todo", 0,
                              f"点按把整章存为图片，放在工程旁的「{folder.name}」文件夹（Ctrl+Shift+E）")
        self.flow_bar.update()

    def flow_find(self):
        if self.project is None:
            return
        ids = self.project.unscanned_pages()
        if ids:
            self.find_dialogue(ids)
        else:
            self.statusBar().showMessage("每一页都已找过对白。要重新找，请用「找对白 ▾」里的「重新找对白」。")
            self.find_button.show_menu()

    def next_review(self):
        """Go to the next dialogue that wants a look: open doubts first, then machine drafts."""
        if self.project is None:
            return
        if self.project.source_check_places():
            self.next_source_check()
            return
        places = self.project.review_places()
        if not places:
            left = self.project.progress()
            missing = left["regions"] - left["translated"]
            self.statusBar().showMessage(f"还有 {missing} 处没有译文，先翻译再校对。" if missing
                                         else "整章的译文都已定稿。")
            return
        self.jump_to_next(places, "待校对的机器草稿")

    def jump_to_next(self, places, label):
        """Select the first of places (page id, bubble id) after the selected dialogue, wrapping round."""
        order = {page.id: i for i, page in enumerate(self.project.pages())}
        here = (order.get(self.page_id, -1),
                next((i for i, r in enumerate(self.regions) if r.id == self.selected_id), -1))
        ranked = []
        for page_id, bubble_id in places:
            bubbles = [b.id for b in self.project.bubbles(page_id)]
            ranked.append(((order[page_id], bubbles.index(bubble_id)), page_id, bubble_id))
        ranked.sort()
        _, page_id, bubble_id = next((r for r in ranked if r[0] > here), ranked[0])
        for i in range(self.pages_list.count()):
            item = self.pages_list.item(i)
            if item.data(USER_ROLE) == page_id:
                if self.pages_list.currentItem() is item:
                    self.show_page(item)
                else:
                    self.pages_list.setCurrentItem(item)
                break
        self.select_region(bubble_id)
        self.statusBar().showMessage(f"{label} {[r[2] for r in ranked].index(bubble_id) + 1}/{len(ranked)}")

    # -- Ctrl+K

    def palette_commands(self) -> list[Command]:
        seen = {id(self.shortcut_actions["palette"])}
        steps = self.flow_bar.steps
        found = []
        for where, menu in (("导入", steps[0].menu), ("找对白", steps[1].menu), ("翻译", self.translation_menu),
                            ("校对", self.review_menu), ("导出", steps[4].menu),
                            ("页面处理", self.process_button.menu()), ("对白形状", self.shape_button.menu()),
                            ("工程", self.file_menu)):
            if menu is not None:
                found += commands_in(menu, where, seen)
        if self.page_id is not None:
            ids = self.page_ids()
            index = ids.index(self.page_id)
            page_commands = [("删除当前页", lambda: self.delete_page()),
                             ("在当前页后插入图片", lambda: self.insert_images_after(self.page_id))]
            if index > 0:
                page_commands.append(("当前页上移一页", lambda: self.move_page(self.page_id, -1)))
            if index < len(ids) - 1:
                page_commands.append(("当前页下移一页", lambda: self.move_page(self.page_id, 1)))
            found += [Command(title, "页面", run) for title, run in page_commands]
        for key, action in self.shortcut_actions.items():
            if id(action) not in seen and action.isEnabled():
                seen.add(id(action))
                found.append(command_for(action, "编辑"))
        found.append(Command("切换日间 / 夜间主题", "外观", self.toggle_theme))
        return found

    def palette_extra(self, query: str) -> list[Command]:
        if self.project is None:
            return []
        extra = []
        pages = self.project.pages()
        number = query.strip().lstrip("第").rstrip("页").strip()
        if number.isdigit() and 1 <= int(number) <= len(pages):
            n = int(number)
            extra.append(Command(f"跳到第 {n} 页", pages[n - 1].name,
                                 lambda r=n - 1: self.pages_list.setCurrentRow(r), kind="page"))
        if len(query.strip()) >= 1 and not number.isdigit():
            order = {p.id: i for i, p in enumerate(pages, 1)}
            numbers = {}
            for page_id, bubble_id, source, translation in self.project.find_lines(query.strip()):
                if page_id not in numbers:
                    numbers[page_id] = [b.id for b in self.project.bubbles(page_id)]
                line = " ".join((translation or source).split())
                extra.append(Command(line or "（空）", f"第 {order[page_id]} 页 · 对白 {numbers[page_id].index(bubble_id) + 1}",
                                     lambda p=page_id, b=bubble_id: self.show_line(p, b), kind="line"))
        return extra

    def show_line(self, page_id, bubble_id):
        self.go_to_page(page_id)
        self.select_region(bubble_id)

    def open_palette(self):
        self.palette.set_theme(self.theme_name)
        self.palette.open(self.palette_commands())

    # -- export into the folder beside the project

    def export_all(self):
        if self.project is None or self.page_id is None:
            return
        folder = export_folder(self.project.path)
        def done(written):
            self.statusBar().showMessage(f"已导出 {len(written)} 页到「{folder.name}」。")
            self.statusBar().offer("打开文件夹", self.open_export_folder)
            self.schedule_flow()
        self.run_job("正在导出整章…", lambda project, progress: export_pages(project, folder, progress), done)

    def export_book_here(self):
        if self.project is None or self.page_id is None:
            return
        folder = export_folder(self.project.path)
        target = folder / f"{self.project.path.stem}.cbz"
        def perform(project, progress):
            folder.mkdir(parents=True, exist_ok=True)
            progress("正在打包整章…")
            export_chapter(project, target)
            return target
        def done(out):
            self.statusBar().showMessage(f"已导出到「{folder.name}」：{out.name}")
            self.statusBar().offer("打开文件夹", self.open_export_folder)
            self.schedule_flow()
        self.run_job("正在打包整章…", perform, done)

    def open_export_folder(self):
        if self.project is None:
            return
        folder = export_folder(self.project.path)
        if not folder.is_dir():
            self.statusBar().showMessage(f"还没有导出过。导出后会放在工程旁的「{folder.name}」文件夹。")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    # -- pages: order, names, removal

    def page_ids(self) -> list[int]:
        return [self.pages_list.item(i).data(USER_ROLE) for i in range(self.pages_list.count())]

    def page_name(self, page_id) -> str:
        return next((p.name for p in self.project.pages() if p.id == page_id), "")

    def pages_busy(self) -> bool:
        if self.job is not None or self.auto_job is not None:
            self.statusBar().showMessage("正在导入或找对白，完成后再调整页面。")
            return True
        return False

    def page_key(self, step):
        """PgUp/PgDn: scroll the text box the cursor is in, else turn the page."""
        focus = QApplication.focusWidget()
        if isinstance(focus, (QPlainTextEdit, QTextEdit)):
            focus.verticalScrollBar().triggerAction(
                QAbstractSlider.SliderAction.SliderPageStepAdd if step > 0
                else QAbstractSlider.SliderAction.SliderPageStepSub)
            return
        self.step_page(step)

    def step_page(self, step):
        row = self.pages_list.currentRow() + step
        if 0 <= row < self.pages_list.count():
            self.pages_list.setCurrentRow(row)

    def wheel_page(self, step):
        """The wheel ran past the page on the canvas: leaf on to the next or previous page."""
        row = self.pages_list.currentRow() + step
        count = self.pages_list.count()
        if not 0 <= row < count:
            self.statusBar().showMessage("已经是最后一页。" if step > 0 else "已经是第一页。", 2500)
            return
        self.pages_list.setCurrentRow(row)
        name = self.pages_list.item(row).data(NAME_ROLE) or ""
        self.statusBar().showMessage(f"第 {row + 1} / {count} 页 · {name}　滚轮翻页，Ctrl+滚轮缩放", 4000)

    def show_page_menu(self, pos):
        item = self.pages_list.itemAt(pos)
        if item is None or self.project is None:
            return
        self.pages_list.setCurrentItem(item)
        menu = self.page_menu(item.data(USER_ROLE))
        menu.exec(self.pages_list.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def page_menu(self, page_id):
        menu = QMenu(self)
        ids = self.page_ids()
        index = ids.index(page_id)
        title = menu.addAction(f"第 {index + 1} 页 · {self.page_name(page_id)}")
        title.setEnabled(False)
        menu.addAction("重命名…\tF2", lambda: self.rename_page(page_id))
        up = menu.addAction("上移一页", lambda: self.move_page(page_id, -1))
        up.setEnabled(index > 0)
        down = menu.addAction("下移一页", lambda: self.move_page(page_id, 1))
        down.setEnabled(index < len(ids) - 1)
        menu.addSeparator()
        menu.addAction("在此页后插入图片…", lambda: self.insert_images_after(page_id))
        menu.addSeparator()
        menu.addAction("删除这一页\tDelete", lambda: self.delete_page(page_id))
        return menu

    def apply_page_order(self, ids, label):
        old = [p.id for p in self.project.pages()]
        if ids == old:
            return False
        self.project.set_page_order(ids)
        self.remember({"kind": "page_order", "page": self.page_id, "order": old, "label": label})
        self.reload_pages(self.page_id)
        return True

    def move_page(self, page_id, step):
        if self.pages_busy():
            return
        ids = [p.id for p in self.project.pages()]
        index = ids.index(page_id)
        target = index + step
        if not 0 <= target < len(ids):
            return
        ids.insert(target, ids.pop(index))
        try:
            self.apply_page_order(ids, "调整页序")
            self.go_to_page(page_id)
            self.statusBar().showMessage(f"已移到第 {target + 1} 页。Ctrl+Z 可撤回。")
        except Exception as exc:
            self.error(exc)

    def pages_dragged(self):
        """The page list was reordered by dragging: store the new order."""
        if self.project is None:
            return
        ids = self.page_ids()
        if self.job is not None or self.auto_job is not None:
            self.reload_pages(self.page_id)
            self.statusBar().showMessage("正在导入或找对白，完成后再调整页序。")
            return
        try:
            if self.apply_page_order(ids, "拖动调整页序"):
                self.statusBar().showMessage("页序已调整。Ctrl+Z 可撤回。")
        except Exception as exc:
            self.reload_pages(self.page_id)
            self.error(exc)

    def rename_page(self, page_id=None):
        page_id = page_id if page_id is not None else self.page_id
        if page_id is None or self.project is None:
            return
        old = self.page_name(page_id)
        name, ok = QInputDialog.getText(self, "重命名页面", "页面名称：", QLineEdit.EchoMode.Normal, old)
        name = name.strip()
        if not ok or not name or name == old:
            return
        try:
            self.project.rename_page(page_id, name)
            self.remember({"kind": "page_rename", "page": page_id, "name": old, "label": "重命名页面"})
            self.reload_pages(page_id)
        except Exception as exc:
            self.error(exc)

    def delete_page(self, page_id=None):
        page_id = page_id if page_id is not None else self.page_id
        if page_id is None or self.project is None or self.pages_busy():
            return
        ids = self.page_ids()
        index = ids.index(page_id)
        name = self.page_name(page_id)
        try:
            snapshot = self.project.delete_page(page_id)
        except Exception as exc:
            self.error(exc)
            return
        self.remember({"kind": "page_delete", "page": page_id, "snapshot": snapshot, "order": ids,
                       "label": "删除页面"})
        rest = [i for i in ids if i != page_id]
        self.reload_pages(rest[min(index, len(rest) - 1)] if rest else None)
        self.update_actions()
        self.statusBar().showMessage(f"已删除第 {index + 1} 页「{name}」。Ctrl+Z 可撤回。")

    def undo_page_edit(self, entry):
        try:
            if entry["kind"] == "page_delete":
                self.project.restore_page(entry["snapshot"])
                self.project.set_page_order([i for i in entry["order"] if i in {p.id for p in self.project.pages()}])
            elif entry["kind"] == "page_order":
                self.project.set_page_order(entry["order"])
            elif entry["kind"] == "page_rename":
                self.project.rename_page(entry["page"], entry["name"])
            self.reload_pages(entry["page"])
            self.update_actions()
            self.statusBar().showMessage(f"已撤销：{entry['label']}")
        except Exception as exc:
            self.reload_pages(self.page_id)
            self.error(exc)

    def insert_images_after(self, page_id):
        names, _ = QFileDialog.getOpenFileNames(self, "在此页后插入图片", "", IMAGE_FILTER)
        if names and not self.pages_busy():
            self.import_pages(self.pages_from(read_drop(names).images), after=page_id)

    def show_canvas_menu(self, region_id, pos):
        menu = self.canvas_menu(region_id)
        if menu is not None:
            menu.exec(pos)
            menu.deleteLater()

    def canvas_menu(self, region_id):
        """The right-click menu for a region on the canvas, or for the page when region_id is None."""
        if self.page_id is None:
            return None
        menu = QMenu(self)
        keys = self.shortcut_actions
        if region_id is not None:
            self.select_region(region_id)
            region = next((r for r in self.regions if r.id == region_id), None)
            index = [r.id for r in self.regions].index(region_id) + 1
            title = menu.addAction(f"对白 {index}")
            title.setEnabled(False)
            if region and self.project.source_check(region):
                menu.addAction("采用原文疑点建议", self.adopt_source_check)
            if region and region.translation.strip() and region.translation_state != "confirmed":
                menu.addAction(keys["confirm_next"])
            if region and region.source.strip() and region.translation_state not in ("manual", "confirmed"):
                menu.addAction("重译这句" if region.translation.strip() else "翻译这句", self.retranslate_selected)
            menu.addAction("编辑译文\tEnter", self.edit_translation)
            menu.addAction("识别选区文字…", lambda: self.start_ocr(True))
            menu.addSeparator()
            menu.addAction("切掉多余部分（圈出要去掉的）", lambda: self.draw_shape("cut"))
            menu.addAction("补上一块（圈出要加进来的）", lambda: self.draw_shape("add"))
            menu.addAction("重画气泡轮廓", lambda: self.draw_shape("points"))
            shape = menu.addMenu("擦除与排版")
            shape.addAction("画原文擦除区", lambda: self.draw_shape("erase_points"))
            shape.addAction("画译文排版区", lambda: self.draw_shape("layout_points"))
            shape.addAction("擦除与排版恢复为气泡轮廓", self.reset_masks)
            group = menu.addMenu("拆分、合并与顺序")
            group.addAction("拆成两处对白…", lambda: self.edit_group(False))
            group.addAction("合并两处对白…", lambda: self.edit_group(True))
            group.addAction("阅读顺序提前一位", lambda: self.move_region(-1))
            group.addAction("阅读顺序延后一位", lambda: self.move_region(1))
            menu.addSeparator()
            menu.addAction(keys["delete"])
        else:
            menu.addAction(keys["draw"])
        menu.addSeparator()
        menu.addAction(keys["cut"])
        menu.addAction(keys["remove"])
        if self.mode != "normal":
            menu.addAction(keys["normal"])
        menu.addSeparator()
        menu.addAction(self.undo_action)
        menu.addAction(keys["tint"])
        menu.addAction(keys["fit"])
        return menu

    # -- undo for region edits

    def remember(self, entry):
        if not entry["kind"].startswith("page_"):
            entry["version"] = self.project.active_version(entry["page"])
        self.undo_stack.append(entry)
        del self.undo_stack[:-50]

    def remember_shape(self, region, label):
        self.remember({"kind": "shape", "page": region.page_id, "id": region.id, "label": label,
                       "points": list(region.points), "erase": region.erase_points, "layout": region.layout_points})

    def go_to_page(self, page_id):
        for i in range(self.pages_list.count()):
            item = self.pages_list.item(i)
            if item.data(USER_ROLE) == page_id:
                if self.pages_list.currentItem() is not item:
                    self.pages_list.setCurrentItem(item)
                return True
        return False

    def undo_region_edit(self):
        """Take back the last change to the regions: a new outline, a cut, a new or deleted region."""
        if self.project is None or not self.undo_stack:
            self.statusBar().showMessage("没有可撤销的修改。")
            return
        entry = self.undo_stack.pop()
        if entry["kind"].startswith("page_"):
            self.undo_page_edit(entry)
            return
        if not self.go_to_page(entry["page"]):
            self.statusBar().showMessage("该页已不存在，无法撤销。")
            return
        selected = self.selected_id
        try:
            switched = self.project.active_version(entry["page"]) != entry["version"]
            if switched:
                self.finish_role_input()
            with self.project.transaction():
                if switched:
                    self.project.use_version(entry["page"], entry["version"])
                current = {b.id: b for b in self.project.bubbles(entry["page"])}
                if entry["kind"] == "shape":
                    if entry["id"] not in current:
                        raise ValueError("该对白已被拆分、合并或删除，无法撤销这一步。")
                    self.project.update_bubble(replace(current[entry["id"]], points=entry["points"],
                                                       erase_points=entry["erase"], layout_points=entry["layout"]))
                    selected = entry["id"]
                elif entry["kind"] == "confirm":
                    self.project.restore_translation_states(entry["states"])
                    selected = entry["id"]
                elif entry["kind"] == "create":
                    for bubble_id in entry["ids"]:
                        if bubble_id in current:
                            self.project.delete_bubble(bubble_id)
                    selected = None
                else:
                    self.project.restore_regions(entry["page"], entry["snapshot"])
                    selected = entry["snapshot"]["rows"]["bubbles"][-1]["id"]
        except Exception as exc:
            self.undo_stack.append(entry)
            self.regions = self.project.bubbles(self.page_id)
            self.canvas.set_bubbles(self.regions)
            self.refresh_regions(self.selected_id)
            self.error(exc)
            return
        if switched:
            self.show_page(self.pages_list.currentItem())
            self.select_region(selected)
        else:
            self.regions = self.project.bubbles(self.page_id)
            self.canvas.set_bubbles(self.regions)
            self.refresh_regions(selected)
        prefix = "已切回操作时的页面版本，" if switched else ""
        self.statusBar().showMessage(f"{prefix}已撤销：{entry['label']}")

    # -- region states at a glance

    def set_tint(self, enabled):
        QSettings("ComicWorkbench", "Workbench").setValue("ui/tint", bool(enabled))
        self.canvas.set_tint(enabled)

    def status_dot(self, key):
        pixmap = QPixmap(12, 12)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.canvas.status_color(key))
        painter.drawEllipse(1, 1, 10, 10)
        painter.end()
        return QIcon(pixmap)

    def update_status_legend(self):
        counts = self.canvas.status_counts()
        for key, chip in self.status_chips.items():
            chip.setText(f"{STATUS_LABELS[key]} {len(counts[key])}")
            chip.setToolTip(f"{STATUS_LABELS[key]} {len(counts[key])} 处 · {STATUS_HINTS[key]}\n点按跳到本页下一处。")
            chip.setVisible(bool(counts[key]))
        self.fit_status_chips()

    def fit_status_chips(self):
        """Chips say "机器草稿 7" while the row has room, else just a coloured dot and the number."""
        chips = [(key, chip) for key, chip in self.status_chips.items() if not chip.isHidden()]
        for key, chip in chips:
            chip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            chip.setIcon(self.status_dot(key))
        layout = self.canvas_bar.layout()
        layout.invalidate()
        compact = layout.sizeHint().width() > self.canvas_bar.width()
        if compact:
            for key, chip in chips:
                chip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
                chip.setIcon(self.status_badge(key, chip.text().rsplit(" ", 1)[-1]))

    def status_badge(self, key, count):
        """A dot and a number drawn as one icon, for a chip with no room for its words."""
        font = QFont(self.font())
        font.setPixelSize(12)
        width = 14 + QFontMetrics(font).horizontalAdvance(count)
        ratio = 2
        pixmap = QPixmap(width * ratio, 16 * ratio)
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.canvas.status_color(key))
        painter.drawEllipse(QRectF(1, 4, 8, 8))
        painter.setFont(font)
        painter.setPen(QColor("#E6D6DC" if self.theme_name == "night" else "#4D3F34"))
        painter.drawText(QRectF(13, 0, width - 13, 16), Qt.AlignmentFlag.AlignVCenter, count)
        painter.end()
        icon = QIcon(pixmap)
        return icon

    def jump_to_status(self, key):
        ids = self.canvas.status_counts()[key]
        if not ids:
            return
        order = [r.id for r in self.regions]
        here = order.index(self.selected_id) if self.selected_id in order else -1
        target = next((b for b in ids if order.index(b) > here), ids[0])
        self.select_region(target)
        self.canvas.reveal(target)
        self.statusBar().showMessage(f"{STATUS_LABELS[key]} {ids.index(target) + 1}/{len(ids)} · {STATUS_HINTS[key]}")

    def edit_group(self, merge):
        from region_groups import split_dialog, split_region, merge_dialog, merge_regions
        region = next((r for r in self.regions if r.id == self.selected_id), None)
        if not region:
            return
        image = QImage.fromData(self.project.image_bytes(self.page_id))
        try:
            if merge:
                others = [r for r in self.regions if r.id != region.id]
                if not others:
                    self.statusBar().showMessage("本页至少需要两处对白才能合并。")
                    return
                other = merge_dialog(self, image, region, others)
                if other is None:
                    return
                selected = merge_regions(self.project, region, other)
            else:
                parts = split_dialog(self, image, region)
                if parts is None:
                    return
                selected = split_region(self.project, region, parts)
        except Exception as exc:
            self.error(exc)
            return
        self.regions = self.project.bubbles(self.page_id)
        self.canvas.set_bubbles(self.regions)
        self.refresh_regions(selected)

    def move_region(self, step):
        ids = [r.id for r in self.regions]
        if self.selected_id not in ids:
            return
        index = ids.index(self.selected_id)
        target = index + step
        if 0 <= target < len(ids):
            ids[index], ids[target] = ids[target], ids[index]
            try:
                self.project.set_reading_order(self.page_id, ids)
            except Exception as exc:
                self.error(exc)
                return
            self.regions = self.project.bubbles(self.page_id)
            self.canvas.set_bubbles(self.regions)
            self.refresh_regions(self.selected_id)

    def persist_region(self, region):
        try:
            self.project.update_bubble(region)
        except Exception as exc:
            self.error(exc)
            return
        self.regions = self.project.bubbles(self.page_id)
        self.canvas.set_bubbles(self.regions)
        self.refresh_regions(region.id)

    def create_region(self, points):
        if self.mode == "cut" and not self.draw_target:
            self.cut_where_circled(points)
            return
        target = self.draw_target
        self.draw_button.setChecked(False)
        if self.page_id is None:
            return
        if target:
            region_id, key = target
            if key == "sound_effect":
                self.sound_effects_button.drawn(region_id, points)
                return
            region = next((r for r in self.regions if r.id == region_id), None)
            if region:
                from canvas import _outline
                if key != "points" and _outline(region.points).intersected(_outline(points)).isEmpty():
                    self.error("圈出的范围要和这个对白区域有重叠。")
                    return
                if key in ("cut", "add"):
                    shaped = reshape_points(region.points, points, key)
                    if shaped is None:
                        self.statusBar().showMessage("轮廓没有变化：请圈住轮廓边缘要切掉或补上的部分。")
                        return
                    self.remember_shape(region, "切掉多余部分" if key == "cut" else "补上一块")
                    self.persist_region(replace(region, points=shaped))
                    self.statusBar().showMessage(("已切掉圈出的部分" if key == "cut" else "已补上圈出的部分")
                                                 + "。Ctrl+Z 可撤销。")
                    return
                self.remember_shape(region, {"points": "重画气泡轮廓", "erase_points": "画原文擦除区",
                                             "layout_points": "画译文排版区"}[key])
                self.persist_region(replace(region, **{key: points}))
            return
        try:
            bubble = self.project.add_bubble(self.page_id, points)
            self.remember({"kind": "create", "page": self.page_id, "ids": [bubble.id], "label": "圈选新对白"})
            self.regions.append(bubble)
            self.canvas.set_bubbles(self.regions)
            self.refresh_regions(bubble.id)
            self.translation.setFocus()
            self.statusBar().showMessage("区域已保存，可以填写对白。")
        except Exception as exc:
            self.error(exc)

    def build_source_check(self):
        """The translation model's doubt about machine-read source text, with the choice to fix it."""
        box = QFrame()
        box.setObjectName("sourceCheck")
        row = QHBoxLayout(box)
        row.setContentsMargins(10, 7, 7, 7)
        row.setSpacing(8)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.source_check_text = QLabel()
        self.source_check_text.setObjectName("sourceCheckText")
        self.source_check_reason = QLabel()
        self.source_check_reason.setObjectName("sourceCheckReason")
        for label in (self.source_check_text, self.source_check_reason):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            words.addWidget(label)
        words.addStretch(1)
        row.addLayout(words, 1)
        buttons = QVBoxLayout()
        buttons.setSpacing(4)
        self.source_check_adopt = create_button("采用", self.adopt_source_check, primary=True)
        self.source_check_adopt.setToolTip("按建议改正原文，译文保持不变")
        buttons.addWidget(self.source_check_adopt)
        buttons.addWidget(create_button("忽略", self.dismiss_source_check, subtle=True))
        row.addLayout(buttons)
        box.hide()
        self.source_check_box = box
        return box

    def show_source_check(self, region):
        check = self.project.source_check(region) if region and self.project else None
        self.source_check_box.setVisible(check is not None)
        if check:
            self.source_check_text.setText(f"疑似认错  「{check['quote']}」→「{check['fix']}」")
            self.source_check_reason.setText(check["reason"])
            self.source_check_reason.setVisible(bool(check["reason"]))

    def adopt_source_check(self):
        region = next((r for r in self.regions if r.id == self.selected_id), None)
        check = self.project.source_check(region) if region else None
        if not check:
            return
        fixed = region.source.replace(check["quote"], check["fix"], 1)
        try:
            self.project.update_bubble(replace(region, source=fixed, source_origin="manual"), expected=region)
        except Exception as exc:
            self.error(exc)
            return
        finally:
            self.regions = self.project.bubbles(self.page_id)
            self.refresh_regions(region.id)
        self.statusBar().showMessage(f"原文已改为「{check['fix']}」，译文未变。")

    def dismiss_source_check(self):
        region = next((r for r in self.regions if r.id == self.selected_id), None)
        if region is None:
            return
        try:
            with self.project.transaction():
                self.project.set_source_check(region, None)
        except Exception as exc:
            self.error(exc)
            return
        finally:
            self.refresh_regions(region.id)
        self.statusBar().showMessage("已忽略这条原文疑点，原文保持不变。")

    def next_source_check(self):
        """Go to the next open source doubt after the selected dialogue, across the chapter."""
        if self.project is None:
            return
        places = self.project.source_check_places()
        if not places:
            self.statusBar().showMessage("整章没有待处理的原文疑点。")
            return
        self.jump_to_next(places, "原文疑点")

    def refresh_regions(self, selected, *, reselect=True):
        self.region_list.blockSignals(True)
        self.region_list.refill("选择对白区域" if self.regions else "尚无对白区域")
        doubts = {bubble_id for _page, bubble_id in self.project.source_check_places()} if self.project else set()
        self.canvas.set_doubts(doubts)
        for idx, region in enumerate(self.regions, 1):
            mark = ("原文疑点" if region.id in doubts
                    else "自动识别" if region.source_origin == "ocr" and not region.translation else "")
            key = self.canvas.status(region.id)
            self.region_list.add_region(f"对白 {idx} · {mark}" if mark else f"对白 {idx}", region.id,
                                        self.canvas.status_color(key) if key else None,
                                        region.source, region.translation, mark)
        self.regions_heading.setText(f"本页对白 · {len(self.regions)}" if self.regions else "本页对白")
        self.schedule_flow()
        self.update_status_legend()
        if not reselect:
            self.region_list.setCurrentIndex(max(0, self.region_list.findData(selected)))
        self.region_list.blockSignals(False)
        if reselect:
            self.select_region(selected)
        else:
            self.canvas.select_bubble(selected)

    def region_index_changed(self, idx):
        if not self.loading:
            self.select_region(self.region_list.itemData(idx))

    def select_region(self, region_id):
        if self.loading:
            return
        self.finish_role_input()
        self.loading = True
        try:
            region = next((r for r in self.regions if r.id == region_id), None)
            self.selected_id = region.id if region else None
            self.region_list.setCurrentIndex(self.region_list.findData(self.selected_id) if region else 0)
            self.canvas.select_bubble(self.selected_id)
            self.fields.setEnabled(region is not None)
            self.show_inspector(region is not None)
            self.source.setPlainText(region.source if region else "")
            self.source_label.setText("原文 · 自动识别（请核对）" if region and region.source_origin == "ocr"
                                      else "原文 · 手动" if region and region.source else "原文")
            self.translation.setPlainText(region.translation if region else "")
            self.update_translation_state(region)
            self.show_source_check(region)
            self.speaker.setText(region.speaker if region else "")
            self.listener.setText(region.listener if region else "")
            self.font_family.setCurrentFont(QFont(qt_family(region.font_family) if region else "Microsoft YaHei UI"))
            self.font_size.setValue(region.font_size if region else 24)
            self.font_bold.setChecked(bool(region and region.font_bold))
            self.show_lettering_fit(region)
        finally:
            self.loading = False

    def show_lettering_fit(self, region):
        can_compare = bool(region and region.translation.strip())
        self.variants_button.setEnabled(can_compare)
        self.variant_action.setEnabled(can_compare)
        message = ""
        if region and region.gen_mode == "generated":
            message = "生成字层"
        elif region and region.translation.strip():
            fit = self.canvas.lettering_fit(region.id)
            if not fit or not fit.complete:
                message = "译文未能完整排入。可扩大排版区或缩短译文。"
            elif fit.pixels < region.font_size:
                message = f"实际 {fit.pixels} px · {fit.lines} 行（设定 {region.font_size} px）"
            else:
                message = f"实际 {fit.pixels} px · {fit.lines} 行"
        if region and region.gen_mode:
            prefix = "第四档 · 本地嵌字" if region.gen_mode == "local" else "第四档"
            message = " · ".join(filter(None, [prefix, message, region.gen_model]))
            if region.gen_note:
                message += "\n" + region.gen_note
        self.lettering_status.setText(message)
        self.lettering_status.setVisible(bool(message))
        self.update_fold_summaries(region)

    def update_fold_summaries(self, region):
        """The one-line summaries the folded 角色 and 排字 sections show."""
        speaker, listener = (region.speaker.strip(), region.listener.strip()) if region else ("", "")
        self.roles_section.set_summary(f"{speaker or '？'} → {listener or '？'}" if speaker or listener else "未填写")
        if region is None:
            self.lettering_section.set_summary("")
            return
        status = self.lettering_status.text().split("\n")[0]
        if "未能完整排入" in status:
            self.lettering_section.set_summary("排不下 · 缩短译文或扩大排版区", warn=True)
            return
        family = qt_family(region.font_family) or region.font_family
        self.lettering_section.set_summary(" · ".join(filter(None, [family, status or f"{region.font_size} px"])))

    def finish_role_input(self):
        if self.loading or self.selected_id is None:
            return
        if not (self.speaker.isModified() or self.listener.isModified()):
            return
        # Commit the finished name once, including when a shortcut changes page or closes the window.
        self.speaker.setModified(False)
        self.listener.setModified(False)
        region = next((b for b in self.regions if b.id == self.selected_id), None)
        if region and (region.speaker, region.listener) != (self.speaker.text(), self.listener.text()):
            self.save_region()

    def save_region(self, *_, explicit_family=None):
        if self.loading or self.selected_id is None:
            return
        index = next(i for i, r in enumerate(self.regions) if r.id == self.selected_id)
        old = self.regions[index]
        font_changes = {}
        control = self.sender()
        if explicit_family is not None or control is self.font_family:
            font_changes["font_family"] = explicit_family or project_family(self.font_family.currentFont().family())
        elif control is self.font_size:
            font_changes["font_size"] = self.font_size.value()
        elif control is self.font_bold:
            font_changes["font_bold"] = self.font_bold.isChecked()
        if font_changes:
            font_changes["font_source"] = "manual"
        region = replace(old, source=self.source.toPlainText(), translation=self.translation.toPlainText(),
                         source_origin="manual" if old.source != self.source.toPlainText() else old.source_origin,
                         speaker=self.speaker.text(), listener=self.listener.text(), **font_changes)
        try:
            self.project.update_bubble(region, expected=old)
        except Exception as exc:
            self.regions = self.project.bubbles(self.page_id)
            self.canvas.set_bubbles(self.regions)
            self.select_region(old.id)
            self.error(exc)
            return
        before = self.canvas.status(region.id)
        self.regions[index] = region
        self.canvas.refresh_states([region])
        self.update_translation_state(region)
        if region.source != old.source:
            self.source_label.setText("原文 · 手动" if region.source else "原文")
            if self.source_check_box.isVisible():
                self.source_check_box.hide()
                self.refresh_regions(region.id, reselect=False)
        if (old.translation, old.font_family, old.font_size, old.font_bold, old.gen_mode) != (
                region.translation, region.font_family, region.font_size, region.font_bold, region.gen_mode):
            self.canvas.set_bubbles(self.regions)
            self.canvas.select_bubble(region.id)
            self.show_lettering_fit(region)
        if self.canvas.status(region.id) != before:
            self.refresh_regions(region.id, reselect=False)
        else:
            self.region_list.update_region(region.id, source=region.source, translation=region.translation)
        if (old.speaker, old.listener) != (region.speaker, region.listener):
            self.update_fold_summaries(region)
        self.statusBar().showMessage("已自动保存")

    def choose_bundled_font(self, action):
        if action.data() and self.selected_id is not None:
            self.font_family.blockSignals(True)
            self.font_family.setCurrentFont(QFont(qt_family(action.data())))
            self.font_family.blockSignals(False)
            self.save_region(explicit_family=action.data())

    def change_emphasis(self, spans):
        region = self.emphasis_menu.region
        if not region or region.id != self.selected_id:
            return
        try:
            updated = (self.project.allow_model_emphasis(region) if spans is None
                       else self.project.set_manual_emphasis(region, spans))
        except (KeyError, ValueError) as exc:
            self.regions = self.project.bubbles(self.page_id)
            self.canvas.set_bubbles(self.regions)
            self.refresh_regions(region.id)
            self.error(exc)
            return
        index = next(i for i, bubble in enumerate(self.regions) if bubble.id == region.id)
        self.regions[index] = updated
        self.canvas.set_bubbles(self.regions)
        self.update_translation_state(updated)
        self.show_lettering_fit(updated)
        self.statusBar().showMessage("下次翻译将重新选择强调词" if spans is None else "已保存人工强调")

    def allow_auto_font(self):
        region = next((r for r in self.regions if r.id == self.selected_id), None)
        if region is None:
            return
        try:
            self.project.allow_model_lettering(region)
        except ValueError as exc:
            self.error(exc)
        self.regions = self.project.bubbles(self.page_id)
        self.refresh_regions(region.id)

    def update_translation_state(self, region):
        self.emphasis_menu.set_region(region)
        self.local_ink_action.setEnabled(bool(region and region.gen_mode == "generated"))
        state = {"empty": "", "machine": "机器草稿", "manual": "人工编辑", "confirmed": "已定稿"}
        details = [] if not region else [state[region.translation_state], region.translation_language]
        self.translation_label.setText(" · ".join(["译文", *filter(None, details)]))
        has_text = bool(region and region.translation.strip())
        self.confirm_action.setEnabled(has_text)
        self.confirm_button.setEnabled(region is not None)
        self.confirm_button.setText("已定稿 · 下一句" if region and region.translation_state == "confirmed"
                                    else "定稿 · 下一句")
        human = bool(region and region.translation_state in ("manual", "confirmed"))
        can_translate = bool(region and region.source.strip() and not human)
        self.retranslate_button.setEnabled(can_translate)
        self.retranslate_action.setEnabled(can_translate)
        self.retranslate_button.setText("重译这句" if has_text else "翻译这句")
        self.retranslate_button.setToolTip(
            "人工写的或已定稿的译文不会被重译；要重译请先清空译文。" if human
            else "按上次的翻译设置，只翻译这一句" if can_translate else "这句还没有原文")
        self.auto_font_action.setEnabled(bool(region and region.font_source == "manual"))
        has_advice = bool(region and self.project.get_translation_advice(region))
        self.advice_button.setEnabled(has_advice)
        self.advice_button.setToolTip("查看这句的模型回复，选择要采纳的字段。" if has_advice
                                     else "这句当前没有对应的角色与字体建议。")

    def show_translation_advice(self):
        from translation_advice_dialog import review_advice
        region = next((r for r in self.regions if r.id == self.selected_id), None)
        if not region:
            return
        try:
            advice = self.project.get_translation_advice(region)
            if not advice:
                return
            edited = review_advice(self, region, advice)
            if edited is None or edited == region:
                return
            self.project.apply_translation_advice(region, edited, advice)
        except Exception as exc:
            self.error(exc)
        finally:
            self.regions = self.project.bubbles(self.page_id)
            self.canvas.set_bubbles(self.regions)
            self.refresh_regions(region.id)

    def edit_notes(self):
        from translation_notes_dialog import edit_chapter_notes
        if edit_chapter_notes(self, self.project):
            self.statusBar().showMessage("本章资料已保存。")

    def confirm_translation(self):
        from translation_notes_dialog import language_combo, language_value
        from PySide6.QtWidgets import QDialog, QDialogButtonBox
        region = next((r for r in self.regions if r.id == self.selected_id), None)
        if not region or not region.translation.strip():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("确认译文")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("确认后，这句可作为同语言翻译的用词参考。"))
        language = language_combo(region.translation_language or "zh-Hans")
        layout.addWidget(language)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            try:
                self.project.set_translation(region, region.translation, "confirmed", language_value(language))
                self.regions = self.project.bubbles(self.page_id)
                self.refresh_regions(region.id)
            except ValueError as exc:
                self.error(exc)

    def open_selected_variants(self):
        bubble = next((b for b in self.regions if b.id == self.selected_id), None)
        if bubble and bubble.translation.strip():
            self.show_variants(bubble, self)

    def show_variants(self, bubble, parent):
        from variant_dialog import VariantDialog
        try:
            dialog = VariantDialog(parent, self.project, bubble, model_config=self.model_config)
            try:
                dialog.exec()
            finally:
                dialog.deleteLater()
        except (ValueError, KeyError) as exc:
            self.error(exc)
        self.show_page(self.pages_list.currentItem())
        self.select_region(bubble.id)

    def review_text_sizes(self):
        from size_review import SizeReviewDialog
        from variant_fit import scan_chapter
        if self.page_id is None:
            return
        def show(rows):
            dialog = SizeReviewDialog(self, rows, self.review_size_row)
            try:
                dialog.exec()
            finally:
                dialog.deleteLater()
        self.run_job("正在检查全章实际字号…", scan_chapter, show)

    def review_size_row(self, row, parent):
        from variant_fit import scan_page
        for i in range(self.pages_list.count()):
            item = self.pages_list.item(i)
            if item.data(USER_ROLE) != row.page_id:
                continue
            if self.pages_list.currentItem() == item:
                self.show_page(item)
            else:
                self.pages_list.setCurrentItem(item)
            bubble = next((b for b in self.regions if b.id == row.bubble_id and b.version_id == row.version_id), None)
            if bubble and bubble.translation.strip():
                self.select_region(bubble.id)
                self.show_variants(bubble, parent)
            with self.project.transaction():
                return scan_page(self.project, row.page_id, i + 1)
        return []

    def view_translation_history(self):
        from translation_dialog import show_history
        show_history(self, self.project.translation_runs())

    def fallback_ink(self):
        region = next((r for r in self.regions if r.id == self.selected_id), None)
        if region is None or region.gen_mode != "generated":
            return
        try:
            self.project.set_generated_lettering(region, None, model=region.gen_model, note="已手动切换为本地嵌字。")
        except (ValueError, KeyError) as exc:
            self.error(exc)
        self.regions = self.project.bubbles(self.page_id)
        self.canvas.set_bubbles(self.regions)
        self.refresh_regions(region.id)

    def review_roles(self):
        from role_changes import confirm_roles, pending_roles
        from role_dialog import RoleDialog

        self.finish_role_input()
        if self.page_id is None or not self.project.bubbles(self.page_id):
            self.statusBar().showMessage("请先圈选或识别本页的对白。")
            return
        try:
            dialog = RoleDialog(self.project, self.page_id, self, model_config=self.role_model_config)
            try:
                accepted = dialog.exec() == QDialog.DialogCode.Accepted
                self.role_model_config = dialog.model_config
                if not accepted:
                    return
                changed = confirm_roles(self.project, dialog.originals.values(), dialog.changes)
            finally:
                dialog.deleteLater()
            selected = self.selected_id
            self.regions = self.project.bubbles(self.page_id)
            self.canvas.set_bubbles(self.regions)
            self.refresh_regions(selected)
            ids = {b.id for b in changed}
            affected = [b for b in pending_roles(self.project, self.page_id) if b.id in ids]
            self.statusBar().showMessage(f"已更新 {len(changed)} 处角色，{len(affected)} 处可重译。")
            if affected:
                self.open_translation(affected)
        except Exception as exc:
            self.error(exc)

    def retry_role_translations(self):
        from role_changes import pending_roles
        self.finish_role_input()
        if self.page_id is None:
            return
        affected = pending_roles(self.project, self.page_id)
        if affected:
            self.open_translation(affected)
        else:
            self.statusBar().showMessage("本页没有因角色变更而等待重译的对白。")

    def translate_dialog(self):
        self.finish_role_input()
        self.open_translation(scope="chapter")

    def open_translation(self, affected=None, *, scope=None, quick=False):
        from generative_jobs import run_ink
        from translation_dialog import TranslationDialog
        from translation_jobs import run_translation
        from translation_provider import ModelConfig
        from workbuddy_exchange import collect_workbuddy_replies
        if self.page_id is None:
            self.statusBar().showMessage("请先导入漫画，并填写或识别原文。")
            return
        dialog = TranslationDialog(self, self.project, self.page_id, self.selected_id,
                                   self.model_config, self.image_config, affected=affected, scope=scope)
        if quick and dialog.compact:
            dialog.submit()             # one click: the remembered settings are complete
        if not dialog.result() and not dialog.exec():
            return
        started = monotonic()
        replies = None
        config = dialog.config
        plan = dialog.plan
        ink_targets, image_config = dialog.ink_targets, dialog.image_config
        if plan.targets and dialog.channel.currentData() == "workbuddy":
            replies = collect_workbuddy_replies(self, dialog.plan)
            if replies is None:
                return
            config = ModelConfig("", "WorkBuddy 桌面")
        elif plan.targets:
            self.model_config = config
        if image_config is not None:
            self.image_config = image_config
        selected = self.selected_id
        def perform(project, progress):
            record = None
            if plan.targets:
                record = run_translation(project, plan, config, progress, desktop_replies=replies, started=started)
            ink_result = None
            if ink_targets and (record is None or record["status"] == "success"):
                ink_result = run_ink(project, ink_targets, plan, image_config, progress)
            return record, ink_result

        def finished(result):
            record, ink_result = result
            self.show_page(self.pages_list.currentItem())
            self.select_region(selected)
            detail = ""
            if record:
                detail = (f'已保存 {record["completed_count"]}/{record["target_count"]} 处译文，'
                          f'自动排字 {record["lettered_count"]} 处，跳过翻译 {record["skipped_count"]} 处。')
            if record and record["manual_font_count"]:
                detail += f' 保留人工排字 {record["manual_font_count"]} 处。'
            if record and record["uncovered_font_count"]:
                detail += f' 所选字体缺字或不可用 {record["uncovered_font_count"]} 处，可打开建议校对。'
            if record and record.get("source_check_count"):
                detail += (f' 模型标出原文疑点 {record["source_check_count"]} 处，'
                           '可在「校对 → 下一处原文疑点」逐条确认。')
            if ink_result:
                detail += (f'生成字层 {ink_result["generated"]} 处，本地嵌字 {ink_result["local"]} 处，'
                           f'跳过 {ink_result["skipped"]} 处。')
            self.statusBar().showMessage(detail)
            if record and record["error"]:
                self.error(f'{detail}\n{record["error"]}')
            elif ink_result and ink_result["errors"]:
                self.error(detail + "\n" + "\n".join(ink_result["errors"]))
        message = "准备定向重译…" if affected is not None else ("准备生成式嵌字…" if image_config else "准备翻译…")
        self.run_job(message, perform, finished)

    def delete_region(self, *_args, confirm=True):
        region_id = self.selected_id
        if region_id is None:
            return
        if confirm and QMessageBox.question(self, "删除对白", "删除这个区域及其中的对白？\n（之后可按 Ctrl+Z 撤回）") \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            snapshot = self.project.delete_regions(self.page_id, [region_id])
            self.remember({"kind": "delete", "page": self.page_id, "snapshot": snapshot,
                           "label": "删除对白"})
            self.regions = [r for r in self.regions if r.id != region_id]
            self.canvas.set_bubbles(self.regions)
            self.refresh_regions(None)
            self.statusBar().showMessage("已删除这处对白。Ctrl+Z 可撤回。")
        except Exception as exc:
            self.error(exc)

    def populate_versions(self):
        self.versions_menu.clear()
        active = self.project.active_version(self.page_id)
        for number, version in enumerate(self.project.versions(self.page_id)):
            action = self.versions_menu.addAction("原图" if number == 0 else f"处理版 {number}")
            action.setCheckable(True)
            action.setChecked(active == version)
            action.triggered.connect(lambda _checked=False, v=version: self.switch_version(v))

    def switch_version(self, version):
        self.project.use_version(self.page_id, version)
        self.show_page(self.pages_list.currentItem())

    def prepare_image(self):
        from preprocess_dialog import prepare_page
        page_id = self.page_id
        try:
            image = QImage.fromData(self.project.image_bytes(page_id))
            prepared = prepare_page(self, image)
            if prepared is None:
                return
        except Exception as exc:
            self.error(exc)
            return
        def done(counts):
            self.show_page(self.pages_list.currentItem())
            copied, skipped = counts
            self.statusBar().showMessage(f"处理版已保存，沿用 {copied} 处对白。裁边涉及的 {skipped} 处保留在上一版本。")
        self.run_job("正在保存处理版…", lambda p, _: store_prepared_page(p, page_id, prepared), done)

    def start_ocr(self, selected):
        from ocr_engine import available_languages
        page_id = self.page_id
        region = next((r for r in self.regions if r.id == self.selected_id), None) if selected else None
        if page_id is None or (selected and region is None):
            return
        if selected and not missing_models():
            self.recognize_region_auto(page_id, region)
            return
        def choose(languages):
            if not languages:
                self.error("本机没有可用的 OCR 语言，请在 Windows 语言设置中安装所需语言的文字识别组件。")
                return
            tags = list(languages)
            labels = [f"{languages[tag]} ({tag})" for tag in tags]
            idx = tags.index(self.ocr_language) if self.ocr_language in tags else 0
            choice, ok = QInputDialog.getItem(self, "本地文字识别", "原文语言", labels, idx, False)
            if ok:
                self.ocr_language = tags[labels.index(choice)]
                self.recognize_page(page_id, region, self.ocr_language)
        self.run_job("正在读取本机 OCR 语言…", lambda _p, _: available_languages(), choose)

    def recognize_region_auto(self, page_id, region):
        """Read one region with the local models: PP-OCRv6 for any language, manga-ocr for Japanese."""
        from auto_dialogue import image_to_bgr, read_region, shared_finder
        def perform(project, _progress):
            return read_region(shared_finder(), image_to_bgr(project.image_bytes(page_id)), region.points)
        def done(candidate):
            if not candidate:
                self.statusBar().showMessage("选区内没有识别到文字，可调整轮廓后重试。")
                return
            text, ok = QInputDialog.getMultiLineText(
                self, "校对选区原文", f"确认后替换当前原文。\n当前原文：{region.source or '（空）'}", candidate)
            if ok and text.strip():
                self.persist_region(replace(region, source=text.strip(),
                                            source_origin="ocr" if text.strip() == candidate.strip() else "manual"))
        self.run_job("正在识别选区原文…", perform, done)

    def recognize_page(self, page_id, region, language):
        from ocr_engine import recognize
        from ocr_review import review_lines
        def perform(project, _progress):
            image = QImage.fromData(project.image_bytes(page_id))
            return image, recognize(image, language, region.points if region else None)
        def done(result):
            image, lines = result
            if not lines:
                self.statusBar().showMessage("未识别到文字，可检查语言或重画选区后重试。")
                return
            if region:
                candidate = "\n".join(line.text for line in lines)
                text, ok = QInputDialog.getMultiLineText(
                    self, "校对选区原文", f"确认后替换当前原文。\n当前原文：{region.source or '（空）'}", candidate)
                if ok and text.strip():
                    self.persist_region(replace(region, source=text.strip(),
                                                source_origin="ocr" if text.strip() == candidate.strip() else "manual"))
                return
            proposed = review_lines(self, image, lines, self.regions)
            if not proposed:
                return
            sources = {tuple(map(tuple, line.points)): line.text.strip() for line in lines}
            try:
                with self.project.transaction():
                    for points, text in proposed:
                        bubble = self.project.add_bubble(page_id, points)
                        origin = "ocr" if sources.get(tuple(map(tuple, points))) == text.strip() else "manual"
                        self.project.update_bubble(replace(bubble, source=text, source_origin=origin))
            except Exception as exc:
                self.error(exc)
                return
            self.show_page(self.pages_list.currentItem())
            self.select_region(bubble.id)
            self.statusBar().showMessage(f"已添加 {len(proposed)} 处原文。")
        self.run_job("正在本机识别原文…", perform, done)

    # ---------------------------------------------------------- automatic dialogue

    def find_dialogue(self, page_ids=None):
        """Find dialogue in the background; None means every page of the chapter."""
        if self.project is None:
            return
        missing = missing_models()
        if missing:
            self.error("缺少自动找对白所需的模型文件：\n" + "\n".join(str(path) for path in missing)
                       + "\n\n请把检测模型放在 models/ctd，PP-OCRv6 识别模型放在 models/ppocr。"
                       + "日文可另装 manga-ocr 到 models/mangaocr，识别更准。")
            return
        ids = [p.id for p in self.project.pages()] if page_ids is None else [i for i in page_ids if i is not None]
        if not ids:
            return
        if self.auto_job is not None:
            self.auto_pending.extend(i for i in ids if i not in self.auto_pending and i not in self.auto_job.page_ids)
            self.statusBar().showMessage("已加入自动找对白队列，当前批次完成后继续。")
            return
        self.auto_token += 1
        self.auto_found = 0
        job = AutoDialogueJob(self.auto_token, self.project.path, ids, self)
        self.auto_job = job
        job.pageFound.connect(self.store_found_dialogue)
        job.progressed.connect(self.show_auto_progress)
        job.completed.connect(self.finish_auto_dialogue)
        job.finished.connect(job.deleteLater)
        self.statusBar().show_progress(f"正在载入识别模型…　共 {len(ids)} 页", 0, len(ids))
        job.start()

    @staticmethod
    def replaceable(bubble):
        """A region exactly as automatic finding left it: machine-read source, nothing else added."""
        return (bubble.source_origin == "ocr" and not bubble.translation.strip()
                and bubble.erase_points is None and bubble.layout_points is None)

    def refind_dialogue(self, page_ids=None):
        """Find dialogue again, replacing the regions automatic finding left untouched."""
        if self.project is None or missing_models():
            self.find_dialogue(page_ids)
            return
        if self.auto_job is not None:
            self.statusBar().showMessage("自动找对白正在进行，完成后再重新找。")
            return
        ids = [p.id for p in self.project.pages()] if page_ids is None else [i for i in page_ids if i is not None]
        doomed = {page: [b.id for b in self.project.bubbles(page) if self.replaceable(b)]
                  for page in ids}
        count = sum(map(len, doomed.values()))
        scope = "本页" if page_ids is not None else "整章"
        if count and QMessageBox.question(
                self, f"重新找对白 · {scope}",
                f"将换掉{scope} {count} 处自动识别、尚未翻译的区域，用新结果重新找。\n"
                "已翻译、改过原文或画过擦除/排版区的对白都会保留。\n"
                "换完后可以按 Ctrl+Z 撤回。") != QMessageBox.StandardButton.Yes:
            return
        try:
            with self.project.transaction():
                snapshots = {page: self.project.delete_regions(page, regions)
                             for page, regions in doomed.items() if regions}
        except Exception as exc:
            self.error(exc)
            return
        for page, snapshot in snapshots.items():
            self.remember({"kind": "delete", "page": page, "snapshot": snapshot,
                           "label": f"重新找对白前的 {len(doomed[page])} 处旧区域"})
        if self.page_id in doomed:
            self.regions = self.project.bubbles(self.page_id)
            self.canvas.set_bubbles(self.regions)
            self.refresh_regions(None)
        self.find_dialogue(ids)

    def show_auto_progress(self, token, done, total):
        if token == self.auto_token and self.auto_job is not None:
            self.statusBar().show_progress(f"自动找对白　{done}/{total} 页　已找到 {self.auto_found} 处", done, total)

    def store_found_dialogue(self, token, page_id, version, found):
        if token != self.auto_token or self.auto_job is None or self.project is None:
            return
        try:
            if self.project.active_version(page_id) != version:
                return
            self.project.mark_scanned(page_id)
            existing = [polygon_box(b.points) for b in self.project.bubbles(page_id)]
            fresh = [item for item in found
                     if not any(box_overlap(polygon_box(item.points), box) > 0.4 for box in existing)]
            if not fresh:
                return
            added = []
            with self.project.transaction():
                for item in fresh:
                    bubble = self.project.add_bubble(page_id, item.points)
                    self.project.update_bubble(replace(bubble, source=item.text, source_origin="ocr"))
                    added.append(bubble.id)
            self.remember({"kind": "create", "page": page_id, "ids": added, "label": f"自动找对白（{len(added)} 处）"})
        except Exception:
            self.auto_job.failed_pages += 1
            return
        self.auto_found += len(fresh)
        self.refresh_page_regions(page_id)

    def refresh_page_regions(self, page_id):
        """Show newly stored regions on the open page without disturbing an edit in progress."""
        if self.project is None or page_id != self.page_id:
            return
        if self.canvas.is_busy():
            QTimer.singleShot(400, lambda: self.refresh_page_regions(page_id))
            return
        self.regions = self.project.bubbles(page_id)
        self.canvas.set_bubbles(self.regions)
        self.refresh_regions(self.selected_id, reselect=self.selected_id is None)

    def stop_auto_dialogue(self, wait=False):
        job = self.auto_job
        if job is None:
            return
        job.cancelled = True
        self.auto_pending = []
        if wait:
            job.wait(20000)
            self.finish_auto_dialogue(job.token)
        else:
            self.statusBar().show_progress("正在停止，当前页完成后结束…", job.done_pages, len(job.page_ids))

    def finish_auto_dialogue(self, token):
        job = self.auto_job
        if job is None or token != job.token:
            return
        self.auto_job = None
        self.statusBar().hide_progress()
        if job.error:
            self.statusBar().showMessage("自动找对白未完成")
            self.error(f"自动找对白未完成：{job.error}")
            return
        failed = f"，{job.failed_pages} 页读取失败" if job.failed_pages else ""
        if job.cancelled:
            self.statusBar().showMessage(
                f"已停止自动找对白：处理 {job.done_pages}/{len(job.page_ids)} 页，新增 {self.auto_found} 处{failed}。")
        else:
            self.statusBar().showMessage(
                f"自动找对白完成：{len(job.page_ids)} 页，新增 {self.auto_found} 处对白{failed}。"
                "标为「自动识别」的原文请顺手核对。")
        if self.auto_pending and self.project is not None:
            pending, self.auto_pending = self.auto_pending, []
            self.find_dialogue(pending)

    def import_paths(self, paths):
        self.import_pages(self.pages_from(paths))

    def import_pages(self, pages, after=None):
        """pages: (name, read) per page, in order; read() gives the picture's bytes. after: a page to follow."""
        def perform(project, progress):
            added = []
            with project.transaction():
                for i, (name, read) in enumerate(pages, 1):
                    progress(f"正在导入 {i}/{len(pages)}　{name}")
                    data = read()
                    if QImage.fromData(data).isNull():
                        raise ValueError(f"无法读取图片：{name}。本批导入已取消。")
                    added.append(project.add_page(name, data).id)
            return added
        def imported(added):
            if added and after is not None:
                ids = [p.id for p in self.project.pages() if p.id not in added]
                at = ids.index(after) + 1 if after in ids else len(ids)
                self.project.set_page_order(ids[:at] + added + ids[at:])
            self.reload_pages(added[0] if added else None)
            if added and self.auto_import_action.isChecked() and not missing_models():
                self.find_dialogue(added)
        self.run_job("正在导入图片…", perform, imported)

    def export_current(self):
        if self.page_id is None:
            return
        stem = Path(next(p.name for p in self.project.pages() if p.id == self.page_id)).stem
        name, fmt = QFileDialog.getSaveFileName(self, "导出当前页", stem + "-译文.png",
                                                "PNG 图片 (*.png);;JPEG 图片 (*.jpg *.jpeg)",
                                                options=QFileDialog.Option.DontConfirmOverwrite)
        if name:
            path = Path(name)
            if not path.suffix:
                path = path.with_suffix(".jpg" if fmt.startswith("JPEG") else ".png")
            self.start_export(path, self.page_id)

    def export_sound_effects(self):
        if self.page_id is None:
            return
        stem = Path(next(p.name for p in self.project.pages() if p.id == self.page_id)).stem
        name, _ = QFileDialog.getSaveFileName(self, "导出透明拟声词图层", stem + "-拟声词.png", "PNG 图片 (*.png)",
                                              options=QFileDialog.Option.DontConfirmOverwrite)
        if name:
            path = Path(name)
            self.start_export(path if path.suffix else path.with_suffix(".png"), self.page_id, effects_only=True)

    def export_book(self):
        if self.page_id is None:
            return
        name, _ = QFileDialog.getSaveFileName(self, "导出整章漫画包", self.project.path.stem + ".cbz",
                                              "漫画阅读包 (*.cbz)", options=QFileDialog.Option.DontConfirmOverwrite)
        if name:
            path = Path(name)
            self.start_export(path if path.suffix else path.with_suffix(".cbz"), None)

    def start_export(self, path, page_id, *, effects_only=False):
        # Confirm the real destination after supplying a missing extension.
        if path.exists():
            answer = QMessageBox.question(self, "替换导出文件", f"「{path.name}」已经存在，要替换它吗？",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        def perform(project, _progress):
            if page_id is None:
                export_chapter(project, path)
            elif effects_only:
                export_effect_layer(project, page_id, path)
            else:
                export_page(project, page_id, path)
            return path
        self.run_job("正在导出…", perform, lambda out: self.statusBar().showMessage(f"已导出到 {out}"))

    def run_job(self, message, operation, on_success):
        if self.job is not None:
            return
        job = FileJob(self.project.path, operation, self)
        self.job = job
        self.stack.setEnabled(False)
        self.menuBar().setEnabled(False)
        self.statusBar().showMessage(message)
        job.progress.connect(self.statusBar().showMessage)
        def finished():
            self.job = None
            self.stack.setEnabled(True)
            self.menuBar().setEnabled(True)
            try:
                if job.error:
                    self.statusBar().showMessage("操作未完成")
                    self.error(job.error)
                else:
                    on_success(job.result)
            except Exception as exc:
                self.error(exc)
            finally:
                job.deleteLater()
        job.finished.connect(finished)
        job.start()

    def closeEvent(self, event: QCloseEvent):
        self.stop_auto_dialogue(wait=True)
        if self.job is not None:
            self.statusBar().showMessage("文件操作进行中，完成后即可关闭。")
            event.ignore()
            return
        if hasattr(self, "flow_timer"):
            self.flow_timer.stop()
        self.pages_list.thumbnails.shutdown()
        if self.project:
            self.finish_role_input()
            self.project.close()
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("漫译工作台")
    app.setStyle("Fusion")
    register_fonts()
    app.setFont(QFont(qt_family("Noto Sans CJK SC"), 10))
    app.setStyleSheet(load_stylesheet(saved_theme()))
    window = Workbench()
    if len(sys.argv) == 2:
        window.open_path(Path(sys.argv[1]))
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
