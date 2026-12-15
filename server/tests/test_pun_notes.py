"""A pun the model had to rework comes back with a note on it, kept beside that exact translation."""
import json
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import storage
from storage import Project
from translation_context import build_requests
from translation_jobs import plan_translation, run_translation
from translation_provider import PUN_NOTE_LIMIT, READER_NOTE_LIMIT, ModelConfig, decode_model_reply

ADVICE = {"speaker": "", "listener": "",
          "lettering": {"tone": "土味", "style": "display", "weight": "normal", "size_percent": 100,
                        "family": "Noto Sans CJK SC", "font_reason": "T恤印字。"}}
READER = "日语“干物”既指鱼干，也指不打扮、窝在家的人。"
NOTE = "原文字面是“鱼的干燥肌护理”，笑点是鱼晒干了皮当然干巴巴；中文借“咸鱼”既指鱼干又指懒人。"


def reply(rows):
    return json.dumps({"translations": [{**ADVICE, **row} for row in rows]}, ensure_ascii=False)


class DecodeTest(unittest.TestCase):
    def test_a_note_comes_back_with_its_translation_and_only_where_given(self):
        result = decode_model_reply(reply([{"id": 1, "pun_note": f"  {NOTE} ", "text": "咸鱼也要做保湿"},
                                           {"id": 2, "text": "唉，总之明天是周日"},
                                           {"id": 3, "pun_note": "   ", "text": "哔……"}]), [1, 2, 3])
        self.assertEqual(result.details[1]["pun_note"], NOTE)
        self.assertNotIn("pun_note", result.details[2])
        self.assertNotIn("pun_note", result.details[3])

    def test_a_rambling_note_is_cut_short(self):
        result = decode_model_reply(reply([{"id": 1, "pun_note": "长" * 1000, "text": "咸鱼也要做保湿"}]), [1])
        self.assertEqual(len(result.details[1]["pun_note"]), PUN_NOTE_LIMIT)

    def test_a_note_for_readers_comes_back_short(self):
        result = decode_model_reply(reply([{"id": 1, "pun_note": NOTE, "reader_note": f" {READER} ",
                                            "text": "咸鱼也要做保湿"},
                                           {"id": 2, "reader_note": "长" * 500, "text": "哔……"}]), [1, 2])
        self.assertEqual(result.details[1]["reader_note"], READER)
        self.assertEqual(len(result.details[2]["reader_note"]), READER_NOTE_LIMIT)

    def test_the_model_is_asked_to_explain_the_joke_first_and_make_it_land(self):
        project = _Chapter()
        system = build_requests(project, {}, [1], "quick", "zh-Hans")[0].messages[0]["content"]
        self.assertIn("先写 pun_note 再写 text", system)
        self.assertIn("看不懂的硬译", system)
        self.assertIn("reader_note", system)
        self.assertIn("印在画框外给读者看的译注", system)


class _Chapter:
    def pages(self):
        from types import SimpleNamespace
        return [SimpleNamespace(id=1)]

    def bubbles(self, page_id):
        from types import SimpleNamespace
        return [SimpleNamespace(id=1, source="お魚のお肌カサカサスキンケア", speaker="", listener="", source_origin="manual",
                                translation="", translation_state="empty", translation_language="", points=None)]


class StorageTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "chapter.comicproj"
        self.project = Project.create(self.path)
        self.addCleanup(self.project.close)
        page = self.project.add_page("1.png", b"fixture").id
        bubble = self.project.add_bubble(page, [(0, 0), (10, 0), (0, 10)])
        self.project.update_bubble(replace(bubble, source="お魚のお肌カサカサスキンケア"))
        self.bubble = self.project.set_translation(self.fresh(), "咸鱼也要做保湿", "machine", "zh-Hans")

    def fresh(self):
        page = self.project.pages()[0]
        return self.project.bubbles(page.id)[0]

    def test_a_note_belongs_to_the_translation_it_explains(self):
        self.assertIsNone(self.project.translation_note(self.bubble), "no note table yet: simply no note")
        self.project.set_translation_note(self.bubble, NOTE)
        self.assertEqual(self.project.translation_note(self.fresh()), NOTE)
        edited = self.project.set_translation(self.fresh(), "鱼干的保湿课", "manual", "zh-Hans")
        self.assertIsNone(self.project.translation_note(edited), "rewritten by hand: the note no longer fits")

    def test_the_note_for_readers_is_kept_beside_it(self):
        self.project.set_translation_note(self.bubble, NOTE, READER)
        self.assertEqual(self.project.translation_notes(self.fresh()), {"note": NOTE, "reader": READER})
        self.project.set_translation_note(self.fresh(), None, READER)   # only the reader's note: it is both
        self.assertEqual(self.project.translation_notes(self.fresh()), {"note": READER, "reader": READER})

    def test_a_note_table_from_before_reader_notes_takes_one(self):
        self.project._connection.execute("""CREATE TABLE translation_notes (
            bubble_id INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE,
            translation TEXT NOT NULL, note TEXT NOT NULL CHECK(note<>''))""")
        self.project._connection.execute("INSERT INTO translation_notes VALUES (?,?,?)",
                                         (self.bubble.id, self.bubble.translation, NOTE))
        self.assertEqual(self.project.translation_notes(self.fresh()), {"note": NOTE, "reader": ""})
        self.project.set_translation_note(self.fresh(), NOTE, READER)
        self.assertEqual(self.project.translation_notes(self.fresh())["reader"], READER)

    def test_none_clears_the_note(self):
        self.project.set_translation_note(self.bubble, NOTE)
        self.project.set_translation_note(self.fresh(), None)
        self.assertIsNone(self.project.translation_note(self.fresh()))

    def test_a_file_with_notes_still_opens_and_keeps_its_version(self):
        self.project.set_translation_note(self.bubble, NOTE)
        self.project.close()
        connection = sqlite3.connect(self.path)
        try:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], storage.SCHEMA_VERSION)
        finally:
            connection.close()
        again = Project.open(self.path, readonly=True)
        try:
            self.assertEqual(again.translation_note(again.bubbles(again.pages()[0].id)[0]), NOTE)
        finally:
            again.close()
        self.project = Project.open(self.path)
        self.addCleanup(self.project.close)


class RunTest(unittest.TestCase):
    def test_a_translation_run_keeps_the_models_note(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Project.create(Path(folder) / "chapter.comicproj")
            try:
                page = project.add_page("1.png", b"fixture").id
                bubble = project.add_bubble(page, [(0, 0), (10, 0), (0, 10)])
                project.update_bubble(replace(bubble, source="お魚のお肌カサカサスキンケア"))
                plan = plan_translation(project, "chapter", page, None, "quick", "简体中文")
                answer = decode_model_reply(reply([{"id": bubble.id, "pun_note": NOTE, "reader_note": READER,
                                                    "text": "咸鱼也要做保湿"}]),
                                            [bubble.id], language="简体中文")
                with patch("translation_jobs.complete", return_value=answer):
                    run_translation(project, plan, ModelConfig("http://127.0.0.1:9/v1", "m"), lambda text: None)
                saved = project.bubbles(page)[0]
                self.assertEqual(saved.translation, "咸鱼也要做保湿")
                self.assertEqual(project.translation_notes(saved), {"note": NOTE, "reader": READER})
            finally:
                project.close()


if __name__ == "__main__":
    unittest.main()
