"""Lettering found outside balloons goes to the model with a picture of the page round it."""
import base64
import json
import tempfile
import threading
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

import translation_provider
from storage import Project
from translation_jobs import plan_translation, run_translation
from translation_context import MAX_PICTURES, build_requests
from translation_pictures import region_pictures
from translation_provider import ModelConfig, ModelError, complete

ADVICE = {"speaker": "", "listener": "",
          "lettering": {"tone": "平静", "style": "dialogue", "weight": "normal", "size_percent": 100,
                        "family": "Noto Sans CJK SC", "font_reason": "普通对白。"}}
BOX = [(300, 200), (420, 200), (420, 460), (300, 460)]                       # drawn by the finder
BALLOON = [(100, 40), (150, 52), (178, 90), (182, 140), (160, 190), (110, 205), (64, 186), (40, 140), (48, 82)]
PICTURE = "data:image/jpeg;base64,AAAA"


def reply(ids):
    return json.dumps({"translations": [{"id": i, "text": f"译文 {i}", **ADVICE} for i in ids]}, ensure_ascii=False)


class Seeing(BaseHTTPRequestHandler):
    """A stand-in model: "sees" takes pictures, "blind" answers 400 to them, "broken" to anything."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.bodies.append(body)
        pictured = isinstance(body["messages"][-1]["content"], list)
        if self.server.mode == "broken" or (pictured and self.server.mode == "blind"):
            data = b'{"error":{"message":"unknown variant `image_url`, expected `text`"}}'
            self.send_response(400)
        else:
            data = json.dumps({"choices": [{"message": {"content": reply(self.server.ids)}, "finish_reason": "stop"}],
                               "usage": {"prompt_tokens": 30, "completion_tokens": 12}}).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class PictureRequestTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Seeing)
        cls.thread = threading.Thread(target=cls.server.serve_forever, args=(0.01,), daemon=True)
        cls.thread.start()
        cls.config = ModelConfig(f"http://127.0.0.1:{cls.server.server_port}/v1", "stand-in", "k")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()

    def setUp(self):
        self.server.bodies, self.server.ids, self.server.mode = [], [41, 42], "sees"
        translation_provider._TEXT_ONLY.clear()
        self.addCleanup(translation_provider._TEXT_ONLY.clear)
        self.messages = [{"role": "system", "content": "说明。"}, {"role": "user", "content": '{"target_ids":[41,42]}'}]

    def test_pictures_follow_the_text_each_after_its_lines_id(self):
        result = complete(self.config, self.messages, [41, 42], pictures=[(42, PICTURE)])
        self.assertEqual(result.texts, {41: "译文 41", 42: "译文 42"})
        body, = self.server.bodies
        self.assertEqual(body["messages"][0], self.messages[0])
        parts = body["messages"][-1]["content"]
        self.assertEqual(parts[0], {"type": "text", "text": '{"target_ids":[41,42]}'})
        self.assertIn("橙色框", parts[1]["text"])
        self.assertEqual(parts[2], {"type": "text", "text": "id 42 所在的画面："})
        self.assertEqual(parts[3], {"type": "image_url", "image_url": {"url": PICTURE}})
        self.assertEqual(self.messages[-1]["content"], '{"target_ids":[41,42]}', "the caller's messages stay as they were")

    def test_a_service_that_cannot_see_gets_the_text_alone_from_then_on(self):
        self.server.mode = "blind"
        self.assertEqual(complete(self.config, self.messages, [41, 42], pictures=[(42, PICTURE)]).texts[41], "译文 41")
        self.assertEqual([isinstance(b["messages"][-1]["content"], list) for b in self.server.bodies], [True, False])
        self.server.bodies.clear()
        complete(self.config, self.messages, [41, 42], pictures=[(42, PICTURE)])
        self.assertEqual([isinstance(b["messages"][-1]["content"], list) for b in self.server.bodies], [False])

    def test_a_failure_the_text_alone_shares_is_reported_and_pictures_stay_on(self):
        self.server.mode = "broken"
        with self.assertRaises(ModelError):
            complete(self.config, self.messages, [41, 42], pictures=[(42, PICTURE)])
        self.assertEqual(len(self.server.bodies), 2)
        self.assertEqual(translation_provider._TEXT_ONLY, set())

    def test_streamed_pictures_fall_back_the_same_way(self):
        self.server.mode = "blind"
        heard = []
        result = complete(self.config, self.messages, [41, 42], pictures=[(42, PICTURE)],
                          on_reply=lambda *a: heard.append(a))
        self.assertEqual(result.texts[42], "译文 42")
        shapes = [(b["stream"], isinstance(b["messages"][-1]["content"], list)) for b in self.server.bodies]
        self.assertEqual(shapes, [(True, True), (False, True), (True, False)])


def region(identifier, points, origin="ocr"):
    return SimpleNamespace(id=identifier, source=f"原文{identifier}", speaker="", listener="", source_origin=origin,
                           translation="", translation_state="empty", translation_language="", points=points)


class Chapter:
    def __init__(self, pages, image=b""):
        self._pages, self._image = pages, image

    def pages(self):
        return [SimpleNamespace(id=page) for page in self._pages]

    def bubbles(self, page_id):
        return self._pages[page_id]

    def image_bytes(self, page_id):
        return self._image


class PicturedLinesTest(unittest.TestCase):
    def test_a_batch_names_its_lines_outside_balloons(self):
        chapter = Chapter({1: [region(1, BOX), region(2, BALLOON), region(3, BOX, "manual"), region(4, BOX)]})
        request, = build_requests(chapter, {}, [1, 2, 3], "standard", "zh-Hans")
        self.assertEqual(request.pictures, [1], "a context line (4) or a typed one (3) gets no picture")

    def test_a_batch_shows_at_most_a_dozen_pictures(self):
        chapter = Chapter({1: [region(i, BOX) for i in range(1, 21)]})
        request, = build_requests(chapter, {}, list(range(1, 21)), "standard", "zh-Hans")
        self.assertEqual(request.pictures, list(range(1, MAX_PICTURES + 1)))

    def test_the_picture_shows_the_region_outlined_with_the_artwork_round_it(self):
        page = np.full((1600, 1100, 3), 255, np.uint8)
        cv2.circle(page, (360, 330), 60, (0, 0, 0), -1)
        ok, data = cv2.imencode(".png", page)
        chapter = Chapter({1: [region(1, BOX), region(2, BALLOON)]}, data.tobytes())
        pictures = region_pictures(chapter, [1, 9])
        self.assertEqual([identifier for identifier, _ in pictures], [1], "a line no longer there is left out")
        url = pictures[0][1]
        self.assertTrue(url.startswith("data:image/jpeg;base64,"))
        picture = cv2.imdecode(np.frombuffer(base64.b64decode(url.split(",", 1)[1]), np.uint8), cv2.IMREAD_COLOR)
        height, width = picture.shape[:2]
        self.assertGreater(width, 120 * 2)                       # well beyond the 120 px wide region
        self.assertLessEqual(max(height, width), 1024)
        b, g, r = picture.reshape(-1, 3).astype(int).T
        self.assertTrue(((r > 150) & (b < 90) & (r - g > 60)).any(), "the region is outlined in orange")
        self.assertTrue((picture.reshape(-1, 3).max(axis=1) < 40).any(), "the artwork round it is there")


class RunTest(unittest.TestCase):
    """The web workbench asks for pictures; the classic window's runs stay text only."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Project.create(Path(temp.name) / "chapter.comicproj")
        self.addCleanup(self.project.close)
        page = self.project.add_page("1.png", cv2.imencode(".png", np.full((800, 600, 3), 255, np.uint8))[1].tobytes())
        for points, text in ((BOX, "お魚のお肌カサカサスキンケア"), (BALLOON, "まぁ何はともあれ")):
            bubble = self.project.add_bubble(page.id, points)
            self.project.update_bubble(replace(bubble, source=text, source_origin="ocr"))
        self.page = page.id

    def sent(self, pictures):
        plan = plan_translation(self.project, "chapter", self.page, None, "standard", "简体中文")
        with patch("translation_jobs.complete", side_effect=ModelError("停在这里")) as complete_call:
            try:
                run_translation(self.project, plan, ModelConfig("http://127.0.0.1:9/v1", "m"), lambda text: None,
                                pictures=pictures)
            except ModelError:
                pass
        return complete_call.call_args.kwargs

    def test_only_a_run_asked_to_show_pictures_sends_them(self):
        self.assertNotIn("pictures", self.sent(False))
        shown = self.sent(True)["pictures"]
        self.assertEqual(len(shown), 1)
        self.assertTrue(shown[0][1].startswith("data:image/jpeg;base64,"))


if __name__ == "__main__":
    unittest.main()
