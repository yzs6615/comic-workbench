"""Data safety (核查 2026-12-15): edits never land in another chapter, a refused save is never made
final, 整章校对 never overwrites a newer line, pictures sent with a translation stay local, and pages
asked to be searched are searched even when the run in hand is stopping or its chapter has closed."""
from __future__ import annotations

import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import cv2
import numpy as np
from PySide6 import QtCore

import auto_dialogue
import home_view
from server import session_host
from server.app import AppContext, create_app
from server.core import EXPECTED_OPEN
from server.prefs import Folders
from server.session_host import StaleOpen
from server.tests.test_editor import FakeFinder, png
from server.tests.support import PageClient
from translation_pictures import MAX_SHARE, MAX_SPAN, crop_box, region_picture

TOKEN = "safety-token-789"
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


class SafetyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.ctx = AppContext.create(folders=Folders(cls.root / "projects", cls.root / "data" / "library.sqlite3"),
                                    token=TOKEN, web_root=None)
        cls.client = PageClient(create_app(cls.ctx), cls.ctx)
        cls.client.request("PUT", "/api/prefs", headers=AUTH, json={"autoFind": False, "reviewMode": "every"})

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        cls.ctx.close()
        cls.tmp.cleanup()

    def tearDown(self):
        self.ctx.scan.cancel()
        self.settle_scan()
        self.ctx.core.run(self.ctx.host.close)

    # -- helpers

    def api(self, method, url, open_id=None, **kwargs):
        headers = {**AUTH, **({"X-Open-Id": open_id} if open_id is not None else {})}
        return self.client.request(method, url, headers=headers, **kwargs)

    def ok(self, method, url, open_id=None, **kwargs) -> dict:
        response = self.api(method, url, open_id, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def wait(self, job) -> dict:
        deadline = time.monotonic() + 60
        while job["status"] == "running":
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.03)
            job = self.ok("GET", f"/api/jobs/{job['id']}")
        self.assertEqual(job["status"], "done", job.get("error"))
        return job["result"]

    def folder(self, pages: int, name="chapter") -> Path:
        folder = self.root / f"{name}-{time.monotonic_ns()}"
        folder.mkdir(parents=True)
        data = self.ctx.core.run(png)
        for i in range(1, pages + 1):
            (folder / f"{i:02d}.png").write_bytes(data)
        return folder

    def chapter(self, lines, name="chapter") -> tuple[dict, list[int]]:
        """A new chapter whose pages hold these (source, translation, state) lines: (summary, line ids)."""
        summary = self.wait(self.ok("POST", "/api/import/run", json={"paths": [str(self.folder(len(lines), name))]}))
        pages = [p["id"] for p in summary["pages"]]

        def fill():
            project = self.ctx.host.session.project
            ids = []
            for page, rows in zip(pages, lines):
                for n, (source, target, state) in enumerate(rows):
                    y = 20 + n * 160
                    region = project.add_bubble(page, [(20, y), (380, y), (380, y + 140), (20, y + 140)])
                    project.update_bubble(replace(region, source=source, speaker="甲", listener="乙"))
                    region = project.bubbles(page)[n]
                    if target:
                        region = project.set_translation(region, target, state, "zh-Hans")
                    ids.append(region.id)
            return ids
        ids = self.ctx.core.run(fill)
        self.pages = pages
        return self.ok("GET", "/api/session")["session"], ids

    def settle_scan(self, timeout=30.0):
        deadline = time.monotonic() + timeout
        while not self.ctx.scan.idle():
            self.assertLess(time.monotonic(), deadline, "the dialogue search did not finish")
            time.sleep(0.03)

    def bubble(self, page_id, ident) -> dict:
        return next(b for b in self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"] if b["id"] == ident)

    # -- 1. an edit meant for one chapter never lands in another

    def test_an_edit_made_for_an_earlier_chapter_is_refused_and_the_open_one_is_untouched(self):
        a, (a_line,) = self.chapter([[("行くぞ", "走吧", "machine")]], "A")
        b, (b_line,) = self.chapter([[("行くぞ", "走吧", "machine")]], "B")
        self.assertNotEqual(a["openId"], b["openId"])
        page = b["pages"][0]["id"]
        # The same page and line ids exist in both chapters: only the opening tells them apart.
        self.assertEqual(a["pages"][0]["id"], page)
        self.assertEqual(a_line, b_line)
        late = self.api("POST", f"/api/session/pages/{page}/edit", a["openId"],
                        json={"op": "update", "id": b_line, "fields": {"fontSize": 87}})
        self.assertEqual(late.status_code, 409)
        self.assertTrue(late.json()["stale"])
        self.assertIn("工程已经切换", late.json()["detail"])
        self.assertNotEqual(self.bubble(page, b_line)["font"]["size"], 87)
        late_text = self.api("POST", f"/api/session/pages/{page}/edit", a["openId"],
                             json={"op": "update", "id": b_line, "fields": {"translation": "A 的人工译文"},
                                   "expect": {"translation": "走吧"}})
        self.assertEqual(late_text.status_code, 409)
        self.assertEqual(self.bubble(page, b_line)["translation"], "走吧")
        # Made for the chapter open now, it goes through.
        self.ok("POST", f"/api/session/pages/{page}/edit", b["openId"],
                json={"op": "update", "id": b_line, "fields": {"fontSize": 87}})
        self.assertEqual(self.bubble(page, b_line)["font"]["size"], 87)
        # Opening the chapter that is already open keeps its opening (nothing to refuse).
        again = self.ok("POST", "/api/projects/open", json={"path": b["path"]})
        self.assertEqual(again["openId"], b["openId"])
        # Closing it ends the opening too.
        self.ok("POST", "/api/session/close")
        self.assertEqual(self.api("GET", f"/api/session/pages/{page}", b["openId"]).status_code, 409)

    def test_the_chapter_is_checked_when_the_work_runs_not_when_it_arrives(self):
        a, (line,) = self.chapter([[("行くぞ", "走吧", "machine")]], "A")
        b, _ = self.chapter([[("行くぞ", "走吧", "machine")]], "B")
        self.ok("POST", "/api/projects/open", json={"path": a["path"]})
        a_open = self.ok("GET", "/api/session")["session"]["openId"]
        core, host, editor = self.ctx.core, self.ctx.host, self.ctx.editor
        page = a["pages"][0]["id"]
        gate = threading.Event()
        core.submit(gate.wait, 10)                       # the core thread is busy
        opening = core.submit(host.open_path, b["path"])  # B is opened first ...
        marker = EXPECTED_OPEN.set(a_open)
        try:                                             # ... then an edit made in A arrives
            edit = core.submit(editor.mutate, page, "update", {"id": line, "fields": {"translation": "A 的译文"},
                                                                "expect": {"translation": "走吧"}})
        finally:
            EXPECTED_OPEN.reset(marker)
        gate.set()
        opening.result(10)
        with self.assertRaises(StaleOpen):
            edit.result(10)
        self.assertEqual(self.bubble(page, line)["translation"], "走吧")

    def test_pages_for_the_open_chapter_are_not_imported_into_another_one(self):
        a, _ = self.chapter([[("一", "", "empty")]], "A")
        self.chapter([[("二", "", "empty")]], "B")
        job = self.api("POST", "/api/import/run", a["openId"],
                       json={"paths": [str(self.folder(1, "more"))], "intoCurrent": True}).json()
        deadline = time.monotonic() + 30
        while job["status"] == "running":
            self.assertLess(time.monotonic(), deadline, "the refused import never ended")
            time.sleep(0.03)
            job = self.ok("GET", f"/api/jobs/{job['id']}")
        self.assertEqual(job["status"], "error")
        self.assertIn("工程已经切换", job["error"])
        self.assertEqual(len(self.ok("GET", "/api/session")["session"]["pages"]), 1)

    # -- 2. a refused save is never made final

    def test_a_write_to_the_chapter_that_names_no_opening_is_refused(self):
        b, (line,) = self.chapter([[("行くぞ", "走吧", "machine")]], "B")
        page = b["pages"][0]["id"]
        for missing in ("", "   "):
            refused = self.api("POST", f"/api/session/pages/{page}/edit", missing,
                               json={"op": "update", "id": line, "fields": {"fontSize": 87}})
            self.assertEqual(refused.status_code, 409, refused.text)
            self.assertTrue(refused.json()["stale"])
            self.assertIn("没有说明", refused.json()["detail"])
        for url, body in (("/api/session/undo", None), ("/api/translate/stop", None), ("/api/review/close", None),
                          ("/api/sizes", {"pageIds": [page]})):
            self.assertEqual(self.api("POST", url, "", json=body).status_code, 409, url)
        into = self.api("POST", "/api/import/run", "", json={"paths": [str(self.folder(1, "more"))], "intoCurrent": True})
        self.assertEqual(into.status_code, 409)
        self.assertNotEqual(self.bubble(page, line)["font"]["size"], 87)
        self.assertEqual(len(self.ok("GET", "/api/session")["session"]["pages"]), 1)
        # Reading, preferences, opening and closing chapters name no opening.
        self.assertEqual(self.api("GET", f"/api/session/pages/{page}", "").status_code, 200)
        self.assertEqual(self.api("PUT", "/api/prefs", "", json={}).status_code, 200)
        self.assertEqual(self.api("POST", "/api/projects/open", "", json={"path": b["path"]}).status_code, 200)
        # Naming the opening open now, the same write goes through.
        self.ok("POST", f"/api/session/pages/{page}/edit", b["openId"],
                json={"op": "update", "id": line, "fields": {"fontSize": 87}})
        self.assertEqual(self.bubble(page, line)["font"]["size"], 87)
        # Closing names the opening it closes too: none (or an earlier one) closes nothing.
        self.assertEqual(self.api("POST", "/api/session/close", "").status_code, 409)
        self.assertEqual(self.api("POST", "/api/session/close", "earlier").status_code, 409)
        self.assertIsNotNone(self.ok("GET", "/api/session")["session"])
        self.assertEqual(self.api("POST", "/api/session/close", b["openId"]).status_code, 200)
        self.assertEqual(self.api("POST", "/api/session/close", "").status_code, 200, "nothing open: nothing to name")

    # -- 2. a typed change never overwrites text changed elsewhere

    def test_a_typed_change_over_a_line_changed_elsewhere_is_refused_with_both_versions(self):
        a, (line,) = self.chapter([[("行くぞ", "old", "machine")]], "A")
        page = a["pages"][0]["id"]
        url = f"/api/session/pages/{page}/edit"

        def elsewhere():   # another window, through its own connection to the file
            from storage import Project
            other = Project.open(Path(a["path"]))
            try:
                region = next(b for b in other.bubbles(page) if b.id == line)
                other.set_translation(region, "OTHER NEW", "manual", "zh-Hans")
            finally:
                other.close()
        self.ctx.core.run(elsewhere)
        clash = self.api("POST", url, json={"op": "update", "id": line, "fields": {"translation": "old revised"},
                                            "expect": {"translation": "old"}})
        self.assertEqual(clash.status_code, 409, clash.text)
        self.assertEqual(clash.json()["conflict"], {"translation": "OTHER NEW"})
        self.assertIn("别处改过", clash.json()["detail"])
        self.assertEqual(self.bubble(page, line)["translation"], "OTHER NEW")
        # Kept on purpose (the page now names the newer text it replaces), it is saved.
        self.ok("POST", url, json={"op": "update", "id": line, "fields": {"translation": "old revised"},
                                   "expect": {"translation": "OTHER NEW"}})
        self.assertEqual(self.bubble(page, line)["translation"], "old revised")
        # Typing on in one window: each save names the text the one before left; none is refused.
        for before, after in (("old revised", "old revised!"), ("old revised!", "old revised!!")):
            self.ok("POST", url, json={"op": "update", "id": line, "fields": {"translation": after},
                                       "expect": {"translation": before}})
        self.assertEqual(self.bubble(page, line)["translation"], "old revised!!")
        # Names are saved trimmed, and compared trimmed; fields not typed are not checked.
        self.ok("POST", url, json={"op": "update", "id": line, "fields": {"speaker": " 丙 "}, "expect": {"speaker": "甲 "}})
        self.ok("POST", url, json={"op": "update", "id": line, "fields": {"speaker": "丁"},
                                   "expect": {"speaker": " 丙", "translation": "stale, not typed"}})
        self.assertEqual(self.bubble(page, line)["speaker"], "丁")
        # A change of words that names nothing it replaces is refused, whatever sent it; a font
        # change has no words to check.
        for fields in ({"translation": "no expect"}, {"source": "no expect", "fontSize": 50}):
            blind = self.api("POST", url, json={"op": "update", "id": line, "fields": fields})
            self.assertEqual(blind.status_code, 400, blind.text)
            self.assertIn("没有说明改之前的内容", blind.json()["detail"])
        partly = self.api("POST", url, json={"op": "update", "id": line, "fields": {"translation": "x", "source": "y"},
                                             "expect": {"translation": "old revised!!"}})
        self.assertEqual(partly.status_code, 400)
        self.assertEqual(self.bubble(page, line)["translation"], "old revised!!")
        self.ok("POST", url, json={"op": "update", "id": line, "fields": {"fontSize": 50}})

    def test_making_final_names_the_wording_and_an_unsaved_one_is_refused(self):
        _summary, (line,) = self.chapter([[("行くぞ", "我们走吧！", "machine")]])
        page = self.pages[0]
        refused = self.api("POST", f"/api/session/pages/{page}/edit",
                           json={"op": "confirm", "id": line, "text": "你是魔王", "source": "行くぞ"})
        self.assertEqual(refused.status_code, 400)
        self.assertIn("没有保存成功", refused.json()["detail"])
        self.assertEqual(self.bubble(page, line)["status"], "machine")
        done = self.ok("POST", f"/api/session/pages/{page}/edit", json={"op": "confirm", "id": line, "text": "我们走吧！",
                                                                         "source": "行くぞ"})
        self.assertEqual(done["confirmed"], 1)

    # -- 3. 整章校对 never overwrites a newer line

    def test_review_shows_a_line_changed_elsewhere_and_refuses_a_draft_over_the_older_one(self):
        _summary, (first, second) = self.chapter([[("一つ", "一", "machine")], [("二つ", "二", "machine")]])
        review = self.wait(self.ok("POST", "/api/review/scan"))
        line = {row["id"]: row for row in review["lines"]}
        old_base = line[second]["base"]
        # Another window rewrites page two.
        self.ok("POST", f"/api/session/pages/{self.pages[1]}/edit",
                json={"op": "update", "id": second, "fields": {"translation": "外部新稿"}, "expect": {"translation": "二"}})
        review = self.ok("POST", "/api/review/save", json={"id": first, "base": line[first]["base"], "text": "一"})
        fresh = next(row for row in review["lines"] if row["id"] == second)
        self.assertEqual(fresh["target"], "外部新稿", "the newer text is shown with its own base")
        self.assertNotEqual(fresh["base"], old_base)
        stale = self.api("POST", "/api/review/save", json={"id": second, "base": old_base, "text": "二"})
        self.assertEqual(stale.status_code, 400)
        self.assertIn("已经变化", stale.json()["detail"])
        self.assertEqual(self.bubble(self.pages[1], second)["translation"], "外部新稿")
        review = self.ok("POST", "/api/review/save", json={"id": second, "base": fresh["base"], "text": "外部新稿"})
        saved = next(row for row in review["lines"] if row["id"] == second)
        self.assertEqual(saved["target"], "外部新稿")

    # -- 1b. a translation plan belongs to its chapter

    def test_a_translation_plan_is_never_carried_into_another_chapter(self):
        self.chapter([[("行くぞ", "", "empty")]], "A")
        plan = self.ok("POST", "/api/translate/plan", json={"scope": "chapter", "language": "zh-Hans"})
        self.assertTrue(plan["planId"])
        self.chapter([[("行くぞ", "", "empty")]], "B")
        for method, url, body in (("GET", f"/api/translate/plans/{plan['planId']}/preview", None),
                                  ("POST", "/api/translate/start", {"planId": plan["planId"], "replies": ["{}"]})):
            response = self.api(method, url, json=body) if body else self.api(method, url)
            self.assertEqual(response.status_code, 404, response.text)
            self.assertIn("翻译设置已过期", response.json()["detail"])

    def test_text_only_sends_no_pictures(self):
        self.chapter([[("行くぞ", "", "empty")]])
        plan = self.ok("POST", "/api/translate/plan", json={"scope": "chapter", "language": "zh-Hans",
                                                             "channel": "api", "textOnly": True})
        self.assertTrue(plan["textOnly"])
        self.assertEqual(plan["pictures"], 0)

    # -- 4. pictures sent with a translation stay local

    def test_a_region_picture_never_shows_the_whole_page(self):
        cases = [
            (670, 720, (170, 170, 510, 550)),     # the 核查 case: a large region in a small page
            (1000, 1400, (400, 600, 460, 640)),   # a small caption
            (1000, 1400, (0, 0, 80, 300)),        # text on the edge
            (400, 300, (100, 100, 150, 130)),     # a small page
            (1600, 900, (100, 700, 1500, 880)),   # a wide band of text
        ]
        for width, height, (x0, y0, x1, y1) in cases:
            points = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            box = crop_box(width, height, points)
            if box is None:
                continue
            cx0, cy0, cx1, cy1 = box
            with self.subTest(size=(width, height), region=(x0, y0, x1, y1)):
                self.assertLessEqual((cx1 - cx0) * (cy1 - cy0), MAX_SHARE * width * height)
                self.assertLessEqual(cx1 - cx0, max(x1 - x0 + 48, MAX_SPAN * width) + 1)
                self.assertFalse(cx0 == 0 and cy0 == 0 and cx1 == width and cy1 == height)
                self.assertTrue(cx0 <= x0 and cy0 <= y0 and cx1 >= min(x1, width) and cy1 >= min(y1, height),
                                "the region itself is always in the picture")
        # The 核查 case decoded: smaller than the page, no page corner in it.
        image = np.full((720, 670, 3), 255, np.uint8)
        data = region_picture(image, [(170, 170), (510, 170), (510, 550), (170, 550)])
        import base64
        decoded = cv2.imdecode(np.frombuffer(base64.b64decode(data.split(",", 1)[1]), np.uint8), cv2.IMREAD_COLOR)
        self.assertLess(decoded.shape[0] * decoded.shape[1], 0.5 * 720 * 670)
        # A region covering most of the page is not pictured at all.
        self.assertIsNone(region_picture(image, [(20, 20), (650, 20), (650, 700), (20, 700)]))

    # -- 5. pages asked for are searched even while a run winds down

    def test_pages_added_while_the_search_is_stopping_are_searched_afterwards(self):
        summary, _ = self.chapter([[], [], []])
        pages = [p["id"] for p in summary["pages"]]
        finder = FakeFinder(delay=0.3)
        with mock.patch.object(auto_dialogue, "shared_finder", return_value=finder), \
                mock.patch.object(auto_dialogue, "missing_models", return_value=[]):
            started = self.ok("POST", "/api/session/scan", json={"pages": pages[:2]})
            time.sleep(0.1)
            self.assertTrue(self.ok("POST", "/api/session/scan/stop", json={"token": started["scan"]["token"]})["cancelled"])
            later = self.ok("POST", "/api/session/scan", json={"pages": [pages[2]]})
            self.assertTrue(later["queued"])
            self.assertIn("结束后自动开始", later["message"])
            self.settle_scan()
        found = self.ok("GET", f"/api/session/pages/{pages[2]}")["bubbles"]
        self.assertEqual([b["source"] for b in found], ["テスト"])

    def test_pages_of_a_new_chapter_are_searched_after_the_old_chapters_run_ends(self):
        a, _ = self.chapter([[], [], []], "A")
        finder = FakeFinder(delay=0.3)
        with mock.patch.object(auto_dialogue, "shared_finder", return_value=finder), \
                mock.patch.object(auto_dialogue, "missing_models", return_value=[]):
            self.ok("POST", "/api/session/scan", json={"pages": None})
            time.sleep(0.1)
            b, _ = self.chapter([[]], "B")                # opening B cancels A's run
            b_page = b["pages"][0]["id"]
            started = self.ok("POST", "/api/session/scan", json={"pages": [b_page]})
            self.assertTrue(started["queued"] or started["scan"]["running"])
            self.settle_scan()
            state = self.ok("GET", "/api/session/scan")
        self.assertNotIn("已停止", state["message"], "A's stop is not reported in B")
        self.assertEqual([b["source"] for b in self.ok("GET", f"/api/session/pages/{b_page}")["bubbles"]], ["テスト"])

    # -- 6. a stop stops only the run it means

    def test_a_stop_stops_only_the_run_of_its_opening_and_token(self):
        a, _ = self.chapter([[]], "A")
        b, _ = self.chapter([[], [], []], "B")
        pages = [p["id"] for p in b["pages"]]
        finder = FakeFinder(delay=0.4)
        with mock.patch.object(auto_dialogue, "shared_finder", return_value=finder), \
                mock.patch.object(auto_dialogue, "missing_models", return_value=[]):
            # Nothing running: a stop made in an earlier opening is still refused, not "done".
            self.assertEqual(self.api("POST", "/api/session/scan/stop", a["openId"], json={}).status_code, 409)
            self.assertEqual(self.api("POST", "/api/translate/stop", a["openId"], json={}).status_code, 409)
            first = self.ok("POST", "/api/session/scan", json={"pages": pages[:1]})["scan"]["token"]
            self.settle_scan()
            second = self.ok("POST", "/api/session/scan", json={"pages": pages})["scan"]["token"]
            self.assertNotEqual(first, second)
            time.sleep(0.1)
            # A late stop from chapter A, one with no run named, one meant for B's earlier run.
            for opening, body, status in ((a["openId"], {"token": second}, 409), (b["openId"], {}, 400),
                                          (b["openId"], {"token": first}, 409), ("", {"token": second}, 409)):
                refused = self.api("POST", "/api/session/scan/stop", opening, json=body)
                self.assertEqual(refused.status_code, status, (body, refused.text))
                self.assertFalse(self.ok("GET", "/api/session/scan")["cancelled"])
            # The stop B's page makes for the run it sees stops it.
            self.assertTrue(self.ok("POST", "/api/session/scan/stop", b["openId"], json={"token": second})["cancelled"])
            self.settle_scan()
        self.assertLess(finder.calls, 1 + len(pages))

    def test_a_cancel_sent_while_the_page_is_still_being_read_stops_that_processing(self):
        summary, _ = self.chapter([[]], "裁边")
        page = summary["pages"][0]["id"]
        url = f"/api/session/pages/{page}"
        version = self.ok("GET", url)["page"]["version"]
        reading, release = threading.Event(), threading.Event()
        source = self.ctx.pages.source

        def slow_source(*args):
            reading.set()
            release.wait(10)
            return source(*args)

        answer = {}
        body = {"version": version, "margins": {"left": 20}, "run": "run-early"}
        with mock.patch.object(self.ctx.pages, "source", side_effect=slow_source):
            worker = threading.Thread(target=lambda: answer.update(r=self.api("POST", url + "/prepare", json=body)))
            worker.start()
            self.assertTrue(reading.wait(10))
            # 取消 right after 应用, while the page is still being read: the run is already there.
            for token, status in (("", 400), ("another-run", 409)):
                self.assertEqual(self.api("POST", "/api/prepare/cancel", json={"token": token}).status_code, status)
            stopped = self.ok("POST", "/api/prepare/cancel", json={"token": "run-early"})
            self.assertEqual((stopped["running"], stopped["cancelling"], stopped["run"]), (True, True, "run-early"))
            release.set()
            worker.join(10)
        self.assertEqual(answer["r"].status_code, 409, answer["r"].text)
        self.assertIn("已取消", answer["r"].json()["detail"])
        self.assertEqual(self.ok("GET", url)["page"]["version"], version, "nothing was stored")
        self.assertFalse(self.ok("GET", "/api/prepare")["running"])
        # The next processing of the page goes through as usual.
        self.assertIn("处理版已保存", self.ok("POST", url + "/prepare", json={**body, "run": "run-next"})["message"])
        self.assertNotEqual(self.ok("GET", url)["page"]["version"], version)

    def test_importing_a_series_searches_the_chapter_it_opens_on(self):
        series = self.root / f"作品-{time.monotonic_ns()}"
        data = self.ctx.core.run(png)
        for chapter in ("第1话", "第2话"):
            (series / chapter).mkdir(parents=True)
            (series / chapter / "01.png").write_bytes(data)
        finder = FakeFinder(delay=0.05)
        self.ok("PUT", "/api/prefs", json={"autoFind": True})
        try:
            with mock.patch.object(auto_dialogue, "shared_finder", return_value=finder), \
                    mock.patch.object(auto_dialogue, "missing_models", return_value=[]), \
                    mock.patch.object(session_host, "models_available", return_value=True):
                plan = self.ok("POST", "/api/import/plan", json={"paths": [str(series)]})
                self.assertEqual(plan["kind"], "series")
                summary = self.wait(self.ok("POST", "/api/import/run", json={"paths": [str(series)]}))
                self.assertTrue(summary["added"])
                self.assertIn("第 1 章自动找对白", summary["notice"])
                self.settle_scan()
        finally:
            self.ok("PUT", "/api/prefs", json={"autoFind": False})
        self.assertEqual(finder.calls, 1)
        page = summary["pages"][0]["id"]
        self.assertEqual([b["source"] for b in self.ok("GET", f"/api/session/pages/{page}")["bubbles"]], ["テスト"])


if __name__ == "__main__":
    unittest.main()
