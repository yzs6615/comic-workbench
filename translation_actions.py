"""Translation, selective retranslation and lettering review actions in the editor."""
from time import perf_counter

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout


class TranslationActions:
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
            if item.data(Qt.ItemDataRole.UserRole) != row.page_id:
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
        started = perf_counter()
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
            elif record and record["status"] == "success" and scope == "chapter" and affected is None:
                self.continue_workflow("check")
        message = "准备定向重译…" if affected is not None else ("准备生成式嵌字…" if image_config else "准备翻译…")
        self.run_job(message, perform, finished)
