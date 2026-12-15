"""A translator's note goes on the paper outside the panel frames, near its line, never over the art."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import cv2
import numpy as np
from PySide6 import QtCore

import home_view
from margin_notes import note_size, note_text, place_note
from server.app import AppContext, create_app
from server.prefs import Folders
from server.tests.support import PageClient

TEXT = note_text("日语“干物”既指鱼干，也指不打扮、窝在家的人。")


def page(panels, width=800, height=1100, paper=255):
    """A page of framed panels, each with a figure, and a blank stretch inside the first one."""
    image = np.full((height, width), paper, np.uint8)
    for left, top, right, bottom in panels:
        cv2.rectangle(image, (left, top), (right, bottom), 0, 5)
        cv2.circle(image, ((left + right) // 2 + 60, (top + bottom) // 2), (bottom - top) // 4, 60, -1)
    return image


def inside(box, rect):
    left, top, right, bottom = rect
    return left <= box.x and top <= box.y and box.x + box.width <= right and box.y + box.height <= bottom


def overlaps(box, rect):
    left, top, right, bottom = rect
    return box.x < right and left < box.x + box.width and box.y < bottom and top < box.y + box.height


class PlaceTest(unittest.TestCase):
    PANELS = [(60, 110, 740, 520), (60, 550, 740, 1000)]

    def test_the_note_goes_in_the_margin_nearest_its_line_and_off_the_edge(self):
        gray = page(self.PANELS)
        line = (500, 140, 560, 300)                    # a line high in the first panel
        box = place_note(gray, line, TEXT, (22, 14))
        self.assertIsNotNone(box)
        self.assertTrue(box.outside)
        self.assertEqual(box.size, 22, "the margin is wide enough for the largest size")
        self.assertTrue(inside(box, (16, 16, 784, 110)), f"in the top margin, clear of the page edge: {box}")
        self.assertFalse(any(overlaps(box, panel) for panel in self.PANELS))

    def test_a_line_low_on_the_page_gets_its_note_in_the_bottom_margin(self):
        box = place_note(page(self.PANELS), (300, 900, 380, 980), TEXT, (22, 14))
        self.assertTrue(inside(box, (16, 1000, 784, 1084)), box)

    def test_other_lettering_in_the_margin_is_left_alone(self):
        gray = page(self.PANELS)
        taken = (60, 20, 680, 80)                       # a note already printed across the top margin
        box = place_note(gray, (500, 140, 560, 300), TEXT, (22, 14), avoid=[taken])
        self.assertFalse(overlaps(box, (60, 20, 740, 100)), box)
        self.assertTrue(box.outside)

    def test_without_paper_outside_the_frames_blank_paper_inside_one_is_taken(self):
        # One panel framed right at the trim: nothing outside it, but its sky is blank.
        gray = page([(2, 2, 797, 1097)])
        box = place_note(gray, (300, 300, 400, 400), TEXT, (22, 14))
        self.assertIsNotNone(box)
        self.assertFalse(box.outside)

    def test_a_page_printed_to_the_edge_in_tone_has_no_place(self):
        gray = np.random.default_rng(1).integers(40, 140, (900, 700), dtype=np.uint8)
        self.assertIsNone(place_note(gray, (300, 300, 400, 400), TEXT, (22, 14)))


class TextTest(unittest.TestCase):
    def test_the_note_is_marked_once(self):
        self.assertEqual(note_text("  日语“干物”\n既指鱼干。 "), "注：日语“干物” 既指鱼干。")
        self.assertEqual(note_text("注：已经标好了"), "注：已经标好了")
        self.assertEqual(note_text("译注：已经标好了"), "译注：已经标好了")

    def test_a_word_of_a_letter_and_an_ideograph_is_not_split_across_lines(self):
        from vertical_layout import inside_words
        text = "窝在家的女生，T恤在拿鱼干自嘲"
        self.assertIn(text.index("恤"), inside_words(text))
        self.assertNotIn(text.index("T"), inside_words(text), "after the comma a line may still start")

    def test_a_note_is_set_smaller_than_the_dialogue(self):
        self.assertEqual(note_size([40, 36, 38]), (23, 14))
        self.assertEqual(note_size([]), (19, 12))
        self.assertEqual(note_size([12]), (11, 11))


TOKEN = "note-token-321"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
READER = "日语“干物”既指鱼干，也指不打扮、窝在家的人。"
_settings_dir = TemporaryDirectory()
_patchers = []


def setUpModule():
    base = QtCore.QSettings

    class IsolatedSettings(base):
        def __init__(self, *args, **kwargs):
            if len(args) == 2 and args[0] == "ComicWorkbench":
                args = (str(Path(_settings_dir.name) / f"{args[1]}.ini"), base.Format.IniFormat)
            super().__init__(*args, **kwargs)

    _patchers.extend([mock.patch.object(QtCore, "QSettings", IsolatedSettings),
                      mock.patch.object(home_view, "QSettings", IsolatedSettings),
                      mock.patch.object(home_view, "_is_temporary", return_value=False)])
    for patcher in _patchers:
        patcher.start()


def tearDownModule():
    for patcher in reversed(_patchers):
        patcher.stop()
    _settings_dir.cleanup()


class NoteOutTest(unittest.TestCase):
    """放到框外 in the inspector: the note lands in the page's sound-effect layer, once."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.ctx = AppContext.create(folders=Folders(root / "projects", root / "data" / "library.sqlite3"),
                                    token=TOKEN, web_root=None)
        cls.client = PageClient(create_app(cls.ctx), cls.ctx)
        cls.client.request("PUT", "/api/prefs", headers=AUTH, json={"autoFind": False})

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        cls.ctx.close()
        cls.tmp.cleanup()

    def tearDown(self):
        self.ctx.core.run(self.ctx.host.close)

    def ok(self, method, url, **kwargs) -> dict:
        response = self.client.request(method, url, headers=AUTH, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_the_note_is_printed_once_outside_the_balloons(self):
        page_id = self.ok("POST", "/api/projects/practice")["pages"][0]["id"]
        first = self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]
        none = self.ok("POST", f"/api/session/pages/{page_id}/edit", json={"op": "noteOut", "id": first["id"]})
        self.assertFalse(none["changed"])
        self.assertIn("没有梗的说明", none["message"])

        def explain():
            project = self.ctx.host.session.project
            project.set_translation_note(project.bubbles(page_id)[0], "原文是谐音梗。", READER)
        self.ctx.core.run(explain)
        detail = self.ok("GET", f"/api/session/pages/{page_id}")
        self.assertEqual(detail["bubbles"][0]["readerNote"], READER)
        self.assertIsNone(detail["bubbles"][1]["readerNote"])

        done = self.ok("POST", f"/api/session/pages/{page_id}/edit", json={"op": "noteOut", "id": first["id"]})
        # The practice page is one frame to the trim, so the blank inside it is taken, and said so.
        self.assertIn("译注已放到画面里的空白处（画框外放不下）", done["message"])
        self.assertEqual(done["page"]["effects"]["count"], 1)
        effects = self.ok("GET", f"/api/session/pages/{page_id}/effects")["effects"]
        self.assertEqual(effects[0]["text"], f"注：{READER}")
        balloons = [b["points"] for b in detail["bubbles"]]
        note = effects[0]
        for points in balloons:
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            apart = (note["x"] + note["width"] <= min(xs) or max(xs) <= note["x"]
                     or note["y"] + note["height"] <= min(ys) or max(ys) <= note["y"])
            self.assertTrue(apart, f"the note {note} keeps off the balloon at {points}")
        self.assertLess(note["size"], max(b["font"]["size"] for b in detail["bubbles"]))

        again = self.ok("POST", f"/api/session/pages/{page_id}/edit", json={"op": "noteOut", "id": first["id"]})
        self.assertFalse(again["changed"])
        self.assertIn("已经在本页", again["message"])


if __name__ == "__main__":
    unittest.main()
