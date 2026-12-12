import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QRect
from PySide6.QtGui import QImage

from page_edits import store_prepared_page
from preprocessing import PreparedPage
from region_groups import merge_regions, split_region
from storage import APPLICATION_ID, Project


ADVICE = {"speaker": "A", "listener": "B",
          "lettering": {"tone": "兴奋", "style": "display", "weight": "bold", "size_percent": 125}}
MODEL_ADVICE = {**ADVICE, "lettering": {**ADVICE["lettering"], "family": "Smiley Sans",
                                      "font_reason": "A 对好友大声招呼，用略带倾斜的粗字。"}}


class TranslationStorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "chapter.comicproj"
        self.project = Project.create(self.path)
        self.addCleanup(self.project.close)
        self.page_id = self.project.add_page("1", b"original").id
        self.bubble = self.project.add_bubble(self.page_id, [(0, 0), (40, 0), (40, 30), (0, 30)])
        self.bubble.source, self.bubble.speaker, self.bubble.listener = "Boss!", "A", "B"
        self.project.update_bubble(self.bubble)

    def test_metadata_direction_and_history_after_reopen(self):
        value = dict(
            synopsis="漫画简介", chapter_summary="A 在假扮 B 的下属", reference_language="简体中文",
            characters=[{"name": "A", "voice": "爱开玩笑"}],
            relationships=[
                {"speaker": "A", "listener": "B", "relationship": "好友", "address": "老大"},
                {"speaker": "B", "listener": "A", "relationship": "好友", "address": "小林"}],
            glossary=[{"source": "The Gate", "target": "门关"}])
        self.project.save_translation_metadata(value)
        with self.assertRaises(ValueError):
            self.project.save_translation_metadata(dict(value, characters=[{"name": "", "voice": "formal"}]))
        self.assertEqual(self.project.translation_metadata(), value)
        self.project.record_translation_run({"tier": "quick", "status": "failed", "input_tokens": None,
                                             "api_key": "fake-test-key", "messages": ["test"]})
        self.project.record_translation_run({"tier": "fine", "status": "success", "input_tokens": 19})
        reopened = Project.open(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.translation_metadata(), value)
        self.assertEqual(reopened.translation_runs(), [
            {"tier": "fine", "status": "success", "input_tokens": 19},
            {"tier": "quick", "status": "failed", "input_tokens": None}])

    def test_human_edits_override_machine_and_protect_confirmed(self):
        machine = self.project.set_translation(self.bubble, "头儿！", "machine", "简体中文")
        # OCR correction and typography do not change the provenance of the translation.
        edited = replace(machine, font_size=18, source="Hey boss!")
        self.project.update_bubble(edited)
        self.assertEqual(edited.translation_state, "machine")
        manual = replace(edited, translation="老大！")
        self.project.update_bubble(manual)
        self.assertEqual((manual.translation_state, manual.translation_language), ("manual", "简体中文"))
        with self.assertRaises(ValueError):
            self.project.set_translation(manual, "上司！", "machine", "简体中文")
        confirmed = self.project.set_translation(manual, manual.translation, "confirmed", "简体中文")
        with self.assertRaises(ValueError):
            self.project.set_translation(confirmed, "上司！", "machine", "简体中文")
        self.project.update_bubble(replace(confirmed, translation=""))
        cleared, = self.project.bubbles(self.page_id)
        self.assertEqual((cleared.translation_state, cleared.translation_language), ("empty", ""))

    def test_advice_round_trip_and_review_do_not_overwrite_existing_choices(self):
        self.project.update_bubble(replace(self.bubble, speaker="", font_size=20))
        blank, = self.project.bubbles(self.page_id)
        translated = self.project.set_translation(blank, "头儿！", "machine", "简体中文")
        self.project.set_translation_advice(translated, ADVICE)
        reopened = Project.open(self.path)
        self.addCleanup(reopened.close)
        current, = reopened.bubbles(self.page_id)
        self.assertEqual((current.speaker, current.font_size, current.font_bold), ("", 20, False))
        advice = reopened.get_translation_advice(current)
        self.assertEqual(advice, {**ADVICE, "base_font_size": 20})
        accepted = replace(current, speaker="A", font_size=25, font_bold=True)
        reopened.apply_translation_advice(current, accepted, advice)
        self.assertEqual(reopened.get_translation_advice(accepted), advice)
        with self.assertRaises(ValueError):
            reopened.apply_translation_advice(current, accepted, advice)
        confirmed = reopened.set_translation(accepted, accepted.translation, "confirmed", "简体中文")
        self.assertTrue(confirmed.font_bold)
        self.assertEqual(reopened.get_translation_advice(confirmed), advice)
        corrected = replace(confirmed, speaker="C")
        reopened.update_bubble(corrected)
        self.assertIsNone(reopened.get_translation_advice(corrected))

    def test_changed_context_clears_advice_and_rollbacks_restore_it(self):
        saved = self.project.set_translation(self.bubble, "头儿！", "machine", "简体中文")
        self.project.set_translation_advice(saved, ADVICE)
        for fields in ({"source": "Boss?"}, {"translation": "老大！"}, {"listener": "C"}):
            with self.subTest(fields=fields), self.assertRaisesRegex(RuntimeError, "undo"):
                with self.project.transaction():
                    edited = replace(saved, **fields)
                    self.project.update_bubble(edited)
                    self.assertIsNone(self.project.get_translation_advice(edited))
                    with self.assertRaises(ValueError):
                        self.project.set_translation_advice(saved, ADVICE)
                    raise RuntimeError("undo")
        changed = self.project.set_translation(saved, saved.translation, "machine", "粤语")
        self.assertIsNone(self.project.get_translation_advice(changed))

    def test_model_font_round_trip_and_retranslation_use_original_baseline(self):
        saved = self.project.set_translation(self.bubble, "头儿！", "machine", "简体中文")
        self.project.set_translation_advice(saved, MODEL_ADVICE)
        styled = self.project.apply_model_lettering(saved, "Smiley Sans", True, 30)
        self.assertEqual((styled.font_source, styled.font_base_size), ("model", 24))
        reopened = Project.open(self.path)
        self.addCleanup(reopened.close)
        current, = reopened.bubbles(self.page_id)
        self.assertEqual(reopened.get_translation_advice(current), {**MODEL_ADVICE, "base_font_size": 24})
        reopened.update_bubble(replace(current, source="Hi, boss!"))
        current, = reopened.bubbles(self.page_id)
        self.assertIsNone(reopened.get_translation_advice(current))
        newer = reopened.set_translation(current, "嘿，老大！", "machine", "简体中文")
        reopened.set_translation_advice(newer, MODEL_ADVICE)
        self.assertEqual(reopened.get_translation_advice(newer)["base_font_size"], 24)
        again = reopened.apply_model_lettering(newer, "Smiley Sans", True, 30)
        self.assertEqual((again.font_size, again.font_base_size), (30, 24))
        with self.assertRaisesRegex(ValueError, "已经变化"):
            reopened.apply_model_lettering(styled, "LXGW WenKai", False, 24)

    def test_explicit_manual_font_and_style_edit_are_protected(self):
        saved = self.project.set_translation(self.bubble, "头儿！", "machine", "简体中文")
        for fields in ({"font_source": "manual"}, {"font_size": 25}, {"font_bold": True},
                       {"font_family": "Smiley Sans"}):
            with self.subTest(fields=fields), self.assertRaisesRegex(RuntimeError, "rollback"):
                with self.project.transaction():
                    manual = replace(saved, **fields)
                    self.project.update_bubble(manual)
                    self.assertEqual(manual.font_source, "manual")
                    self.assertIsNone(manual.font_base_size)
                    updated = self.project.set_translation(manual, "老大！", "machine", "简体中文")
                    self.project.set_translation_advice(updated, MODEL_ADVICE)
                    self.assertEqual(self.project.apply_model_lettering(updated, "LXGW WenKai", True, 30), updated)
                    self.assertEqual(self.project.bubbles(self.page_id), [updated])
                    raise RuntimeError("rollback")

    def test_allow_next_model_font_keeps_current_appearance_and_checks_snapshot(self):
        original = self.project.set_translation(self.bubble, "头儿！", "machine", "简体中文")
        manual = replace(original, font_family="LXGW WenKai", font_size=20, font_bold=True)
        self.project.update_bubble(manual)
        self.project.set_translation_advice(manual, MODEL_ADVICE)
        other = Project.open(self.path)
        self.addCleanup(other.close)
        with self.assertRaisesRegex(ValueError, "已经变化"):
            other.allow_model_lettering(original)
        released = other.allow_model_lettering(manual)
        self.assertEqual(released, replace(manual, font_source="default"))
        self.assertEqual(self.project.bubbles(self.page_id), [released])
        self.assertEqual(other.allow_model_lettering(released), released)
        self.assertEqual(other.get_translation_advice(released), {**MODEL_ADVICE, "base_font_size": 20})
        applied = other.apply_model_lettering(released, "Smiley Sans", False, 25)
        self.assertEqual((applied.font_source, applied.font_base_size, applied.font_size), ("model", 20, 25))
        self.assertEqual(other.allow_model_lettering(applied), applied)
        self.project.add_version(self.page_id, b"new")
        with self.assertRaisesRegex(ValueError, "已经变化"):
            other.allow_model_lettering(applied)

    def test_upscaling_model_lettering_scales_the_baseline(self):
        saved = self.project.set_translation(self.bubble, "头儿！", "machine", "简体中文")
        self.project.set_translation_advice(saved, MODEL_ADVICE)
        self.project.apply_model_lettering(saved, "Smiley Sans", True, 30)
        image = QImage(82, 62, QImage.Format.Format_RGB32)
        image.fill(0xffffffff)
        store_prepared_page(self.project, self.page_id, PreparedPage(image, QRect(0, 0, 41, 31), 2))
        copied, = self.project.bubbles(self.page_id)
        self.assertEqual((copied.font_size, copied.font_base_size, copied.font_source), (60, 48, "model"))
        self.assertEqual(self.project.get_translation_advice(copied), {**MODEL_ADVICE, "base_font_size": 48})

    def test_cropped_copy_scales_advice_baseline_and_keeps_approved_bold(self):
        saved = self.project.set_translation(self.bubble, "头儿！", "machine", "简体中文")
        self.project.set_translation_advice(saved, ADVICE)
        self.project.update_bubble(replace(saved, font_size=30, font_bold=True))
        image = QImage(82, 62, QImage.Format.Format_RGB32)
        image.fill(0xffffffff)
        store_prepared_page(self.project, self.page_id, PreparedPage(image, QRect(0, 0, 41, 31), 2))
        copied, = self.project.bubbles(self.page_id)
        self.assertEqual((copied.font_size, copied.font_bold), (60, True))
        self.assertEqual(self.project.get_translation_advice(copied), {**ADVICE, "base_font_size": 48})

    def test_second_connection_edit_role_or_translation_and_switch_version_reject_stale_machine(self):
        other = Project.open(self.path)
        self.addCleanup(other.close)
        for change in ({"listener": "C"}, {"speaker": "C"}, {"source": "Captain!"},
                       {"translation": "我自己译的"}):
            edited = replace(self.bubble, **change)
            other.update_bubble(edited)
            with self.assertRaises(ValueError):
                self.project.set_translation(self.bubble, "上司！", "machine", "简体中文")
            other.update_bubble(self.bubble)
        other.add_version(self.page_id, b"new")
        with self.assertRaises(ValueError):
            self.project.set_translation(self.bubble, "上司！", "machine", "简体中文")
        other.use_version(self.page_id, 0)
        self.assertEqual(self.project.bubbles(self.page_id), [self.bubble])

    def test_copy_split_and_merge_preserve_protected_state(self):
        approved = self.project.set_translation(self.bubble, "伙计！", "confirmed", "简体中文")
        image = QImage(41, 31, QImage.Format.Format_RGB32)
        image.fill(0xffffffff)
        store_prepared_page(self.project, self.page_id, PreparedPage(image, QRect(0, 0, 41, 31), 1))
        copied, = self.project.bubbles(self.page_id)
        self.assertNotEqual(copied.id, approved.id)
        self.assertEqual((copied.translation_state, copied.translation_language), ("confirmed", "简体中文"))
        split_region(self.project, copied, [[(0, 0), (20, 0), (20, 30), (0, 30)],
                                           [(20, 0), (40, 0), (40, 30), (20, 30)]])
        first, second = self.project.bubbles(self.page_id)
        self.assertEqual((first.translation_state, second.translation_state), ("confirmed", "empty"))
        second = self.project.set_translation(second, "Buddy.", "machine", "English")
        with self.assertRaises(ValueError):
            merge_regions(self.project, first, second.id)
        self.project.set_translation(second, "朋友。", "machine", "简体中文")
        merge_regions(self.project, first, second.id)
        merged, = self.project.bubbles(self.page_id)
        self.assertEqual((merged.translation_state, merged.translation_language), ("manual", "简体中文"))
        self.assertEqual(merged.translation, "伙计！\n朋友。")

    def test_old_versions_preserve_existing_and_inactive_translations(self):
        for version in [1, 2, 3, 4, 5]:
            with self.subTest(version=version):
                path = self.path.with_name(f"legacy{version}.comicproj")
                db = sqlite3.connect(path)
                db.executescript(f"""
                    PRAGMA application_id={APPLICATION_ID};
                    PRAGMA user_version={version};
                    CREATE TABLE pages(id INTEGER PRIMARY KEY, name TEXT, image BLOB);
                    CREATE TABLE bubbles(id INTEGER PRIMARY KEY, page_id INTEGER, points TEXT,
                        source TEXT, translation TEXT, speaker TEXT, listener TEXT, font_family TEXT, font_size INTEGER);
                    INSERT INTO pages VALUES(1,'p.png',x'1234');
                    INSERT INTO bubbles VALUES(1,1,'[[0,0],[5,0],[0,5]]','Hi','小林！','A','B','Arial',24);
                    INSERT INTO bubbles VALUES(3,1,'[[0,0],[5,0],[0,5]]','Hi',char(10,12288),'A','B','Arial',24);
                """)
                if version >= 2:
                    Project(path, db)._add_versions_and_regions()
                    db.execute("INSERT INTO page_versions(page_id,image) VALUES(1,x'56')")
                    db.execute("UPDATE pages SET active_version=1")
                    db.execute("""INSERT INTO bubbles(id,page_id,points,source,translation,speaker,listener,
                               font_family,font_size,version_id) VALUES(2,1,'[[0,0],[5,0],[0,5]]','Hi','','A','B','Arial',24,1)""")
                if version >= 3:
                    Project(path, db)._add_translation_tables()
                if version >= 4:
                    Project(path, db)._add_advice_table()
                    db.execute("INSERT INTO translation_advice VALUES(1,'A','B','平静','dialogue','normal',100,24)")
                if version == 5:
                    Project(path, db)._add_model_lettering()
                db.commit()
                db.close()
                project = Project.open(path)
                try:
                    if version >= 2:
                        blank, = project.bubbles(1)
                        self.assertEqual(blank.translation_state, "empty")
                        project.use_version(1, 0)
                    old, whitespace = project.bubbles(1)
                    if version >= 4:
                        advice = project.get_translation_advice(old)
                        self.assertEqual((advice["lettering"], advice["base_font_size"]),
                                         ({"tone": "平静", "style": "dialogue", "weight": "normal", "size_percent": 100}, 24))
                    else:
                        self.assertIsNone(project.get_translation_advice(old))
                    self.assertEqual(old.font_source, "manual")
                    self.assertEqual((old.emphasis, old.emphasis_source), ((), "default"))
                    self.assertFalse(old.font_bold)
                    self.assertEqual((old.translation, old.translation_state, old.translation_language),
                                     ("小林！", "manual", ""))
                    self.assertEqual(whitespace.translation_state, "empty")
                    self.assertEqual(project.image_bytes(1), bytes.fromhex("1234"))
                    self.assertEqual(project.translation_metadata()["relationships"], [])
                finally:
                    project.close()

    def test_manual_emphasis_survives_text_edits_that_keep_the_word(self):
        line = self.project.set_translation(self.bubble, "听见了吗？", "machine", "简体中文")
        manual = self.project.set_manual_emphasis(line, ((0, 2),))
        with self.assertRaisesRegex(ValueError, "已经变化"):
            self.project.set_manual_emphasis(line, ())
        edited = replace(manual, translation="你听见了吗？")
        self.project.update_bubble(edited)
        self.assertEqual(edited.emphasis, ((1, 3),))
        edited.translation = "你看见了吗？"
        self.project.update_bubble(edited)
        self.assertEqual((edited.emphasis, edited.emphasis_source), ((), "manual"))
        reopened = Project.open(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.bubbles(self.page_id), [edited])
        released = reopened.allow_model_emphasis(edited)
        self.assertEqual((released.emphasis, released.emphasis_source), ((), "default"))

    def test_edit_does_not_transfer_emphasis_to_ambiguous_repeat_or_partial_grapheme(self):
        for old, new, span in [("等等。", "等。", (0, 1)), ("等等。", "等。", (1, 2)), ("cafe", "cafe\u0301", (3, 4))]:
            with self.subTest(text=old, span=span), self.assertRaisesRegex(RuntimeError, "rollback"):
                with self.project.transaction():
                    saved = self.project.set_translation(self.bubble, old, "machine", "test")
                    manual = self.project.set_manual_emphasis(saved, (span,))
                    changed = self.project.set_translation(manual, new, "manual", "test")
                    self.assertEqual((changed.emphasis, changed.emphasis_source), ((), "manual"))
                    raise RuntimeError("rollback")

    def test_copied_split_and_merged_emphasis_preserves_each_word(self):
        first = self.project.set_translation(self.bubble, "先开灯", "machine", "简体中文")
        first = self.project.set_manual_emphasis(first, ((1, 3),))
        image = QImage(41, 31, QImage.Format.Format_RGB32)
        image.fill(0xffffffff)
        store_prepared_page(self.project, self.page_id, PreparedPage(image, QRect(0, 0, 41, 31), 1))
        copied, = self.project.bubbles(self.page_id)
        self.assertEqual((copied.emphasis, copied.emphasis_source), (first.emphasis, "manual"))
        with self.assertRaisesRegex(ValueError, "已经变化"):
            self.project.allow_model_emphasis(first)
        split_region(self.project, copied, [[(0, 0), (20, 0), (20, 30), (0, 30)],
                                           [(20, 0), (40, 0), (40, 30), (20, 30)]])
        kept, other = self.project.bubbles(self.page_id)
        self.assertEqual((kept.emphasis, other.emphasis), (first.emphasis, ()))
        other = self.project.set_translation(other, "再喊人", "machine", "简体中文")
        self.project.apply_model_emphasis(other, ((1, 3),))
        merge_regions(self.project, kept, other.id)
        merged, = self.project.bubbles(self.page_id)
        self.assertEqual((merged.translation, merged.emphasis, merged.emphasis_source),
                         ("先开灯\n再喊人", ((1, 3), (5, 7)), "manual"))
