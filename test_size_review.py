import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from app import Workbench
from size_review import SizeReviewDialog
from storage import Project
from variant_dialog import VariantDialog


class SizeReviewWorkflowTest(unittest.TestCase):
    def test_chapter_index_opens_the_correct_bubble_then_removes_resolved_item(self):
        app = QApplication.instance() or QApplication([])
        fixture = Path(__file__).parent / "tests" / "fixtures" / "ocr-dialogue.png"
        with tempfile.TemporaryDirectory() as raw:
            project = Project.create(Path(raw) / "test.comicproj")
            project.add_page("01.png", fixture.read_bytes())
            second = project.add_page("02.png", fixture.read_bytes())
            bubble = project.add_bubble(second.id, [(10, 10), (220, 10), (220, 100), (10, 100)])
            full = "Please stop! " * 10
            project.update_bubble(replace(bubble, translation=full, font_size=36))
            window = Workbench()
            errors, checked = [], []
            window.error = errors.append
            try:
                window.use_project(project)
                def choose(dialog):
                    dialog.short.setPlainText("Stop!")
                    dialog.refresh()
                    checked.append((window.page_id, window.selected_id, dialog.full.toPlainText(),
                                    dialog.short_metrics.text(), project.bubbles(second.id)[0].translation))
                    dialog.adopt_preview()
                    return dialog.result()
                def review(dialog):
                    checked.append(dialog.table.rowCount())
                    dialog.compare()
                    checked.append(dialog.table.rowCount())
                    return 0
                with patch.object(VariantDialog, "exec", choose), patch.object(SizeReviewDialog, "exec", review):
                    window.size_review_action.trigger()
                    until = time.monotonic() + 12
                    while window.job and time.monotonic() < until:
                        app.processEvents()
                        time.sleep(.01)
                self.assertIsNone(window.job)
                self.assertEqual(errors, [])
                self.assertEqual(checked, [1, (second.id, bubble.id, full, "36 px · 1 行", full), 0])
                active = project.bubbles(second.id)[0]
                self.assertEqual(active.translation, "Stop!")
                self.assertEqual(project.translation_variants(active).full, full)
            finally:
                window.close()
