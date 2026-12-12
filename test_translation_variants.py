import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QRect
from PySide6.QtGui import QImage
from page_edits import store_prepared_page
from preprocessing import PreparedPage
from region_groups import merge_regions
from storage import Project, SCHEMA_VERSION
from test_generated_storage import sample_png


class TranslationVariantsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name, "variant.comicproj")
        self.p = Project.create(self.path)
        self.addCleanup(lambda: self.p.close())
        self.page = self.p.add_page("1.png", b"picture").id
        bubble = self.p.add_bubble(self.page, [(0, 0), (20, 0), (20, 30)])
        self.full = self.p.set_translation(bubble, "主任，请您在这里签上名字。", "confirmed", "zh-Hans")
        self.full = self.p.set_manual_emphasis(self.full, ((0, 2),))

    def test_preview_save_selection_and_restored_full_state(self):
        pair = self.p.translation_variants(self.full)
        saved = self.p.save_short_variant(self.full, "主任，请您签名。", manual=False, expected=pair)
        self.assertEqual(self.p.bubbles(self.page), [self.full])
        self.assertEqual(saved.short_emphasis, ((0, 2),))
        short = self.p.adopt_variant(self.full, "short", expected=saved)
        self.assertEqual((short.translation, short.translation_state), ("主任，请您签名。", "manual"))
        pair = self.p.translation_variants(short)
        other = self.p.save_short_variant(short, "主任，劳您签字。", manual=True, expected=pair)
        self.assertEqual(self.p.bubbles(self.page)[0].translation, "主任，请您签名。")
        self.assertTrue(other.short_manual)
        short = self.p.adopt_variant(short, "short", expected=other)
        self.assertEqual(short.translation, "主任，劳您签字。")
        self.p.close()
        self.p = Project.open(self.path)
        full = self.p.adopt_variant(short, "full", expected=self.p.translation_variants(short))
        self.assertEqual(full, self.full)
        with self.assertRaisesRegex(ValueError, "人工"):
            self.p.save_short_variant(full, "签名。", manual=False, expected=self.p.translation_variants(full))

    def test_source_edits_and_retranslation_preserve_manual_draft_and_invalidate_machine_draft(self):
        auto = self.p.save_short_variant(self.full, "主任，签名。", manual=False, expected=self.p.translation_variants(self.full))
        changed = replace(self.full, speaker="测试")
        self.p.update_bubble(changed)
        self.assertEqual(self.p.translation_variants(changed).short, "")
        with self.assertRaises(ValueError):
            self.p.adopt_variant(self.full, "short", expected=auto)
        self.p.save_short_variant(changed, "主任，签名。", manual=True, expected=self.p.translation_variants(changed))
        changed = replace(changed, translation="主任，烦请在这里签个名字。")
        self.p.update_bubble(changed)
        pair = self.p.translation_variants(changed)
        self.assertEqual((pair.full, pair.short, pair.short_stale), (changed.translation, "主任，签名。", True))

    def test_main_editor_changes_active_short_and_stale_pending_candidate_is_rejected(self):
        initial = self.p.translation_variants(self.full)
        pair = self.p.save_short_variant(self.full, "请您签字。", manual=False, expected=initial)
        second = Project.open(self.path)
        self.addCleanup(second.close)
        with self.assertRaisesRegex(ValueError, "已发生变化"):
            second.save_short_variant(self.full, "签字。", manual=True, expected=initial)
        short = self.p.adopt_variant(self.full, "short", expected=pair)
        edited = replace(short, translation="主任，请签字。")
        self.p.update_bubble(edited)
        pair = self.p.translation_variants(edited)
        self.assertTrue(pair.short_manual)
        self.assertEqual((pair.short, pair.full), (edited.translation, self.full.translation))
        restored = self.p.adopt_variant(edited, "full", expected=pair)
        self.assertEqual((restored.translation, restored.emphasis), (self.full.translation, self.full.emphasis))

    def test_legacy_project_migrates_without_modifying_current_text(self):
        self.p.close()
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TABLE translation_variants")
            db.execute("pragma user_version=9")
        db.close()
        self.p = Project.open(self.path)
        self.assertEqual(self.p._connection.execute("pragma user_version").fetchone()[0], SCHEMA_VERSION)
        bubble, = self.p.bubbles(self.page)
        self.assertEqual(bubble, self.full)
        self.assertEqual(self.p.translation_variants(bubble).active, "full")

    def test_manual_pending_short_is_safe_from_another_editor(self):
        saved = self.p.save_short_variant(self.full, "主任，签名。", manual=False, expected=self.p.translation_variants(self.full))
        short = self.p.adopt_variant(self.full, "short", expected=saved)
        self.p.save_short_variant(short, "主任，劳您签名。", manual=True, expected=self.p.translation_variants(short))
        with self.assertRaisesRegex(ValueError, "人工精简稿"):
            self.p.update_bubble(replace(short, translation="签吧。"), expected=short)
        self.assertEqual(self.p.bubbles(self.page), [short])
        self.assertEqual(self.p.translation_variants(short).short, "主任，劳您签名。")
        with self.assertRaisesRegex(ValueError, "已"):
            self.p.update_bubble(replace(self.full, translation="签！"), expected=self.full)

    def test_merge_joins_both_alternatives_and_retains_manual_short(self):
        right = self.p.add_bubble(self.page, [(20, 0), (40, 0), (20, 30)])
        right = self.p.set_translation(right, "这个地方也请填一下。", "manual", "zh-Hans")
        self.p.save_short_variant(right, "这儿也请填。", manual=True, expected=self.p.translation_variants(right))
        merge_regions(self.p, self.full, right.id)
        combined, = self.p.bubbles(self.page)
        result = self.p.translation_variants(combined)
        self.assertEqual(result.full, self.full.translation + "\n" + right.translation)
        self.assertEqual(result.short, self.full.translation + "\n这儿也请填。")
        self.assertTrue(result.short_manual)

    def test_generated_ink_invalidates_only_on_adoption_and_new_page_gets_both_texts(self):
        generated = self.p.set_generated_lettering(self.full, sample_png(QImage.Format.Format_ARGB32), model="fixture")
        saved = self.p.save_short_variant(generated, "主任，签名。", manual=True,
                                          expected=self.p.translation_variants(generated))
        self.assertEqual(self.p.bubbles(self.page)[0].gen_mode, "generated")
        short = self.p.adopt_variant(generated, "short", expected=saved)
        self.assertEqual((short.gen_mode, short.generated_ink), ("local", None))
        image = QImage(50, 50, QImage.Format.Format_RGB32)
        image.fill(0xFFFFFFFF)
        store_prepared_page(self.p, self.page, PreparedPage(image, QRect(0, 0, 50, 50), 1))
        copied, = self.p.bubbles(self.page)
        self.assertEqual(self.p.translation_variants(copied), self.p.translation_variants(short))
        with self.assertRaisesRegex(ValueError, "已"):
            self.p.adopt_variant(short, "full", expected=self.p.translation_variants(short))
