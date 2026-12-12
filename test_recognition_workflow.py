import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QRect
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog

from app import Workbench
from ocr_engine import available_languages
from ocr_review import prepare_candidates
from preprocessing import PreparedPage
from storage import Project


class RecognitionWorkflowTests(unittest.TestCase):
    def test_recognition_correction_retry_and_switch_image_version(self):
        if sys.platform != "win32" or not any(tag.startswith("en") for tag in available_languages()):
            self.skipTest("需要 Windows 英文 OCR 语言包")
        app = QApplication.instance() or QApplication([])
        fixture = Path(__file__).parent / "tests" / "fixtures" / "ocr-dialogue.png"
        with tempfile.TemporaryDirectory() as folder:
            window = Workbench()
            errors = []
            window.error = errors.append
            try:
                project = Project.create(Path(folder) / "stage2.comicproj")
                page = project.add_page("sample.png", fixture.read_bytes())
                window.use_project(project)
                window.show()
                app.processEvents()

                def wait():
                    end = time.monotonic() + 20
                    while window.job is not None and time.monotonic() < end:
                        QTest.qWait(15)
                    self.assertIsNone(window.job)
                    self.assertFalse(errors, errors)

                def choose(_parent, _title, _prompt, choices, *_):
                    return next(x for x in choices if "(en" in x), True

                def review(_parent, _image, lines, existing):
                    return [(c.points, c.text) for c in prepare_candidates(lines, existing)
                            if c.checked and c.text == "Wait for me!"]

                with patch.object(QInputDialog, "getItem", choose), patch("ocr_review.review_lines", review):
                    window.start_ocr(False)
                    wait()
                    first, = project.bubbles(page.id)
                    self.assertEqual((first.source, first.source_origin), ("Wait for me!", "ocr"))
                    window.source.setPlainText("Wait for us!")
                    window.translation.setPlainText("等等我们！")
                    window.start_ocr(False)
                    wait()
                    edited, = project.bubbles(page.id)
                    self.assertEqual((edited.source, edited.source_origin), ("Wait for us!", "manual"))
                    with patch.object(QInputDialog, "getMultiLineText", return_value=("", False)):
                        window.start_ocr(True)
                        wait()
                    self.assertEqual(project.bubbles(page.id), [edited])
                image = QImage(str(fixture))
                crop = QRect(20, 20, 600, 250)
                with patch("preprocess_dialog.prepare_page", return_value=PreparedPage(image.copy(crop), crop, 1)):
                    window.prepare_image()
                    wait()
                derived, = project.bubbles(page.id)
                self.assertEqual(derived.translation, "等等我们！")
                self.assertAlmostEqual(derived.points[0][0], edited.points[0][0] - 20)
                window.switch_version(0)
                self.assertEqual(project.bubbles(page.id), [edited])
            finally:
                window.close()
