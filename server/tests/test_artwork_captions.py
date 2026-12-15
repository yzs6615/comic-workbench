"""Lettering drawn on the artwork (a title, a sign, print on a shirt): found when asked, and its translation
lettered small in a box beside it, the original left exactly as drawn."""
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import cv2
import numpy as np
from PySide6 import QtCore
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import auto_dialogue
import home_view
from canvas import caption_path, render_page_layers
from dialogue_service import commit_found_dialogue
from generated_pixels import rgba
from margin_notes import place_caption, place_captions
from server.app import AppContext, create_app
from server.prefs import Folders
from server.tests.support import PageClient
from storage import Project

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures"
TITLE = (300, 200, 620, 290)          # left, top, right, bottom of the drawn title


def overlaps(box, rect):
    left, top, right, bottom = rect
    return box.x < right and left < box.x + box.width and box.y < bottom and top < box.y + box.height


def framed_page(tone=60):
    """A white page, one panel filled with drawing, a title in large dark letters on it."""
    image = np.full((1100, 800), 255, np.uint8)
    cv2.rectangle(image, (60, 120), (740, 700), tone, -1)
    cv2.rectangle(image, (60, 120), (740, 700), 0, 5)
    cv2.rectangle(image, TITLE[:2], TITLE[2:], 0, -1)
    return image


def quad(left, top, right, bottom):
    return [(float(left), float(top)), (float(right), float(top)), (float(right), float(bottom)), (float(left), float(bottom))]


class PlaceCaptionTest(unittest.TestCase):
    def test_blank_paper_near_the_title_is_taken(self):
        gray = framed_page()
        box = place_caption(gray, TITLE, "謎のマスクマン", (18, 12))
        self.assertFalse(overlaps(box, TITLE))
        # The blank stretch nearest the title is the margin above the panel.
        self.assertLess(box.y + box.height, 120)
        self.assertGreaterEqual(box.size, 12)

    def test_with_no_paper_in_reach_it_goes_beside_the_title_on_the_drawing(self):
        gray = np.full((1100, 800), 70, np.uint8)        # a dark page: no blank paper anywhere
        cv2.rectangle(gray, TITLE[:2], TITLE[2:], 0, -1)
        box = place_caption(gray, TITLE, "謎のマスクマン", (18, 12))
        self.assertFalse(overlaps(box, TITLE))
        self.assertLess(abs(box.y - TITLE[3]), 40)       # just below it
        other = (300, 300, 620, 400)                       # a balloon there: another side instead
        moved = place_caption(gray, TITLE, "謎のマスクマン", (18, 12), [(300, 300, 320, 100)])
        self.assertFalse(overlaps(moved, TITLE))
        self.assertFalse(overlaps(moved, other))

    def test_each_caption_keeps_clear_of_the_lettering_and_of_the_others(self):
        gray = framed_page()
        found = [auto_dialogue.FoundDialogue(quad(*TITLE), "謎のマスクマン", False, 0.9, False, 175.0, True),
                 auto_dialogue.FoundDialogue(quad(320, 320, 600, 380), "青い雷", False, 0.9, False, 120.0, True),
                 auto_dialogue.FoundDialogue(quad(620, 760, 700, 1000), "ほほう", True, 0.9, True, 40.0)]
        found = place_captions(gray, found, [(100, 760, 200, 1000)])
        self.assertIsNone(found[2].beside)
        boxes = []
        for item in found[:2]:
            xs, ys = zip(*item.beside)
            box = (min(xs), min(ys), max(xs), max(ys))
            for other in [*(auto_dialogue.polygon_box(f.points) for f in found), (100, 760, 200, 1000), *boxes]:
                self.assertFalse(box[0] < other[2] and other[0] < box[2] and box[1] < other[3] and other[1] < box[3],
                                 (item.text, box, other))
            boxes.append(box)
            # Note size: 0.6 of the page's dialogue lettering (40 detected → 32 px).
            self.assertEqual(item.caption_size, 19)


    def test_a_loose_outline_is_kept_to_its_panel_and_sizes_follow_the_page(self):
        gray = framed_page()
        # A slanted line's box reaches past the panel's top edge (y = 120) into the margin.
        loose = auto_dialogue.FoundDialogue(quad(300, 80, 620, 290), "謎のマスクマン", False, 0.9, False, 175.0, True)
        placed = place_captions(gray, [loose], [], [40])[0]
        self.assertGreaterEqual(auto_dialogue.polygon_box(placed.points)[1], 115)
        self.assertEqual(placed.caption_size, 24)                  # 0.6 of the balloons' 40 px
        # Lettering wholly inside its panel keeps its outline as found.
        snug = auto_dialogue.FoundDialogue(quad(*TITLE), "謎のマスクマン", False, 0.9, False, 175.0, True)
        self.assertEqual(place_captions(gray, [snug], [], [40])[0].points, quad(*TITLE))


class CaptionRenderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def page(self):
        ok, png = cv2.imencode(".png", framed_page())
        return QImage.fromData(png.tobytes())

    def test_the_original_stays_and_the_translation_is_lettered_in_the_box_beside_it(self):
        image = self.page()
        bubble = auto_dialogue_bubble(layout=quad(300, 60, 620, 110))
        self.assertIsNotNone(caption_path(bubble))
        composite, overlay = render_page_layers(image, [bubble])
        alpha = rgba(overlay)[:, :, 3]
        self.assertEqual(int(alpha[TITLE[1]:TITLE[3], TITLE[0]:TITLE[2]].max()), 0)    # nothing over the title
        self.assertGreater(int((alpha[60:110, 300:620] > 0).sum()), 50)                  # lettering beside it
        before = rgba(image.convertToFormat(QImage.Format.Format_ARGB32))
        after = rgba(composite)
        self.assertTrue(np.array_equal(before[TITLE[1]:TITLE[3], TITLE[0]:TITLE[2]],
                                       after[TITLE[1]:TITLE[3], TITLE[0]:TITLE[2]]))

    def test_a_layout_area_on_the_region_still_letters_inside_it_on_white(self):
        image = self.page()
        bubble = auto_dialogue_bubble(layout=quad(320, 210, 600, 280))
        self.assertIsNone(caption_path(bubble))
        composite, _overlay = render_page_layers(image, [bubble])
        after = rgba(composite)
        self.assertGreater(int((after[200:290, 300:620, 0] > 250).sum()), 1000)        # whited out as ever


def auto_dialogue_bubble(layout):
    from storage import Bubble
    return Bubble(1, 1, quad(*TITLE), source="謎のマスクマン", translation="谜之蒙面人", font_size=18,
                  layout_points=layout)


class FinderTest(unittest.TestCase):
    """The author's credit on the fixture page is lettering on the artwork."""

    @unittest.skipIf(auto_dialogue.missing_models(), "需要本地识别模型")
    def test_artwork_lettering_is_kept_only_when_asked(self):
        finder = auto_dialogue.shared_finder()
        image = auto_dialogue.image_to_bgr((FIXTURES / "ja-leak-page.png").read_bytes())
        plain = finder.find(image)
        self.assertFalse(any(item.artwork for item in plain))
        found = finder.find(image, artwork=True)
        drawn = [item for item in found if item.artwork]
        self.assertEqual(len(drawn), 1)
        self.assertFalse(drawn[0].in_balloon)
        self.assertEqual([item.text for item in found if not item.artwork], [item.text for item in plain])

    def test_only_words_are_worth_translating(self):
        worth = auto_dialogue.DialogueFinder.worth_translating
        self.assertTrue(worth("休憩室", 0.9))
        self.assertTrue(worth("NO CAT NO LIFE", 0.9))
        self.assertFalse(worth("20:30", 0.95))
        self.assertFalse(worth("ll", 0.9))
        self.assertFalse(worth("第1話", 0.3))


class CommitTest(unittest.TestCase):
    def test_a_found_title_is_saved_with_its_caption_box_and_size(self):
        with TemporaryDirectory() as folder:
            project = Project.create(Path(folder) / "chapter.comicproj")
            try:
                ok, png = cv2.imencode(".png", framed_page())
                page = project.add_page("1.png", png.tobytes())
                version = project.active_version(page.id)
                title = auto_dialogue.FoundDialogue(quad(*TITLE), "謎のマスクマン", False, 0.9, False, 175.0, True,
                                                    quad(300, 60, 620, 110), 18)
                said = auto_dialogue.FoundDialogue(quad(620, 760, 700, 1000), "ほほう", True, 0.9, True, 40.0)
                commit_found_dialogue(project, page.id, version, [title, said])
                saved, balloon = project.bubbles(page.id)
                self.assertEqual(saved.layout_points, quad(300, 60, 620, 110))
                self.assertEqual((saved.font_size, saved.writing, saved.source), (18, "horizontal", "謎のマスクマン"))
                self.assertIsNotNone(caption_path(saved))
                self.assertIsNone(balloon.layout_points)
                self.assertEqual(balloon.font_size, 32)
            finally:
                project.close()


TOKEN = "caption-token-321"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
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


class MoveCaptionTest(unittest.TestCase):
    """Dragging the caption on the canvas: it moves beside the title, never onto it, and undoes."""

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

    def edit(self, page_id, op, **body):
        return self.ok("POST", f"/api/session/pages/{page_id}/edit", json={"op": op, **body})

    def test_the_caption_moves_beside_the_title_and_undoes(self):
        page_id = self.ok("POST", "/api/projects/practice")["pages"][0]["id"]
        first, second = self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][:2]
        self.assertFalse(first["beside"])
        refused = self.edit(page_id, "moveCaption", id=first["id"], dx=10, dy=0)
        self.assertFalse(refused["changed"])

        xs, ys = zip(*first["points"])
        below = max(ys) + 90 < 1568
        box = quad(min(xs), max(ys) + 20, max(xs), max(ys) + 60) if below else quad(min(xs), min(ys) - 60, max(xs), min(ys) - 20)

        def caption():
            project = self.ctx.host.session.project
            bubble = project.bubbles(page_id)[0]
            project.update_bubble(replace(bubble, layout_points=box, translation="谜之蒙面人"))
        self.ctx.core.run(caption)
        shown = self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]
        self.assertTrue(shown["beside"])
        if below:
            self.assertGreater(shown["ink"]["y"], max(ys))       # the lettering sits beside the region
        else:
            self.assertLess(shown["ink"]["y"] + shown["ink"]["h"], min(ys))

        step = 12 if below else -12
        moved = self.edit(page_id, "moveCaption", id=first["id"], dx=5, dy=step)
        self.assertTrue(moved["changed"])
        after = moved["page"]["bubbles"][0]
        self.assertEqual(after["layout"][0], [box[0][0] + 5, box[0][1] + step])
        self.assertTrue(after["beside"])

        centre = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
        lx, ly = zip(*after["layout"])
        onto = self.edit(page_id, "moveCaption", id=first["id"], dx=centre[0] - (min(lx) + max(lx)) / 2,
                         dy=centre[1] - (min(ly) + max(ly)) / 2)
        self.assertFalse(onto["changed"])
        self.assertIn("不能压在原字上", onto["message"])

        self.ok("POST", "/api/session/undo")
        back = self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]
        self.assertEqual(back["layout"][0], list(box[0]))


if __name__ == "__main__":
    unittest.main()
