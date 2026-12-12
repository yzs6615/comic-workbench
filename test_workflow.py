import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from app import Workbench
from test_flow_tools import chapter, FakeSettings
from workflow import next_task


class GuidedChapterTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project, self.pages, self.ids = chapter(Path(tmp.name))
        for setting in [patch("app.QSettings", FakeSettings), patch("app.remember_recent_project")]:
            setting.start()
            self.addCleanup(setting.stop)
        FakeSettings.store = {}
        self.w = Workbench()
        self.addCleanup(self.w.close)
        self.w.use_project(self.project)
        self.w.show()
        self.app.processEvents()

    def test_tasks_and_blank_source(self):
        n = self.project.progress()
        self.assertEqual(next_task(n).action, "scan")
        self.assertEqual(next_task(n, models=False).action, "windows")
        self.assertEqual(next_task(n, running=True).action, "stop")
        self.project.mark_scanned(self.pages[2])
        self.w.update_flow()
        self.assertEqual(self.w.guide.action, "translate")
        with patch.object(self.w, "translate_dialog") as translate:
            self.w.guide.main.click()
            translate.assert_called_once()
        self.w.go_to_line(self.pages[1], self.ids[2])
        self.w.source.clear()
        self.w.go_to_page(self.pages[0])
        self.w.update_flow()
        self.assertEqual(self.w.guide.action, "source")
        self.w.guide.main.click()
        self.assertEqual(self.w.selected_id, self.ids[2])

    def test_opt_in_and_automatic_review(self):
        w = self.w
        self.project.mark_scanned(self.pages[2])
        with patch.object(w, "translate_dialog") as translate:
            w.continue_workflow("translate")
            self.app.processEvents()
            translate.assert_not_called()
            w.home.chain.setChecked(True)
            self.assertTrue(w.auto_import_action.isChecked())
            w.continue_workflow("translate")
            self.app.processEvents()
            translate.assert_called_once()
        w.go_to_line(self.pages[1], self.ids[2])
        w.translation.setPlainText("确定")
        with patch.object(w, "review_chapter") as check:
            w.continue_workflow("check")
            self.app.processEvents()
            check.assert_called_once()
        w.update_flow()
        self.assertEqual(w.guide.action, "review")
        w.guide.main.click()
        w.update_flow()
        self.assertEqual(w.guide.action, "confirm")
        w.guide.main.click()
        w.update_flow()
        self.assertEqual(w.guide.action, "export")
        with patch.object(w, "choose_export") as export:
            w.guide.main.click()
            export.assert_called_once()

    def test_project_switch_and_cancel_suppress_continuation(self):
        w = self.w
        self.project.mark_scanned(self.pages[2])
        w.guide.chain.setChecked(True)
        with patch.object(w, "translate_dialog") as translate:
            w.continue_workflow("translate")
            w.auto_import_action.setChecked(False)
            self.assertFalse(w.home.chain.isChecked())
            self.app.processEvents()
            w.guide.chain.setChecked(True)
            w.continue_workflow("translate")
            w.show_home()
            self.app.processEvents()
            translate.assert_not_called()

    def test_narrow_tools_can_reopen(self):
        w = self.w
        w.resize(960, 650)
        self.app.processEvents()
        self.assertTrue(w.more_tools.isVisible())
        for _ in range(2):
            w.fill_more_tools()
            self.assertIn(w.process_button.menu().menuAction(), w.more_tools.menu().actions())
        w.resize(1440, 860)
        self.app.processEvents()
        self.assertTrue(w.sound_effects_button.isVisible())

    def test_review_dialog_confirms_and_hands_off_to_export(self):
        from chapter_review import ReviewDialog
        from review_data import scan_review
        data = scan_review(self.project, lambda _: None, self.project.path.parent / "empty.db")
        dlg = ReviewDialog(self.project, *data, self.w)
        dlg.load(self.ids[0])
        self.assertIn("定稿", dlg.save_button.text())
        dlg.save()
        self.assertEqual(self.project.bubbles(self.pages[0])[0].translation_state, "confirmed")
        dlg.request_export()
        self.assertTrue(dlg.export_requested)
        dlg.deleteLater()

    def test_output_status_invalidated_on_edit(self):
        w = self.w
        self.project.mark_scanned(self.pages[2])
        w.go_to_line(self.pages[1], self.ids[2])
        w.translation.setPlainText("确定")
        w.go_to_line(self.pages[0], self.ids[0])
        w.confirm_and_next()
        w.last_output = self.project.path.parent
        w.output_revision = self.project.edit_revision()
        w.update_flow()
        self.assertEqual(w.guide.action, "open")
        self.assertEqual(w.export_button.state, "done")
        w.translation.setPlainText("修改后")
        w.update_flow()
        self.assertEqual(w.guide.action, "export")
