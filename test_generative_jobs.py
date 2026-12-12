import json
import os
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from exports import export_page
from gen_provider import ImageConfig, ImageConfigurationError, ImageRefusal
from generative_jobs import plan_ink, png_bytes, run_ink
from storage import Project
from translation_jobs import plan_translation


class GenerativeJobsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "chapter.comicproj"
        self.project = Project.create(self.path)
        self.addCleanup(lambda: self.project.close())
        self.source = QImage(270, 375, QImage.Format.Format_RGB32)
        self.source.fill(QColor("#ca9178"))
        self.original = png_bytes(self.source)
        self.page = self.project.add_page("1.png", self.original).id
        self.config = ImageConfig("http://localhost", "image-test")
        self.plan = None

    def line(self, text, index, lang="en-US", state="confirmed"):
        y = 5 + index * 60
        points = [(10, y), (260, y), (260, y + 50), (10, y + 50)]
        b = self.project.add_bubble(self.page, points)
        self.project.update_bubble(replace(b, source="Source", speaker="Mia", listener="Jo"))
        actual = self.project.bubbles(self.page)[-1]
        return self.project.set_translation(actual, text, state, lang)

    def targets(self, redo=False):
        self.plan = plan_translation(self.project, "page", self.page, None, "fine", "en-US", redo)
        return plan_ink(self.project, "page", self.page, None, self.plan, redo)

    def test_account_failure_falls_back_without_sending_remaining_requests(self):
        self.line("First.", 0)
        self.line("Second.", 1)
        targets = self.targets()
        send = Mock(side_effect=ImageConfigurationError("HTTP 429"))
        with patch("generative_jobs.available_languages", return_value={"en-US": "English"}):
            result = run_ink(self.project, targets, self.plan, self.config, lambda _: None, generate=send)
        self.assertEqual(result["local"], 2)
        send.assert_called_once()

    def test_fourth_tier_translates_foreign_machine_text_and_respects_confirmed_foreign_text(self):
        ready = self.line("Ready.", 0)
        machine = self.line("Un.", 1, lang="fr", state="machine")
        self.line("Deux.", 2, lang="fr")
        plan = plan_translation(self.project, "page", self.page, None, "fine", "en-US", replace_other_languages=True)
        self.assertEqual(set(plan.targets), {machine.id})
        self.assertEqual([b.id for b in plan_ink(self.project, "page", self.page, None, plan)], [ready.id, machine.id])

    def test_mixed_page_reopens_with_correct_fallbacks_and_retries_only_local(self):
        words = ("First.", "Denied.", "Blank.", "Spelling.", "Last.")
        for i, word in enumerate(words):
            self.line(word, i)
        sent = []
        def generate(config, prompt, reference):
            word = json.loads(prompt.split("\n", 1)[1])["text"]
            sent.append(word)
            self.assertEqual(config, self.config)
            plate = QImage.fromData(reference)
            self.assertEqual(plate.pixelColor(0, 0), QColor("white"))
            self.assertLess(plate.height(), self.source.height())
            if word == "Denied.":
                raise ImageRefusal("拒绝样例")
            if word == "Blank.":
                plate.fill(QColor("white"))
                return png_bytes(plate)
            return reference
        # The native OCR boundary is the only mocked verification step. Transport,
        # masking, image decoding, string comparison, saving and export all run.
        def words_result(_image, _lang):
            return [SimpleNamespace(text="Wrong." if sent[-1] == "Spelling." else sent[-1])]
        with patch("generative_jobs.available_languages", return_value={"en-US": "English"}), \
             patch("generative_jobs.recognize", side_effect=words_result):
            report = run_ink(self.project, self.targets(), self.plan, self.config, lambda _: None, generate=generate)
        self.assertEqual(sent, list(words))
        self.assertEqual([report[k] for k in ("generated", "local", "skipped")], [2, 3, 0])
        self.project.close()
        self.project = Project.open(self.path)
        rows = self.project.bubbles(self.page)
        self.assertEqual(self.project.image_bytes(self.page), self.original)
        self.assertEqual([r.translation for r in rows], list(words))
        self.assertTrue(all(r.translation_state == "confirmed" for r in rows))
        self.assertEqual([r.gen_mode for r in rows], ["generated", "local", "local", "local", "generated"])
        self.assertIn("拒绝", rows[1].gen_note)
        self.assertIn("不一致", rows[3].gen_note)
        self.assertEqual([r.translation for r in self.targets()], list(words[1:4]))
        self.assertEqual([r.translation for r in self.targets(redo=True)], list(words))
        output = self.path.with_suffix(".png")
        export_page(self.project, self.page, output)
        image = QImage(str(output))
        for x, y in ((0, 0), (100, 57), (5, 171), (267, 180), (175, 330)):
            self.assertEqual(image.pixelColor(x, y), self.source.pixelColor(x, y))

    def test_edit_during_generation_wins_and_unsupported_language_spends_no_request(self):
        first = self.line("My text.", 0)
        second = self.line("Second.", 1)
        self.line("Bonjour.", 2, lang="fr")
        targets = self.targets()
        self.assertEqual([r.id for r in targets], [first.id, second.id])
        other = Project.open(self.path)
        self.addCleanup(other.close)
        def edit(config, prompt, reference):
            other.set_translation(first, "My revision.", "manual", "en-US")
            return reference
        with patch("generative_jobs.available_languages", side_effect=[{"en-US": "English"}, {}]):
            result = run_ink(self.project, targets, self.plan, self.config, lambda _: None,
                             generate=edit, verify=lambda *_: None)
        self.assertEqual([result[k] for k in ("generated", "local", "skipped")], [0, 1, 1])
        changed, unsupported, foreign = self.project.bubbles(self.page)
        self.assertEqual((changed.gen_mode, changed.translation), ("", "My revision."))
        self.assertEqual((unsupported.gen_mode, foreign.gen_mode), ("local", ""))
        self.assertIn("识别", unsupported.gen_note)
        self.assertEqual(self.project.image_bytes(self.page), self.original)
