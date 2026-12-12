import base64
from dataclasses import replace
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest

import cv2
import numpy as np

from role_vision import build_role_request, parse_roles, request_roles
from storage import Project
from test_translation_provider import Endpoint, choice
from translation_provider import ModelConfig, ModelError


def _speaker(name, confidence, reason):
    return {"name": name, "confidence": confidence, "evidence": reason}


class RoleVisionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Project.create(Path(temp.name) / "roles.comicproj")
        self.addCleanup(self.project.close)
        self.pixels = np.full((181, 321, 3), [46, 113, 176], np.uint8)
        data = cv2.imencode(".png", self.pixels)[1].tobytes()
        prior = self.project.add_page("1", data)
        self.page = self.project.add_page("2", data)
        self.after = self.project.add_page("3", data)
        points = [(12, 30), (125, 35), (120, 86), (14, 80)]
        prev = self.project.add_bubble(prior.id, points)
        self.project.update_bubble(replace(prev, source="Hi there", speaker="Mia", listener="Jo"))
        self.a = self.project.add_bubble(self.page.id, points)
        self.project.update_bubble(replace(self.a, source="You call?", speaker="Wrong", listener="Jo",
                                           translation="私下已校改的台词"))
        self.b = self.project.add_bubble(self.page.id, [(179, 84), (287, 94), (264, 130)])
        self.project.update_bubble(replace(self.b, source="Testing one two…"))
        self.request = build_role_request(self.project, self.page.id, [("Mia", 63.2, 123)])
        self.entry = dict(id=self.a.id, speaker=_speaker("Mia", "high", "尾巴指向绿色 P1。"),
                          listener=_speaker("Jo", "low", "两人望向同一边，听话人待核。"), offscreen=False)
        self.call = dict(id=self.b.id, speaker=_speaker("", "unknown", "声音来自画外对讲机。"),
                         listener=_speaker("", "unknown", "在场多人。"), offscreen=True)

    def test_targets_coordinates_neighbor_context_and_unchanged_source_pixels(self):
        before = self.project.image_bytes(self.page.id)
        req = self.request
        payload = json.loads(req.prompt.split("作品资料\n")[-1])
        first, second = payload["targets"]
        self.assertEqual(first, {"id": self.a.id, "order": 1, "source": "You call?", "box": [12, 30, 125, 86]})
        self.assertEqual(second["id"], self.b.id)
        self.assertEqual(payload["previous"][0]["speaker"], "Mia")
        self.assertEqual(payload["character_marks"], [dict(label="P1", name="Mia", x=63, y=123)])
        self.assertNotIn("私下已校改的台词", req.prompt)
        self.assertEqual((req.width, req.height), (321, 181))
        marked = cv2.imdecode(np.frombuffer(req.image_png, np.uint8), cv2.IMREAD_COLOR)
        np.testing.assert_array_equal(marked[-20:, :, :], self.pixels[-20:, :, :])
        self.assertTrue(np.any(marked[:90, :125] != self.pixels[:90, :125]))
        self.assertTrue(np.any(marked[115:135, 56:78] != self.pixels[115:135, 56:78]))
        self.assertEqual(self.project.image_bytes(self.page.id), before)
        with self.assertRaisesRegex(ModelError, "标记"):
            build_role_request(self.project, self.page.id, [("Mia", 321, 28)])
        with self.assertRaisesRegex(ModelError, "对白区域"):
            build_role_request(self.project, self.after.id)

    def test_ambiguous_offscreen_and_unregistered_names_remain_independent(self):
        raw = {"roles": [self.call, self.entry]}
        found = parse_roles("```json\n" + json.dumps(raw) + "\n```", self.request)
        self.assertTrue(found[self.call["id"]].offscreen)
        self.assertEqual(found[self.a.id].speaker.confidence, "high")
        self.assertEqual(found[self.a.id].listener.confidence, "low")
        self.entry["listener"]["name"] = "Invented"
        found = parse_roles(json.dumps(raw), self.request)
        self.assertEqual(found[self.a.id].speaker.name, "Mia")
        self.assertEqual(found[self.a.id].listener.name, "")
        self.assertEqual(found[self.a.id].listener.confidence, "unknown")
        self.assertIn("Invented", found[self.a.id].listener.evidence)

    def test_invalid_or_incomplete_page_rejected_as_a_unit(self):
        rows = [[], [self.entry], [self.entry, self.entry],
                [self.entry, dict(self.call, id=4_000)], [self.entry, dict(self.call, id=True)],
                [self.entry, dict(self.call, offscreen="true")],
                [self.entry, dict(self.call, speaker=_speaker("", "high", "猜"))],
                [self.entry, dict(self.call, listener=_speaker("Mia", "unknown", "未知"))],
                [self.entry, dict(self.call, listener=_speaker("Jo", "low", " "))]]
        for entries in rows:
            with self.subTest(entries=entries), self.assertRaises(ModelError):
                parse_roles(json.dumps({"roles": entries}), self.request)
        with self.assertRaises(ModelError):
            parse_roles('{"roles":[],"roles":[]}', self.request)

    def test_http_sends_png_pixels_and_propagates_refusals(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        server.calls = []
        thread = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
        thread.start()
        try:
            cfg = ModelConfig(f"http://127.0.0.1:{server.server_port}", "vision")
            server.reply = choice({"roles": [self.entry, self.call]})
            reply = request_roles(cfg, self.request)
            self.assertEqual(reply[self.a.id].speaker.name, "Mia")
            route, _, data = server.calls[0]
            self.assertEqual(route, "/v1/chat/completions")
            text_part, image_part = data["messages"][0]["content"]
            self.assertEqual(text_part, {"type": "text", "text": self.request.prompt})
            mime, encoded = image_part["image_url"]["url"].split(",", 1)
            self.assertEqual((image_part["type"], mime), ("image_url", "data:image/png;base64"))
            self.assertEqual(base64.b64decode(encoded), self.request.image_png)
            server.reply = choice(None, refusal="refused")
            with self.assertRaisesRegex(ModelError, "拒绝"):
                request_roles(cfg, self.request)
            self.assertEqual(self.project.bubbles(self.page.id)[0].speaker, "Wrong")
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
