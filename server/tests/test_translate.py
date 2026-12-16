"""Translation (Phase 3a): the dialog's plan and words, WorkBuddy batches, the API run, stop, keys."""
from __future__ import annotations

import json
import threading
import time
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from PySide6 import QtCore

import home_view
import secret_store
from server.app import AppContext, create_app
from server.prefs import Folders
from server.tests.test_editor import png
from server.tests.support import PageClient, update

TOKEN = "translate-token-789"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SECRET = "sk-test-not-a-real-key-0123"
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


def answer(ids, family="ChillRoundF"):
    return {"translations": [{"id": key, "text": f"译文 {key}", "speaker": "", "listener": "",
                              "lettering": {"tone": "平静", "style": "dialogue", "weight": "normal",
                                            "size_percent": 100, "family": family,
                                            "font_reason": "平静的熟人对白。"}} for key in ids]}


class FakeModel(BaseHTTPRequestHandler):
    """A chat-completions service on 127.0.0.1 that answers every requested id, after a pause."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        last = body["messages"][-1]["content"]          # text, or text parts followed by page pictures
        ids = json.loads(last[0]["text"] if isinstance(last, list) else last)["target_ids"]
        self.server.seen.append((ids, self.headers.get("Authorization")))
        time.sleep(self.server.delay)
        reply = answer(ids)
        if self.server.check:                            # the model doubts the first line's reading
            reply["translations"][0]["source_check"] = self.server.check
        envelope = {"choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)},
                                 "finish_reason": "stop"}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
        data = json.dumps(envelope).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        """GET /v1/models: an OpenAI-style list with one embedding model and one Gemini-style name."""
        auth = self.headers.get("Authorization")
        self.server.seen.append(("models", auth))
        if not self.path.startswith("/v1/"):
            status, payload = 404, {"error": "not found"}
        elif self.server.need_key and not auth:
            status, payload = 401, {"error": "no key"}
        else:
            status, payload = 200, {"object": "list", "data": [
                {"id": "zeta-chat"}, {"id": "Alpha-Pro"}, {"id": "text-embedding-3"}, {"id": "models/gemini-x-flash"},
                {"id": "zeta-chat"}]}
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class TranslateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.root = root
        cls.ctx = AppContext.create(folders=Folders(root / "projects", root / "data" / "library.sqlite3"),
                                    token=TOKEN, web_root=None)
        cls.client = PageClient(create_app(cls.ctx), cls.ctx)
        cls.client.request("PUT", "/api/prefs", headers=AUTH, json={"autoFind": False})
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        cls.server.seen, cls.server.delay, cls.server.need_key, cls.server.check = [], 0.0, False, None
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.endpoint = f"http://127.0.0.1:{cls.server.server_address[1]}/v1"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.client.close()
        cls.ctx.close()
        cls.tmp.cleanup()

    def setUp(self):
        self.server.seen.clear()
        self.server.delay = 0.0
        self.server.check = None
        # Each test starts like a first translation on this computer.
        QtCore.QSettings("ComicWorkbench", "Translation").clear()
        self.ctx.translation.session_text = self.ctx.translation.session_image = None

    def tearDown(self):
        self.ctx.translation.cancel()
        self.ctx.core.run(self.ctx.host.close)

    def api(self, method, url, **kwargs):
        return self.client.request(method, url, headers=AUTH, **kwargs)

    def ok(self, method, url, **kwargs) -> dict:
        response = self.api(method, url, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def chapter(self, lines=((("Good morning.",), ("Nice work.", "Come on.")))) -> list[list[int]]:
        """A chapter whose pages hold these source lines; returns the bubble ids per page."""
        folder = self.root / f"pages-{time.monotonic_ns()}"
        folder.mkdir()
        data = self.ctx.core.run(png)
        for i in range(1, len(lines) + 1):
            (folder / f"{i:02d}.png").write_bytes(data)
        job = self.ok("POST", "/api/import/run", json={"paths": [str(folder)]})
        while job["status"] == "running":
            time.sleep(0.03)
            job = self.ok("GET", f"/api/jobs/{job['id']}")
        pages = [p["id"] for p in job["result"]["pages"]]

        def fill():
            project = self.ctx.host.session.project
            ids = []
            for page, sources in zip(pages, lines):
                row = []
                for n, text in enumerate(sources):
                    y = 20 + n * 120
                    region = project.add_bubble(page, [(20, y), (200, y), (200, y + 90), (20, y + 90)])
                    project.update_bubble(replace(region, source=text))
                    row.append(region.id)
                ids.append(row)
            return ids
        self.pages = pages
        return self.ctx.core.run(fill)

    def plan(self, **body) -> dict:
        return self.ok("POST", "/api/translate/plan", json={"pageId": self.pages[0], "language": "zh-Hans", **body})

    def wait(self) -> dict:
        self.assertTrue(self.ctx.translation.join(20))
        state = self.ok("GET", "/api/translate")
        self.assertFalse(state["running"])
        return state

    # -- the dialog

    def test_settings_start_from_the_desktop_defaults_and_offer_four_tiers(self):
        settings = self.ok("GET", "/api/translate/settings")
        self.assertEqual((settings["tier"], settings["channel"], settings["language"]), ("quick", "workbuddy", "zh-Hans"))
        self.assertEqual(settings["endpoint"], "http://127.0.0.1:11434/v1")
        self.assertEqual([t["key"] for t in settings["tiers"]], ["quick", "standard", "fine", "generative"])
        self.assertTrue(all(t["description"] for t in settings["tiers"]))
        self.assertIn({"label": "简体中文", "value": "zh-Hans"}, settings["languages"])
        self.assertFalse(settings["known"])

    def test_plan_counts_batches_and_speaks_the_dialogs_words(self):
        ids = self.chapter()
        chapter = self.plan(scope="chapter", tier="quick", channel="workbuddy")
        self.assertEqual((chapter["targets"], chapter["batches"]), (3, 2))     # quick: one batch per page
        self.assertIn("待翻译 3 句，分 2 批", chapter["count"])
        self.assertIn("按 N 框出漏掉的对白", chapter["count"])
        self.assertEqual(chapter["ok"], "下一步 · 复制提示")
        self.assertIn("无需 API 密钥", chapter["destination"])
        self.assertEqual(chapter["summary"], "快翻 · 简体中文 · WorkBuddy 桌面对话")
        fine = self.plan(scope="chapter", tier="fine", channel="workbuddy")
        self.assertEqual(fine["batches"], 1)                                     # fine: the whole chapter at once
        page = self.plan(scope="page", tier="standard", channel="api", endpoint=self.endpoint, model="test-model")
        self.assertEqual((page["targets"], page["ok"]), (1, "发送并翻译"))
        self.assertIn(f"127.0.0.1:{self.server.server_address[1]}", page["destination"])
        self.assertNotIn("/v1", page["destination"])                             # host and port only
        missing = self.plan(scope="chapter", channel="api", endpoint=self.endpoint, model="")
        self.assertEqual((missing["ok"], missing["invalid"]), ("填写模型", "model"))
        remote = self.plan(scope="chapter", channel="api", endpoint="http://example.com/v1", model="m")
        self.assertEqual(remote["invalid"], "endpoint")
        selected = self.plan(scope="selected", selectedId=ids[0][0], channel="workbuddy")
        self.assertEqual(selected["targets"], 1)
        nothing = self.plan(scope="selected", selectedId=None)
        self.assertEqual(nothing["scope"], "page")                               # no selection: the page
        generative = self.plan(scope="chapter", tier="generative", channel="workbuddy")
        self.assertTrue(generative["showImage"])
        self.assertIn("待处理 3 个气泡", generative["count"])
        preview = self.ok("GET", f"/api/translate/plans/{chapter['planId']}/preview")["items"]
        self.assertEqual(len(preview), 2)
        self.assertIn("仅在对话回复", preview[0]["content"])

    def test_a_plans_contents_change_when_what_it_would_send_changes(self):
        """H-03: the sheet compares what it showed with what a click would send, not the button's words."""
        ids = self.chapter((("Good morning.", ""),))
        form = dict(scope="chapter", tier="quick", channel="api", endpoint=self.endpoint, model="test-model")
        first = self.plan(**form)
        self.assertEqual((first["targets"], first["ok"]), (1, "发送并翻译"))
        self.assertTrue(first["contents"])
        again = self.plan(**form)
        self.assertNotEqual(again["planId"], first["planId"])
        self.assertEqual(again["contents"], first["contents"])          # the same lines: the same contents

        def give_source():
            project = self.ctx.host.session.project
            bubble = next(b for b in project.bubbles(self.pages[0]) if b.id == ids[0][1])
            project.update_bubble(replace(bubble, source="Second window"))
        self.ctx.core.run(give_source)                                   # another window gives line 2 a source
        later = self.plan(**form)
        self.assertEqual((later["targets"], later["ok"]), (2, "发送并翻译"))  # the button says the same
        self.assertNotEqual(later["contents"], first["contents"])

    def test_a_plans_contents_change_when_a_pictured_lines_outline_moves(self):
        """I-02: the same line, the same words, its outline moved: another picture would be sent."""
        ids = self.chapter((("Good morning.",),))

        def found():                                                   # as the finder draws it: a box
            project = self.ctx.host.session.project
            bubble = next(b for b in project.bubbles(self.pages[0]) if b.id == ids[0][0])
            project.update_bubble(replace(bubble, source_origin="ocr"))
        self.ctx.core.run(found)
        form = dict(scope="chapter", tier="quick", channel="api", endpoint=self.endpoint, model="test-model")
        first = self.plan(**form)
        self.assertGreater(first["pictures"], 0)                       # a box round lettering is pictured

        def move():
            project = self.ctx.host.session.project
            bubble = next(b for b in project.bubbles(self.pages[0]) if b.id == ids[0][0])
            project.update_bubble(replace(bubble, points=[(x, y + 40) for x, y in bubble.points]))
        self.ctx.core.run(move)
        later = self.plan(**form)
        self.assertEqual((later["targets"], later["pictures"]), (first["targets"], first["pictures"]))
        self.assertNotEqual(later["contents"], first["contents"])
        only_text = self.plan(**form, textOnly=True)                  # no pictures: the outline is not sent
        self.ctx.core.run(move)
        self.assertEqual(self.plan(**form, textOnly=True)["contents"], only_text["contents"])

    def test_a_plan_whose_pictured_outline_moved_is_neither_previewed_nor_sent(self):
        """J-02: previewed (or confirmed) with one outline, moved elsewhere before the send: the
        preview and the send both refuse (412) and nothing reaches the model; planned again, it goes."""
        ids = self.chapter((("Good morning.",),))

        def found():
            project = self.ctx.host.session.project
            bubble = next(b for b in project.bubbles(self.pages[0]) if b.id == ids[0][0])
            project.update_bubble(replace(bubble, source_origin="ocr"))
        self.ctx.core.run(found)
        form = dict(scope="chapter", tier="quick", channel="api", endpoint=self.endpoint, model="test-model")
        plan = self.plan(**form)
        self.assertGreater(plan["pictures"], 0)
        self.ok("GET", f"/api/translate/plans/{plan['planId']}/preview")

        def move(dy):
            project = self.ctx.host.session.project
            bubble = next(b for b in project.bubbles(self.pages[0]) if b.id == ids[0][0])
            project.update_bubble(replace(bubble, points=[(x, y + dy) for x, y in bubble.points]))
        self.ctx.core.run(lambda: move(60))
        self.assertEqual(self.api("GET", f"/api/translate/plans/{plan['planId']}/preview").status_code, 412)
        self.ctx.core.run(lambda: move(-60))                         # back where it was previewed
        moved = self.plan(**form)
        self.ctx.core.run(lambda: move(60))                          # moved after this plan's preview
        refused = self.api("POST", "/api/translate/start", json={"planId": moved["planId"], "key": "k"})
        self.assertEqual(refused.status_code, 412, refused.text)
        self.assertIn("重新整理", refused.json()["detail"])
        self.assertFalse(self.ctx.translation.running())
        self.assertEqual([s for s in self.server.seen if s[0] != "models"], [])
        again = self.plan(**form)                                    # planned anew: it goes
        self.ok("POST", "/api/translate/start", json={"planId": again["planId"], "key": "k"})
        self.assertEqual(self.wait().get("error") or "", "")
        self.assertEqual([s[0] for s in self.server.seen if s[0] != "models"], [ids[0]])

    def test_a_run_never_sends_a_picture_of_an_outline_moved_after_it_was_planned(self):
        """J-02, at the batch: the outline moved between the plan and the batch going out."""
        from translation_jobs import run_translation
        from translation_context import build_requests
        ids = self.chapter((("Good morning.",),))

        def check():
            project = self.ctx.host.session.project
            bubble = next(b for b in project.bubbles(self.pages[0]) if b.id == ids[0][0])
            project.update_bubble(replace(bubble, source_origin="ocr"))
            request = build_requests(project, project.translation_metadata(), ids[0], "quick", "zh-Hans")[0]
            self.assertEqual([o[0] for o in request.outlines], ids[0])
            bubble = next(b for b in project.bubbles(self.pages[0]) if b.id == ids[0][0])
            project.update_bubble(replace(bubble, points=[(x + 30, y) for x, y in bubble.points]))
            plan = mock.Mock(targets={ids[0][0]: bubble}, requests=[request], scope="chapter", tier="quick",
                             language="zh-Hans", skipped=0)
            config = mock.Mock(model="m")
            record = run_translation(project, plan, config, lambda *_: None, pictures=True)
            self.assertEqual((record["status"], record["requests"]), ("failed", 0))
            self.assertIn("截图", record["error"])
        self.ctx.core.run(check)
        self.assertEqual([s for s in self.server.seen if s[0] != "models"], [])

    def test_a_lettering_only_plan_is_not_sent_once_the_chapter_notes_changed(self):
        """K-04: 生成式嵌字 with every line translated (no text batch): the chapter summary changed
        after the preview stops the send (412) and nothing reaches the image service; a run whose
        prompt changed between the plan and the image is skipped, not sent."""
        from generative_jobs import run_ink
        ids = self.chapter((("Good morning.",),))

        def translated():
            project = self.ctx.host.session.project
            bubble = next(b for b in project.bubbles(self.pages[0]) if b.id == ids[0][0])
            project.update_bubble(replace(bubble, translation="早上好。", translation_state="edited",
                                          translation_language="zh-Hans"))
            project.save_translation_metadata({**project.translation_metadata(), "chapter_summary": "Original A"})
        self.ctx.core.run(translated)
        form = dict(scope="chapter", tier="generative", channel="api", endpoint=self.endpoint, model="test-model",
                    imageEndpoint=self.endpoint, imageModel="test-image")
        plan = self.plan(**form)
        self.assertEqual(plan["batches"], 0)
        shown = self.ok("GET", f"/api/translate/plans/{plan['planId']}/preview")["items"]
        self.assertTrue(any("Original A" in item["content"] for item in shown))

        def summary(text):
            project = self.ctx.host.session.project
            project.save_translation_metadata({**project.translation_metadata(), "chapter_summary": text})
        self.ctx.core.run(lambda: summary("Updated B"))
        refused = self.api("POST", "/api/translate/start", json={"planId": plan["planId"], "key": SECRET,
                                                                 "imageKey": SECRET, "remember": False})
        self.assertEqual(refused.status_code, 412, refused.text)
        self.assertFalse(self.ctx.translation.running())
        self.assertEqual(self.server.seen, [])
        self.assertNotEqual(self.plan(**form)["contents"], plan["contents"])

        def changed_before_the_image():
            project = self.ctx.host.session.project
            bubble = next(b for b in project.bubbles(self.pages[0]) if b.id == ids[0][0])
            text_plan = mock.Mock(targets={}, language="zh-Hans")
            sent = []
            result = run_ink(project, [bubble], text_plan, mock.Mock(model="m"), lambda *_: None,
                             generate=lambda *a: sent.append(a), prompts={bubble.id: "the prompt previewed"})
            self.assertEqual((result["skipped"], sent), (1, []))
            self.assertIn("图像提示在确认后变了", result["errors"][0])
        self.ctx.core.run(changed_before_the_image)

    def test_a_workbuddy_exchange_keeps_its_plan_while_another_window_plans(self):
        """J-08: replies checked against an exchange's plan still go after another window planned
        its settings many times over (one plan per typing pause)."""
        ids = self.chapter((("Good morning.",),))
        plan = self.plan(scope="chapter", tier="quick", channel="workbuddy", redo=True)
        self.ok("GET", f"/api/translate/plans/{plan['planId']}/batches")
        reply = json.dumps(answer(ids[0]), ensure_ascii=False)
        self.assertTrue(self.ok("POST", f"/api/translate/plans/{plan['planId']}/check",
                                json={"index": 0, "text": reply})["ok"])
        for n in range(13):                                          # another window types a model name
            self.plan(scope="chapter", tier="quick", channel="api", endpoint=self.endpoint, model="m" * (n + 1))
        self.ok("POST", "/api/translate/start", json={"planId": plan["planId"], "replies": [reply]})
        self.assertEqual(self.wait().get("error") or "", "")

    def test_workbuddy_batches_check_each_reply_and_save_everything_at_once(self):
        ids = self.chapter()
        plan = self.plan(scope="chapter", tier="quick", channel="workbuddy")
        batches = self.ok("GET", f"/api/translate/plans/{plan['planId']}/batches")["batches"]
        self.assertEqual([b["count"] for b in batches], [1, 2])
        self.assertIn("第 1 / 2 批", batches[0]["label"])
        bad = self.ok("POST", f"/api/translate/plans/{plan['planId']}/check", json={"index": 0, "text": "好的"})
        self.assertFalse(bad["ok"])
        self.assertIn("JSON", bad["error"])
        wrong = json.dumps(answer(ids[1]), ensure_ascii=False)                  # the other batch's reply
        self.assertFalse(self.ok("POST", f"/api/translate/plans/{plan['planId']}/check",
                                 json={"index": 0, "text": wrong})["ok"])
        replies = [json.dumps(answer(ids[0]), ensure_ascii=False), json.dumps(answer(ids[1]), ensure_ascii=False)]
        for index, text in enumerate(replies):
            self.assertTrue(self.ok("POST", f"/api/translate/plans/{plan['planId']}/check",
                                    json={"index": index, "text": text})["ok"])
        self.assertEqual(self.api("POST", "/api/translate/start",
                                  json={"planId": plan["planId"], "replies": replies[:1]}).status_code, 400)
        events = []
        publish = self.ctx.bus.publish
        with mock.patch.object(self.ctx.bus, "publish", side_effect=lambda k, d=None: (events.append((k, d)), publish(k, d))):
            self.ok("POST", "/api/translate/start", json={"planId": plan["planId"], "replies": replies})
            state = self.wait()
        self.assertEqual(state["error"], "")
        self.assertIn("已保存 3/3 处译文", state["detail"])
        self.assertTrue(state["continueCheck"])
        self.assertTrue(any(k == "translate" and d.get("landed") for k, d in events))
        page = self.ok("GET", f"/api/session/pages/{self.pages[1]}")
        self.assertEqual([(b["translation"], b["state"]) for b in page["bubbles"]],
                         [(f"译文 {i}", "machine") for i in ids[1]])
        runs = self.ok("GET", "/api/translate/history")["runs"]
        self.assertEqual((runs[0]["tier"], runs[0]["model"], runs[0]["saved"], runs[0]["result"]),
                         ("快翻", "WorkBuddy 桌面", "3 / 3", "完成"))
        # Used plans are gone; the settings remember the choice for next time.
        self.assertEqual(self.api("POST", "/api/translate/start", json={"planId": plan["planId"], "replies": replies})
                         .status_code, 404)
        settings = self.ok("GET", "/api/translate/settings")
        self.assertTrue(settings["known"])
        # Translated lines are skipped next time; redo takes machine drafts again.
        self.assertEqual(self.plan(scope="chapter")["targets"], 0)
        self.assertFalse(self.plan(scope="chapter")["okEnabled"])
        self.assertEqual(self.plan(scope="chapter", redo=True)["targets"], 3)

    def test_a_workbuddy_run_refused_at_its_second_batch_counts_the_first_one_saved(self):
        ids = self.chapter()
        plan = self.plan(scope="chapter", tier="quick", channel="workbuddy")
        replies = [json.dumps(answer(ids[0]), ensure_ascii=False), json.dumps(answer(ids[1]), ensure_ascii=False)]
        # The chapter changes once the first batch is saved: the second batch's check refuses it.
        import translation_jobs
        real, calls = translation_jobs.build_requests, []

        def build(*args, **kwargs):
            calls.append(1)
            if len(calls) > 2:                    # the first batch is checked twice (before and as it saves)
                raise ValueError("工程中的上下文已变化，请重新发起翻译。")
            return real(*args, **kwargs)

        with mock.patch.object(translation_jobs, "build_requests", side_effect=build):
            self.ok("POST", "/api/translate/start", json={"planId": plan["planId"], "replies": replies})
            state = self.wait()
        self.assertTrue(state["error"])
        self.assertIn("已保存 1/3 处译文", state["detail"])
        self.assertEqual((state["done"], state["total"]), (1, 2))              # the batch saved is counted
        self.assertEqual(state["linesDone"], 1)

    def test_api_run_saves_each_batch_blocks_edits_and_stops_between_batches(self):
        ids = self.chapter()
        self.server.delay = 0.6
        plan = self.plan(scope="chapter", tier="quick", channel="api", endpoint=self.endpoint, model="test-model",
                         key=SECRET)
        self.assertTrue(plan["hasKey"])
        started = self.ok("POST", "/api/translate/start", json={"planId": plan["planId"], "key": SECRET,
                                                                "remember": True})
        self.assertTrue(started["running"])
        self.assertNotIn(SECRET, json.dumps(started))
        # The desktop window greyed itself out; here edits, undo and a second run wait.
        edit = self.api("POST", f"/api/session/pages/{self.pages[0]}/edit",
                        json=update(self.client, self.pages[0], ids[0][0], {"translation": "手写"}, AUTH))
        self.assertEqual(edit.status_code, 409)
        self.assertIn("正在翻译", edit.json()["detail"])
        self.assertEqual(self.api("POST", "/api/session/undo").status_code, 409)
        self.assertEqual(self.api("POST", "/api/session/close").status_code, 409)
        deadline = time.monotonic() + 10
        while not self.server.seen:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        # The progress card's figures: lines of all, saved so far, and where the batch out is.
        running = self.ok("GET", "/api/translate")
        self.assertEqual((running["lines"], running["linesDone"]), (3, 0))
        self.assertEqual((running["batchIndex"], running["batches"]), (1, 2))
        self.assertEqual((running["batchPages"], running["batchPageId"]), ([1], self.pages[0]))
        self.assertEqual(running["batchPageIds"], [self.pages[0]])
        self.assertEqual(running["batchIds"], ids[0])
        self.assertGreater(running["batchStarted"], 0)
        self.assertLessEqual(running["runStarted"], running["batchStarted"])
        stopping = self.ok("POST", "/api/translate/stop", json={"token": running["token"]})
        self.assertIn("正在停止", stopping["message"])
        state = self.wait()
        self.assertTrue(state["stopped"])
        self.assertEqual(state["error"], "")
        self.assertIn("已停止翻译", state["detail"])
        self.assertFalse(state["continueCheck"])
        self.assertEqual((state["linesDone"], state["batchIds"]), (1, []))
        self.assertEqual((state["done"], state["total"]), (1, 2))              # the batch saved is counted
        self.assertEqual(len(self.server.seen), 1)                              # the second batch never left
        self.assertEqual(self.server.seen[0][1], f"Bearer {SECRET}")
        first = self.ok("GET", f"/api/session/pages/{self.pages[0]}")["bubbles"]
        self.assertEqual(first[0]["translation"], f"译文 {ids[0][0]}")
        second = self.ok("GET", f"/api/session/pages/{self.pages[1]}")["bubbles"]
        self.assertTrue(all(not b["translation"] for b in second))
        self.assertEqual(self.ok("GET", "/api/translate/history")["runs"][0]["status"], "partial")
        # Edits work again once it has ended.
        self.ok("POST", f"/api/session/pages/{self.pages[0]}/edit",
                json=update(self.client, self.pages[0], ids[0][0], {"translation": "手写"}, AUTH))

    def test_a_stop_during_the_last_text_batch_skips_the_lettering_and_says_so(self):
        """生成式嵌字, 停止 while the last text batch is out: the text is kept, the generated lettering
        never begins, and the run is reported stopped at the stage it reached, without 自动接续."""
        self.chapter(((("Good morning.",), ("Nice work.",))))
        self.server.delay = 0.8
        plan = self.plan(scope="chapter", tier="generative", channel="api", endpoint=self.endpoint,
                         model="test-model", key=SECRET, imageEndpoint=self.endpoint, imageModel="test-image",
                         imageKey=SECRET)
        started = self.ok("POST", "/api/translate/start", json={"planId": plan["planId"], "key": SECRET,
                                                                "imageKey": SECRET, "remember": False})
        batches = started["batches"]
        self.assertGreaterEqual(batches, 1)
        self.assertEqual(started["total"], batches + 2)              # each text batch, then two letterings
        deadline = time.monotonic() + 15
        while len(self.server.seen) < batches:                       # the last text batch is out
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        running = self.ok("GET", "/api/translate")
        self.ok("POST", "/api/translate/stop", json={"token": running["token"]})
        state = self.wait()
        self.assertTrue(state["stopped"])
        self.assertEqual(state["error"], "")
        self.assertFalse(state["continueCheck"])
        self.assertEqual((state["done"], state["total"]), (batches, batches + 2))
        self.assertIn("已停止翻译", state["detail"])
        self.assertIn("生成字层 2 处未开始", state["detail"])
        self.assertEqual(len(self.server.seen), batches)            # no image request went out
        again = self.plan(scope="chapter", tier="generative", channel="api", endpoint=self.endpoint,
                          model="test-model", imageEndpoint=self.endpoint, imageModel="test-image")
        self.assertIn("待处理 2 个气泡", again["count"])

    def test_accepting_every_suggestion_corrects_doubted_sources_as_the_run_ends(self):
        self.server.check = {"quote": "大丈天", "fix": "大丈夫", "reason": "「天」与「夫」形近。"}
        for mode, source, task in (("anomalies", "大丈天です", "doubt"), ("accept", "大丈夫です", "export")):
            with self.subTest(mode=mode):
                ids = self.chapter(lines=(("大丈天です",),))

                def read_by_machine():                   # doubts are only about machine-read text
                    project = self.ctx.host.session.project
                    project.update_bubble(replace(project.bubbles(self.pages[0])[0], source_origin="ocr"))
                self.ctx.core.run(read_by_machine)
                self.ok("PUT", "/api/prefs", json={"reviewMode": mode})
                plan = self.plan(scope="chapter", tier="quick", channel="api", endpoint=self.endpoint,
                                 model="test-model", key=SECRET)
                self.ok("POST", "/api/translate/start", json={"planId": plan["planId"], "key": SECRET})
                state = self.wait()
                self.assertEqual(state["error"], "")
                line = self.ok("GET", f"/api/session/pages/{self.pages[0]}")["bubbles"][0]
                self.assertEqual((line["id"], line["source"]), (ids[0][0], source))
                self.assertEqual(line["translation"], f"译文 {ids[0][0]}")
                workflow = self.ok("GET", "/api/session/state")["session"]["workflow"]
                self.assertEqual(workflow["task"]["action"], task)
                if mode == "accept":
                    self.assertIn("已按建议改正 1 处原文", state["detail"])
                self.ctx.core.run(self.ctx.host.close)
        self.ok("PUT", "/api/prefs", json={"reviewMode": "anomalies"})

    def test_keys_stay_on_the_server_and_are_offered_back_by_address(self):
        self.chapter()
        settings = self.ok("GET", "/api/translate/settings")
        self.assertFalse(settings["hasKey"])
        plan = self.plan(scope="chapter", channel="api", endpoint=self.endpoint, model="test-model", key=SECRET)
        self.ok("POST", "/api/translate/start", json={"planId": plan["planId"], "key": SECRET, "remember": True})
        self.wait()
        settings = self.ok("GET", "/api/translate/settings")
        self.assertNotIn(SECRET, json.dumps(settings))
        self.assertTrue(settings["hasKey"])
        self.assertEqual((settings["channel"], settings["endpoint"], settings["model"]),
                         ("api", self.endpoint, "test-model"))
        # A plan without a typed key uses the one on hand for that address, and only that address.
        self.assertTrue(self.plan(scope="chapter", redo=True, channel="api", endpoint=self.endpoint, model="m")["hasKey"])
        other = self.plan(scope="chapter", redo=True, channel="api", endpoint="http://127.0.0.1:9/v1", model="m")
        self.assertFalse(other["hasKey"])
        if secret_store.available():
            ini = (Path(_settings_dir.name) / "Translation.ini").read_text(encoding="utf-8")
            self.assertNotIn(SECRET, ini)                                         # sealed, never plain

    def test_typing_an_address_keeps_only_the_latest_plans(self):
        self.chapter()
        ids = [self.plan(scope="chapter", redo=True, channel="api", endpoint=self.endpoint[:-3] + "/v" * n, model="m")
               ["planId"] for n in range(1, 11)]
        self.assertEqual(self.api("GET", f"/api/translate/plans/{ids[0]}/batches").status_code, 404)
        self.assertEqual(len(self.ok("GET", f"/api/translate/plans/{ids[-1]}/batches")["batches"]), 2)

    def test_model_presets_fill_the_address_and_list_the_services_models(self):
        from server import model_catalog
        from translation_provider import ModelConfig, validate_config

        settings = self.ok("GET", "/api/translate/settings")
        providers = settings["providers"]
        ids = [p["id"] for p in providers]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("deepseek", ids)
        self.assertIn("claude", ids)
        for provider in providers:
            validate_config(ModelConfig(provider["endpoint"], "m", ""))               # every address is usable
            remote = not provider["local"]
            self.assertEqual(provider["endpoint"].startswith("https://"), remote, provider["id"])
            self.assertEqual(bool(provider["keySite"]), remote, provider["id"])
            for model in provider["models"]:
                self.assertTrue(model["id"] and model["note"])
        # The desktop default address is the Ollama preset; any other address is a custom API.
        self.assertEqual(model_catalog.provider_for(settings["endpoint"])["id"], "ollama")
        self.assertEqual(model_catalog.provider_for("https://API.deepseek.com/v1/")["id"], "deepseek")
        self.assertIsNone(model_catalog.provider_for(self.endpoint))

        self.chapter()
        plan = self.plan(scope="chapter", channel="api", endpoint="https://api.deepseek.com/v1", model="deepseek-flash")
        self.assertIn("模型 API · DeepSeek · deepseek-flash", plan["summary"])
        self.assertIn("api.deepseek.com", plan["destination"])
        custom = self.plan(scope="chapter", channel="api", endpoint=self.endpoint, model="test-model")
        self.assertIn("模型 API · test-model", custom["summary"])

        # The live list: sorted, chat models only, "models/" dropped, the typed key sent along.
        listed = self.ok("POST", "/api/translate/models", json={"endpoint": self.endpoint, "key": SECRET})
        self.assertEqual(listed, {"models": ["Alpha-Pro", "gemini-x-flash", "zeta-chat"], "error": ""})
        self.assertEqual(self.server.seen[-1], ("models", f"Bearer {SECRET}"))
        # No key typed: the one on hand for this address goes, and only to this address.
        self.ctx.translation.session_text = ModelConfig(self.endpoint, "test-model", "sk-kept-0001")
        self.ok("POST", "/api/translate/models", json={"endpoint": self.endpoint})
        self.assertEqual(self.server.seen[-1], ("models", "Bearer sk-kept-0001"))
        self.ctx.translation.session_text = None
        port = self.server.server_address[1]
        self.server.need_key = True
        try:
            refused = self.ok("POST", "/api/translate/models", json={"endpoint": self.endpoint})
        finally:
            self.server.need_key = False
        self.assertEqual(refused["models"], [])
        self.assertIn("请先填写 API 密钥", refused["error"])
        none = self.ok("POST", "/api/translate/models", json={"endpoint": f"http://127.0.0.1:{port}/plain"})
        self.assertIn("不提供模型列表", none["error"])
        down = self.ok("POST", "/api/translate/models", json={"endpoint": "http://127.0.0.1:9/v1"})
        self.assertIn("连不上本机模型服务", down["error"])
        bad = self.ok("POST", "/api/translate/models", json={"endpoint": "http://example.com/v1"})
        self.assertIn("HTTPS", bad["error"])                                         # never sent in the clear
        # Listing models saves nothing.
        self.assertFalse(QtCore.QSettings("ComicWorkbench", "Translation").contains("endpoint"))

    def test_translation_waits_for_a_running_scan(self):
        self.chapter()
        plan = self.plan(scope="chapter")
        with mock.patch.object(self.ctx.scan, "running", return_value=True):
            response = self.api("POST", "/api/translate/start", json={"planId": plan["planId"], "replies": []})
        self.assertEqual(response.status_code, 409)
        self.assertIn("正在找对白", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
