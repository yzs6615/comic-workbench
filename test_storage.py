import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from storage import Project


def remove_v9_fields(db):
    """Rebuild the pre-v9 bubble schema before simulating an older project."""
    db.execute("DROP TABLE translation_variants")
    db.execute("DROP TRIGGER invalidate_generated_lettering")
    for name in ("gen_mode", "generated_ink", "gen_model", "gen_note"):
        db.execute(f"ALTER TABLE bubbles DROP COLUMN {name}")


class ProjectStorageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "第 1 话 #1.comicproj"
        self.project = Project.create(self.path)
        self.addCleanup(self.project.close)

    def test_portable_move_and_edit_round_trip(self):
        sample = self.path.with_name("1.png")
        sample.write_bytes(b"original page bytes")
        page = self.project.add_page(sample.name, sample.read_bytes())
        second_page = self.project.add_page("2.png", b"second page")
        sample.unlink()
        bubble = self.project.add_bubble(page.id, [(1.2, 2), (18, 4), (7, 17)])
        bubble.source = "Wait!"
        bubble.translation = "先等等！"
        bubble.speaker = "小林"
        bubble.listener = "王老师"
        bubble.font_family = "SimSun"
        bubble.font_size = 19
        self.project.update_bubble(bubble)
        self.project.close()
        moved = self.path.rename(self.path.with_name("改名.comicproj"))
        reopened = Project.open(moved)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.pages(), [page, second_page])
        self.assertEqual(reopened.bubbles(page.id), [bubble])
        self.assertEqual(reopened.bubbles(second_page.id), [])
        self.assertEqual(reopened.image_bytes(page.id), b"original page bytes")
        reopened.delete_bubble(bubble.id)
        self.assertEqual(reopened.bubbles(page.id), [])

    def test_atomic_batch_and_validation(self):
        with self.assertRaises(ValueError), self.project.transaction():
            self.project.add_page("ok.png", b"ok")
            self.project.add_page("invalid.png", b"")
        self.assertEqual(self.project.pages(), [])
        with self.project.transaction():
            first = self.project.add_page("keep.png", b"ok")
            with self.assertRaises(ValueError), self.project.transaction():
                self.project.add_page("discard.png", b"ok")
                self.project.add_bubble(first.id, [(0, 0)] * 3)
        self.assertEqual(self.project.pages(), [first])

    def test_sound_effects_are_independent_ordered_and_guarded(self):
        page = self.project.add_page("panel", b"art").id
        first = self.project.add_sound_effect(page, -2.5, 12, 90, 40, text="咔哒")
        second = self.project.add_sound_effect(page, 5, 20, 60, 20, text="CLACK", color="#FE423B")
        other = Project.open(self.path)
        self.addCleanup(other.close)
        edited = other.update_sound_effect(first, replace(first, visible=False, text="咔"))
        self.assertEqual(self.project.sound_effects(page), [edited, second])
        self.assertEqual(self.project.bubbles(page), [])
        self.assertEqual(other.image_bytes(page), b"art")
        with self.assertRaisesRegex(ValueError, "已经变化"):
            self.project.update_sound_effect(first, replace(first, x=8))
        with self.assertRaisesRegex(ValueError, "已经变化"):
            self.project.delete_sound_effect(first)
        with self.assertRaises(ValueError):
            self.project.update_sound_effect(second, replace(second, id=first.id))
        other.add_version(page, b"edited art")
        self.assertEqual(self.project.sound_effects(page), [])
        with self.assertRaisesRegex(ValueError, "已经变化"):
            self.project.add_sound_effect(page, 1, 2, 20, 20, expected_version=0)
        with self.assertRaisesRegex(ValueError, "已经变化"):
            self.project.delete_sound_effect(second)
        other.use_version(page, 0)
        self.project.delete_sound_effect(edited)
        self.assertEqual(other.sound_effects(page), [second])

    def test_sound_effect_geometry_and_style_validation(self):
        page = self.project.add_page("panel", b"art").id
        for invalid in ({"x": float("nan")}, {"width": 0}, {"height": -1}, {"font_family": " "},
                        {"font_size": True}, {"font_size": -1}, {"color": "#12zz89"}, {"visible": "true"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.project.add_sound_effect(page, **({"x": 0, "y": 0, "width": 10, "height": 10} | invalid))
        self.assertEqual(self.project.sound_effects(page), [])

    def test_source_check_holds_only_for_the_text_it_was_about(self):
        page = self.project.add_page("panel", b"art").id
        row = self.project.add_bubble(page, [(1, 1), (8, 1), (8, 8)])
        row = replace(row, source="大丈天です", source_origin="ocr")
        self.project.update_bubble(row)
        check = {"quote": "大丈天", "fix": "大丈夫", "reason": "不成词"}
        for bad in ({"quote": "不在原文", "fix": "x", "reason": ""}, {"quote": "大丈天", "fix": "大丈天", "reason": ""}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.project.set_source_check(row, bad)
        with self.assertRaises(ValueError):
            self.project.set_source_check(replace(row, source="别的"), check)
        self.project.set_source_check(row, check)
        self.assertEqual(self.project.source_check(row), check)
        self.assertEqual(self.project.source_check_places(), [(page, row.id)])
        # The translation changing leaves the doubt about the source in place.
        row = self.project.set_translation(row, "没事的", "machine", "zh-Hans")
        self.assertEqual(self.project.source_check(row), check)
        self.project.set_source_check(row, None)
        self.assertIsNone(self.project.source_check(row))
        self.project.set_source_check(row, check)
        self.project.update_bubble(replace(row, source="大丈夫です", source_origin="manual"))
        fixed = self.project.bubbles(page)[0]
        self.assertIsNone(self.project.source_check(fixed))
        self.assertEqual(self.project.source_check_places(), [])
        self.project.close()
        reopened = Project.open(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.source_check_places(), [])

    def test_version_eleven_project_gains_source_checks(self):
        page = self.project.add_page("panel", b"art").id
        row = self.project.add_bubble(page, [(1, 1), (8, 1), (8, 8)])
        self.project.close()
        with sqlite3.connect(self.path) as legacy:
            legacy.execute("DROP TRIGGER drop_source_check")
            legacy.execute("DROP TABLE source_checks")
            legacy.execute("PRAGMA user_version=11")
        legacy.close()
        reopened = Project.open(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.bubbles(page), [row])
        self.assertEqual(reopened.source_check_places(), [])

    def test_version_six_migration_preserves_dialogue(self):
        page = self.project.add_page("panel", b"art").id
        row = self.project.add_bubble(page, [(1, 1), (8, 1), (8, 8)])
        row = self.project.set_translation(row, "咚咚", "manual", "")
        row = self.project.set_manual_emphasis(row, ((0, 1),))
        self.project.close()
        with sqlite3.connect(self.path) as legacy:
            remove_v9_fields(legacy)
            legacy.execute("DROP TABLE hidden_sound_effect_layers")
            legacy.execute("DROP TABLE sound_effects")
            legacy.execute("PRAGMA user_version=6")
        legacy.close()
        reopened = Project.open(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.bubbles(page), [row])
        self.assertEqual(reopened.sound_effects(page), [])
        effect = reopened.add_sound_effect(page, 2, 3, 30, 30, text="嗒")
        self.assertEqual(reopened.sound_effects(page), [effect])

    def test_version_seven_visibility_preserves_individual_states_after_reopen(self):
        page = self.project.add_page("panel", b"art").id
        first = self.project.add_sound_effect(page, 2, 3, 30, 30, text="嗒")
        hidden = self.project.add_sound_effect(page, 2, 3, 30, 30, text="沙", visible=False)
        self.project.close()
        with sqlite3.connect(self.path) as legacy:
            remove_v9_fields(legacy)
            legacy.execute("DROP TABLE hidden_sound_effect_layers")
            legacy.execute("PRAGMA user_version=7")
        legacy.close()
        reopened = Project.open(self.path)
        try:
            self.assertTrue(reopened.sound_effect_layer_visible(page))
            reopened.set_sound_effect_layer_visible(page, False, expected_version=0)
        finally:
            reopened.close()
        current = Project.open(self.path)
        self.addCleanup(current.close)
        self.assertFalse(current.sound_effect_layer_visible(page))
        current.set_sound_effect_layer_visible(page, True)
        self.assertEqual(current.sound_effects(page), [first, hidden])
        self.assertTrue(current.sound_effect_layer_visible(page))
        current.add_version(page, b"new")
        with self.assertRaisesRegex(ValueError, "已经变化"):
            current.set_sound_effect_layer_visible(page, False, expected_version=0)

    def test_reject_unrelated_file_and_existing_destination_without_changes(self):
        target = self.path.with_name("other.sqlite")
        with sqlite3.connect(target) as db:
            db.execute("CREATE TABLE unrelated(id INTEGER)")
        db.close()
        contents = target.read_bytes()
        with self.assertRaises(FileExistsError):
            Project.create(target)
        with self.assertRaises(ValueError):
            Project.open(target)
        self.assertEqual(target.read_bytes(), contents)
        absent = self.path.with_name("absent.sqlite")
        with self.assertRaises(FileNotFoundError):
            Project.open(absent)
        self.assertFalse(absent.exists())

    def test_page_ownership_and_invalid_polygon(self):
        page = self.project.add_page("one.jpg", b"one")
        other = self.project.add_page("two.jpg", b"two")
        bubble = self.project.add_bubble(page.id, [(0, 0), (4, 0), (1, 3)])
        bubble.page_id = other.id
        with self.assertRaises(KeyError):
            self.project.update_bubble(bubble)
        with self.assertRaises(sqlite3.IntegrityError):
            self.project.add_bubble(-1, bubble.points)
        with self.assertRaises(ValueError):
            self.project.add_bubble(page.id, [(0, 0), (10, 0), (4, float("nan"))])
        self.assertEqual(len(self.project.bubbles(page.id)), 1)


if __name__ == "__main__":
    unittest.main()
