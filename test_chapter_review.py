import os
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from chapter_review import ReviewDialog
from library_store import LibraryStore
from review_data import Rule, prior_suggestions, save_review, scan_review, settings
from storage import Project
from test_region_tools import png


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.shelf = self.folder / "shelf.sqlite3"
        self.p = Project.create(self.folder / "sample.comicproj")
        self.addCleanup(self.p.close)
        self.a, self.b = [self.line(n) for n in (1, 2)]
        self.rule = Rule("先生", "老师", True)

    def line(self, n):
        page = self.p.add_page(f"{n}.png", png()).id
        b = self.p.add_bubble(page, [(5, 5), (210, 5), (210, 220), (5, 220)])
        self.p.update_bubble(replace(b, source="先生", speaker="甲", listener="乙", translation="先生" if n == 1 else ""))
        return self.p.bubbles(page)[0]

    def review(self):
        return scan_review(self.p, lambda _: None, self.shelf)

    def test_checks_and_disclosure(self):
        self.p.save_translation_metadata({"glossary": [{"source": "先生", "target": "老师"}]})
        lines = self.review()[0]
        self.assertEqual(lines[self.b.id].issues, ((0, "漏译"),))
        self.assertIn("译名", lines[self.a.id].issues[0][1])
        with self.assertRaisesRegex(ValueError, "谜底"):
            save_review(self.p, self.a, "老师", self.rule, partner=self.b, other_text="老师", secret="老师")

    def test_reject_stale_linked_line_and_rollback(self):
        self.p.update_bubble(replace(self.b, translation="手改"))
        with self.assertRaisesRegex(ValueError, "变化"):
            save_review(self.p, self.a, "老师", self.rule, partner=self.b, other_text="第二句")
        self.assertEqual(self.p.bubbles(self.a.page_id), [self.a])
        self.assertEqual(settings(self.p), ({}, {}))

    def test_scoped_suggestions_and_undo(self):
        save_review(self.p, self.a, "老师", self.rule, partner=self.b, other_text="第二句")
        later = self.folder / "later.comicproj"
        Project.create(later).close()
        with closing(LibraryStore(self.shelf)) as shelf:
            shelf.add_chapters(shelf.create_book("书").id, [self.p.path, later])
        hints, _ = prior_suggestions(later, self.shelf)
        self.assertEqual(len(hints), 1)
        line = replace(self.review()[0][self.a.id], target="未修改")
        self.assertTrue(hints[0].matches(line))
        self.assertFalse(hints[0].matches(replace(line, listener="丙")))
        self.assertFalse(prior_suggestions(self.p.path, self.shelf)[0])
        copy = self.p.delete_regions(self.a.page_id, [self.a.id])
        self.assertEqual(settings(self.p), ({}, {}))
        self.p.restore_regions(self.a.page_id, copy)
        self.assertEqual(settings(self.p), ({self.a.id: (self.b.id, "")}, {self.a.id: self.rule}))

    def test_undo_page_with_review_link_at_either_end(self):
        save_review(self.p, self.a, "老师", self.rule, partner=self.b, other_text="揭晓", secret="揭晓")
        expected = ({self.a.id: (self.b.id, "揭晓")}, {self.a.id: self.rule})
        for line in (self.a, self.b):
            snapshot = self.p.delete_page(line.page_id)
            self.assertNotIn(line.id, self.review()[0])
            self.p.restore_page(snapshot)
            self.assertEqual(settings(self.p), expected)
            self.assertIn(line.id, self.review()[0])

    def test_undo_reveal_preserves_newer_anchor_edits(self):
        save_review(self.p, self.a, "老师", self.rule, partner=self.b, other_text="揭晓")
        snapshot = self.p.delete_regions(self.b.page_id, [self.b.id])
        anchor = self.p.bubbles(self.a.page_id)[0]
        save_review(self.p, anchor, "新译文", None)
        self.p.restore_regions(self.b.page_id, snapshot)
        self.assertEqual(settings(self.p), ({}, {}))
        self.assertEqual(self.p.bubbles(self.a.page_id)[0].translation, "新译文")
        self.assertEqual(self.p.bubbles(self.b.page_id)[0].translation, "揭晓")

    def test_pair_preview_and_save(self):
        dialog = ReviewDialog(self.p, *self.review())
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.current, self.b.id)
        dialog.partner.setCurrentIndex(1)
        dialog.secret.setText("老师")
        dialog.left.editor.setPlainText("那个人")
        dialog.right.editor.setPlainText("老师")
        dialog.save()
        self.assertTrue(dialog.saved)
        self.assertEqual(settings(self.p)[0], {self.b.id: (self.a.id, "老师")})
        self.assertEqual(self.p.bubbles(self.b.page_id)[0].translation, "那个人")
        self.assertEqual(self.p.bubbles(self.a.page_id)[0].translation, "老师")
        dialog.close()

    def test_hidden_partner_retained_when_page_version_changes(self):
        save_review(self.p, self.a, "老师", self.rule, partner=self.b, other_text="揭晓")
        self.p.add_version(self.b.page_id, png())
        dialog = ReviewDialog(self.p, *self.review())
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.hidden_link)
        dialog.right.editor.setPlainText("老师来了")
        dialog.save()
        self.assertTrue(dialog.saved)
        self.assertEqual(settings(self.p)[0], {self.a.id: (self.b.id, "")})

    def test_wording_insertion_is_an_unsaved_draft(self):
        from review_data import Suggestion
        lines, _, note = self.review()
        hint = Suggestion(self.rule, "第一章", "甲", "乙", "")
        dialog = ReviewDialog(self.p, lines, [hint], note)
        self.addCleanup(dialog.deleteLater)
        dialog.insert_wording()
        self.assertEqual(dialog.main.editor.toPlainText(), "老师")
        self.assertEqual(self.p.bubbles(self.b.page_id)[0].translation, "")
        dialog.save()
        self.assertEqual(self.p.bubbles(self.b.page_id)[0].translation, "老师")
        self.assertEqual(self.p.bubbles(self.a.page_id)[0].translation, "先生")
