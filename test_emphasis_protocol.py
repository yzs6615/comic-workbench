import json
import unittest

from emphasis import model_ranges, python_offset, qt_offset, validate_ranges
from translation_provider import ModelError, decode_model_reply


class EmphasisProtocolTests(unittest.TestCase):
    def decode(self, text, **fields):
        lettering = {"tone": "坚持", "style": "dialogue", "family": "Noto Sans CJK SC",
                     "font_reason": "对白清晰", "weight": "bold", "size_percent": 100, **fields}
        entry = {"id": 7, "text": text, "speaker": "", "listener": "", "lettering": lettering}
        reply = decode_model_reply(json.dumps({"translations": [entry]}), [7], language="zh-Hans")
        return reply.details[7]["lettering"]

    def test_repeated_words_trimmed_translation_and_normal_base(self):
        text = " 现在就走？对，现在！ "
        value = self.decode(text, emphasis=[{"quote": "现在", "occurrence": 2}])
        self.assertEqual(value["emphasis"], ((7, 9),))
        self.assertEqual(value["weight"], "normal")
        self.assertEqual(self.decode(text, emphasis=[])["weight"], "normal")
        legacy = self.decode(text)
        self.assertEqual(legacy["weight"], "bold")
        self.assertNotIn("emphasis", legacy)

    def test_validation_rejects_partial_or_ambiguous_spans(self):
        text = "快，再快一点！"
        for entries in (
            None, {}, ["快"], [{"quote": "快", "occurrence": False}], [{"quote": "快", "occurrence": 0}],
            [{"quote": "快"}], [{"quote": "快", "occurrence": 3}], [{"quote": "快点", "occurrence": 1}],
            [{"quote": "快", "occurrence": 2}, {"quote": "快一点", "occurrence": 1}],
            [{"quote": "快", "occurrence": 1}, {"quote": "再快一点", "occurrence": 1}],
            [{"quote": text, "occurrence": 1}],
        ):
            with self.subTest(entries=entries), self.assertRaisesRegex(ModelError, "对白 7 的 emphasis"):
                self.decode(text, emphasis=entries)

    def test_ordinary_dialogue_and_classified_candidate(self):
        text = "是明天，不是今天！"
        words = [{"quote": "明天", "occurrence": 1}]
        self.assertEqual(self.decode(text, emphasis=[], emphasis_cue="none", emphasis_rank=0)["emphasis"], ())
        self.assertEqual(self.decode(text, emphasis=words, emphasis_cue="correction", emphasis_rank=2)["emphasis"], ((1,3),))
        for cue, rank, entries in (("none",0,words), ("correction",0,words), ("urgent",True,words),
                                   ("contrast",1,[]), ("pun",1,words), ("none",2,[]),
                                   ("correction",1,[*words, {"quote":"今天","occurrence":1}])):
            with self.subTest(cue=cue, rank=rank), self.assertRaises(ModelError):
                self.decode(text, emphasis=entries, emphasis_cue=cue, emphasis_rank=rank)

    def test_character_indices_respect_graphemes_and_utf16(self):
        text = "🎭她说，Cafe\u0301明天开。"
        self.assertEqual(qt_offset(text, 1), 2)
        self.assertEqual(python_offset(text, 2), 1)
        with self.assertRaises(ValueError):
            python_offset(text, 1)
        self.assertEqual(validate_ranges(text, [[9, 11], [4, 9]]), ((4, 9), (9, 11)))
        with self.assertRaisesRegex(ValueError, "完整字符"):
            model_ranges(text, [{"quote": "Cafe", "occurrence": 1}])
        for expression, partial in (("👩‍💻来了", "👩"), ("🇨🇳队", "🇨")):
            with self.subTest(expression=expression), self.assertRaisesRegex(ValueError, "完整字符"):
                model_ranges(expression, [{"quote": partial, "occurrence": 1}])
        # A user may deliberately select every character in the editor.
        self.assertEqual(validate_ranges("快！", [(0, 2)]), ((0, 2),))

    def test_multiple_sorted_ranges_and_overlapping_literal_occurrences(self):
        text = "哈哈哈，现在开门！"
        spans = model_ranges(text, [{"quote": "开门", "occurrence": 1}, {"quote": "哈哈", "occurrence": 2}])
        self.assertEqual(spans, ((1, 3), (6, 8)))
