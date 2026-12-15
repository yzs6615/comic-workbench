"""Lettering found outside any balloon is named so to the model (a shirt's print, a sign, a monologue)."""
import json
import unittest
from types import SimpleNamespace

from translation_context import build_requests, outside_balloon

BALLOON = [(100, 40), (150, 52), (178, 90), (182, 140), (160, 190), (110, 205), (64, 186), (40, 140), (48, 82)]
BOX = [(20, 20), (90, 20), (90, 160), (20, 160)]
LEANING = [(0, 0), (100, 17.6), (85, 102.6), (-15, 85)]          # a box turned 10° with leaning lettering
HUGGING = [(0, 0), (40, 0), (40, 30), (70, 30), (70, 120), (0, 120)]


def region(identifier, points, origin="ocr"):
    return SimpleNamespace(id=identifier, source=f"原文{identifier}", speaker="", listener="", source_origin=origin,
                           translation="", translation_state="empty", translation_language="", points=points)


class Chapter:
    def __init__(self, bubbles):
        self._bubbles = bubbles

    def pages(self):
        return [SimpleNamespace(id=1)]

    def bubbles(self, page_id):
        return self._bubbles


class OutsideBalloonTest(unittest.TestCase):
    def test_boxes_the_finder_draws_are_told_from_balloon_outlines(self):
        self.assertTrue(outside_balloon(BOX))
        self.assertTrue(outside_balloon(LEANING))
        self.assertTrue(outside_balloon(HUGGING))
        self.assertFalse(outside_balloon(BALLOON))
        self.assertFalse(outside_balloon(None))
        self.assertFalse(outside_balloon([(0, 0), (10, 0), (0, 10)]))

    def test_the_request_marks_found_lettering_outside_balloons_only(self):
        project = Chapter([region(1, BOX), region(2, BALLOON), region(3, BOX, origin="manual")])
        request = build_requests(project, {}, [1, 2, 3], "quick", "zh-Hans")[0]
        rows = {row["id"]: row for row in json.loads(request.messages[1]["content"])["dialogue"]}
        self.assertIs(rows[1]["outside_balloon"], True)
        self.assertNotIn("outside_balloon", rows[2])
        self.assertNotIn("outside_balloon", rows[3])          # typed by hand: no finder drew that box
        self.assertIn("outside_balloon", request.messages[0]["content"])


if __name__ == "__main__":
    unittest.main()
