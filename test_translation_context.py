import json
import unittest
from types import SimpleNamespace

from translation_context import build_requests


def line(identifier, source, speaker="", listener="", translation="", state="empty", language="", origin="manual"):
    return SimpleNamespace(id=identifier, source=source, speaker=speaker, listener=listener, source_origin=origin,
                           translation=translation, translation_state=state, translation_language=language)


class Chapter:
    def __init__(self, pages):
        self._pages = pages

    def pages(self):
        return [SimpleNamespace(id=page) for page in self._pages]

    def bubbles(self, page_id):
        return self._pages[page_id]


def payload(request):
    return json.loads(request.messages[1]["content"])


class TranslationContextTests(unittest.TestCase):
    def setUp(self):
        self.project = Chapter({
            50: [line(7, "Take the red key.", "Chief", "Kai")],
            22: [
                line(62, "Anyone home?", "Ren", "Kai"),
                line(59, "Look at this.", "Ren", "Kai", "你看。", "confirmed", "zh-Hans"),
                line(41, "Sure thing, boss.", "Kai", "Ren"),
                line(99, "Sure thing, boss.", "Kai", "Chief"),
                line(2, "That's odd.", "Chief", "Kai"),
            ],
            40: [line(18, "The red key was a joke all along.", "Ren", "Kai")],
        })
        self.meta = {
            "synopsis": "A comedy about a locksmith apprentice.",
            "chapter_summary": "Ren's prank goes wrong when the chief returns.",
            "relationships": [
                {"speaker": "Kai", "listener": "Ren", "relationship": "childhood friends", "address": "老大"},
                {"speaker": "Ren", "listener": "Kai", "relationship": "teasing", "address": "小凯"},
                {"speaker": "Kai", "listener": "Chief", "relationship": "new apprentice to supervisor",
                 "address": "领班"},
            ],
            "characters": [{"name": "Chief", "voice": "formal"}, {"name": "Ren", "voice": "playful"},
                           {"name": "Mother", "voice": "quiet"}],
            "glossary": [{"source": "BOSS", "target": "老大"}, {"source": "red key", "target": "红钥匙"}],
            "reference_language": "zh-Hans",
        }

    def test_machine_read_lines_are_marked_for_the_model_to_check(self):
        self.project._pages[22][2] = line(41, "大丈天です", "Kai", "Ren", origin="ocr")
        for tier in ("quick", "standard", "fine"):
            with self.subTest(tier=tier):
                result, = build_requests(self.project, self.meta, [41], tier, "zh-Hans")
                rows = {r["id"]: r for r in payload(result)["dialogue"]}
                self.assertIs(rows[41]["ocr"], True)
                self.assertNotIn("ocr", rows[59])
                instruction = result.messages[0]["content"]
                self.assertIn("source_check", instruction)
                self.assertIn("いらちゃいまちぇ", instruction)

    def test_quick_keeps_minimal_neighbors_and_relevant_forms(self):
        result, = build_requests(self.project, self.meta, [41], "quick", "zh-Hans")
        q = payload(result)
        self.assertEqual([r["id"] for r in q["dialogue"]], [59, 41, 99])
        self.assertEqual(q["target_ids"], [41])
        self.assertEqual(q["glossary"], [self.meta["glossary"][0]])
        self.assertNotIn("synopsis", q)
        self.assertNotIn("chapter_summary", q)
        self.assertNotIn("characters", q)
        self.assertEqual(q["dialogue"][0]["reference_translation"], "你看。")
        self.assertIn(self.meta["relationships"][0], q["relationships"])

    def test_all_tiers_request_roles_and_lettering(self):
        for tier in ("quick", "standard", "fine"):
            with self.subTest(tier=tier):
                result, = build_requests(self.project, self.meta, [41], tier, "zh-Hans")
                instruction = result.messages[0]["content"]
                for key in ("speaker", "listener", "tone", "style", "weight", "size_percent", "family", "font_reason"):
                    self.assertIn(f'"{key}"', instruction)
                families = [row["family"] for row in payload(result)["font_catalog"]]
                self.assertEqual(len(families), 29)
                self.assertEqual(len(families), len(set(families)))
                self.assertIn("Bangers", families)
                self.assertIn("Noto Sans CJK SC", families)
                self.assertIn("ChillRoundF", families)
                self.assertNotIn("Noto Sans CJK JP", families)
                self.assertIn("空字符串", instruction)
                self.assertIn("逐字沿用", instruction)

    def test_standard_whole_page_and_fine_full_chapter_and_later_reveal(self):
        standard, = build_requests(self.project, self.meta, [99, 41], "standard", "zh-Hans")
        s = payload(standard)
        self.assertEqual(standard.ids, [41, 99])
        self.assertEqual([r["id"] for r in s["dialogue"]], [62, 59, 41, 99, 2])
        self.assertEqual([c["name"] for c in s["characters"]], ["Chief", "Ren"])
        self.assertEqual(s["synopsis"], self.meta["synopsis"])
        self.assertNotIn("chapter_summary", s)
        fine, = build_requests(self.project, self.meta, [99, 41], "fine", "zh-Hans")
        f = payload(fine)
        self.assertEqual([r["id"] for r in f["dialogue"]], [7, 62, 59, 41, 99, 2, 18])
        self.assertEqual(f["dialogue"][-1]["page"], 3)
        self.assertEqual(f["dialogue"][-1]["order"], 1)
        self.assertIn("joke", f["dialogue"][-1]["source"])
        self.assertEqual(f["chapter_summary"], self.meta["chapter_summary"])
        self.assertEqual(f["relationships"], self.meta["relationships"])
        self.assertEqual(f["glossary"], self.meta["glossary"])
        self.assertEqual(f["target_ids"], [41, 99])
        targets = [row for row in f["dialogue"] if row["id"] in f["target_ids"]]
        self.assertEqual([row["source"] for row in targets], ["Sure thing, boss."] * 2)
        self.assertEqual([row["listener"] for row in targets], ["Ren", "Chief"])
        self.assertIn("俚语", fine.messages[0]["content"])

    def test_foreign_and_draft_translations_never_become_reference(self):
        self.project = Chapter({4: [
            line(1, "one", translation="manually translated", state="manual", language="en_US"),
            line(2, "two", translation="旧工程人工译文", state="manual"),
            line(3, "three", translation="机器草稿", state="machine", language="en-US"),
            line(4, "four", translation="另一语言", state="confirmed", language="zh-Hans"),
        ]})
        fine, = build_requests(self.project, self.meta, [1], "fine", "EN-us")
        f = payload(fine)
        self.assertEqual([r["id"] for r in f["dialogue"] if "reference_translation" in r], [1])
        self.assertEqual(f["glossary"], [])
        self.assertNotIn("address", f["relationships"][0])
        self.assertEqual(f["relationships"][0]["relationship"], "childhood friends")
        self.assertIn("address", self.meta["relationships"][0])
        self.meta["reference_language"] = ""
        general = payload(build_requests(self.project, self.meta, [1], "fine", "ภาษาไทย")[0])
        self.assertEqual(general["glossary"], self.meta["glossary"])

    def test_split_batches_preserve_full_fine_context(self):
        project = Chapter({90: [line(i, f"Line {i}") for i in range(55)], 30: [line(100, "Epilogue.")]})
        all_ids = [100] + list(reversed(range(55))) + [5]
        for tier in ("quick", "standard", "fine"):
            with self.subTest(tier=tier):
                requests = build_requests(project, self.meta, all_ids, tier, "简体中文")
                self.assertEqual([i for req in requests for i in req.ids], list(range(55)) + [100])
                if tier == "fine":
                    self.assertEqual(len(requests), 2)
                    for req in requests:
                        self.assertEqual(payload(req)["dialogue"][-1]["source"], "Epilogue.")
                        self.assertEqual(len(payload(req)["dialogue"]), 56)
                else:
                    self.assertTrue(all(len(req.ids) <= 24 for req in requests))

    def test_empty_source_stale_selection_and_custom_language(self):
        self.assertEqual(build_requests(self.project, {}, [], "quick", "日本語"), [])
        with self.assertRaisesRegex(ValueError, "当前页面版本"):
            build_requests(self.project, {}, [17], "fine", "French")
        with self.assertRaisesRegex(ValueError, "缺少原文"):
            build_requests(Chapter({4: [line(2, " ")]}), {}, [2], "standard", "French")
        with self.assertRaisesRegex(ValueError, "目标语言"):
            build_requests(self.project, {}, [41], "quick", " ")
        with self.assertRaisesRegex(ValueError, "档位"):
            build_requests(self.project, {}, [41], "guessed", "Korean")
        q = payload(build_requests(self.project, {}, [41], "quick", "Bahasa Indonesia")[0])
        self.assertEqual(q["target_language"], "Bahasa Indonesia")


if __name__ == "__main__":
    unittest.main()
