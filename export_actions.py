"""Destination selection and background delivery for the active project."""
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QMessageBox

from exports import export_chapter, export_effect_layer, export_folder, export_page, export_pages


class ExportActions:
    # -- export into the folder beside the project

    def export_all(self):
        if self.project is None or self.page_id is None:
            return
        self.export_to(export_folder(self.project.path), ".png")

    def choose_export(self):
        from export_dialog import ExportDialog
        if self.project is None or self.page_id is None:
            return
        dialog = ExportDialog(self.project, self)
        if dialog.exec():
            self.export_to(dialog.target, dialog.extension, epub_direction=dialog.direction.currentData())
        dialog.deleteLater()

    def export_to(self, target, extension, *, epub_direction="auto"):
        from export_dialog import PAGE_FORMATS
        if extension not in PAGE_FORMATS and target.exists():
            if QMessageBox.question(self, "替换导出文件", f"「{target.name}」已经存在，要替换它吗？",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return

        started_revision = self.project.edit_revision()

        def perform(project, progress):
            if extension in PAGE_FORMATS:
                written = export_pages(project, target, progress, extension=extension)
                folder = written[0].parent
                return folder, f"已导出 {len(written)} 页到「{folder.name}」。"
            target.parent.mkdir(parents=True, exist_ok=True)
            export_chapter(project, target, progress, epub_direction=epub_direction)
            return target.parent, f"已导出到「{target.parent.name}」：{target.name}"

        def done(result):
            folder, message = result
            self.last_output = folder
            self.output_revision = started_revision
            self.statusBar().showMessage(message)
            self.statusBar().offer("打开文件夹", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))))
            self.schedule_flow()
        self.run_job("正在导出整章…", perform, done)

    def export_book_here(self):
        if self.project is None or self.page_id is None:
            return
        folder = export_folder(self.project.path)
        self.export_to(folder / f"{self.project.path.stem}.cbz", ".cbz")

    def open_export_folder(self):
        if self.project is None:
            return
        folder = self.last_output or export_folder(self.project.path)
        if not folder.is_dir():
            self.statusBar().showMessage(f"还没有导出过。导出后会放在工程旁的「{folder.name}」文件夹。")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def export_current(self):
        if self.page_id is None:
            return
        stem = Path(next(p.name for p in self.project.pages() if p.id == self.page_id)).stem
        name, fmt = QFileDialog.getSaveFileName(self, "导出当前页", stem + "-译文.png",
                                                "PNG 图片 (*.png);;JPEG 图片 (*.jpg *.jpeg);;WebP 图片 (*.webp);;分层 PSD (*.psd)",
                                                options=QFileDialog.Option.DontConfirmOverwrite)
        if name:
            path = Path(name)
            if not path.suffix:
                path = path.with_suffix(fmt.split("(*", 1)[1].split()[0].rstrip(")") if "(*" in fmt else ".png")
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
