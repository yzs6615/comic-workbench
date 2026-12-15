"""Roles and notes (Phase 4b): 看图校对说话人与听话人, the retranslation it queues, 角色与字体建议, 章节资料."""
from __future__ import annotations

import json
import shutil
import time
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from PySide6 import QtCore

import home_view
from role_vision import parse_roles
from server.app import AppContext, create_app
from server.prefs import Folders
from server.tests.support import PageClient

TOKEN = "roles-token-456"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SAMPLE = Path(__file__).resolve().parents[2] / "样例" / "看图校对" / "排练场-看图校对.comicproj"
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


def reply_for(view, pick=lambda b: ("米娅", "阿乔")) -> str:
    rows = []
    for b in view["bubbles"]:
        speaker, listener = pick(b)
        rows.append({"id": b["id"], "offscreen": b["order"] == 1,
                     "speaker": {"name": speaker, "confidence": "high" if speaker else "unknown",
                                 "evidence": "气泡尾巴指向她。"},
                     "listener": {"name": listener, "confidence": "low" if listener else "unknown",
                                  "evidence": "两人对视。"}})
    return json.dumps({"roles": rows}, ensure_ascii=False)


class RolesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.ctx = AppContext.create(folders=Folders(cls.root / "projects", cls.root / "data" / "library.sqlite3"),
                                    token=TOKEN, web_root=None)
        cls.client = PageClient(create_app(cls.ctx), cls.ctx)
        cls.client.request("PUT", "/api/prefs", headers=AUTH, json={"autoFind": False})

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        cls.ctx.close()
        cls.tmp.cleanup()

    def setUp(self):
        QtCore.QSettings("ComicWorkbench", "Translation").clear()
        self.path = self.root / f"roles-{time.monotonic_ns()}.comicproj"
        shutil.copyfile(SAMPLE, self.path)
        session = self.ok("POST", "/api/projects/open", json={"path": str(self.path)})
        self.page = session["pages"][0]["id"]

    def tearDown(self):
        self.ctx.translation.cancel()
        self.ctx.core.run(self.ctx.roles.close)
        self.ctx.core.run(self.ctx.host.close)

    def api(self, method, url, **kwargs):
        return self.client.request(method, url, headers=AUTH, **kwargs)

    def ok(self, method, url, **kwargs) -> dict:
        response = self.api(method, url, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def refused(self, method, url, status, words, **kwargs):
        response = self.api(method, url, **kwargs)
        self.assertEqual(response.status_code, status, response.text)
        self.assertIn(words, response.json()["detail"])

    def bubbles(self):
        return self.ctx.core.run(lambda: self.ctx.host.session.project.bubbles(self.page))

    def test_room_marks_and_workbuddy_reply(self):
        view = self.ok("POST", "/api/roles/open", json={"pageId": self.page})
        self.assertEqual((view["pageNo"], view["pages"], len(view["bubbles"])), (1, 1, 7))
        self.assertEqual([b["order"] for b in view["bubbles"]], list(range(1, 8)))
        self.assertIn("米娅", view["names"])
        self.assertEqual(view["answers"], {})
        image = self.api("GET", "/api/roles/page.png", params={"k": view["image"]["key"]})
        self.assertEqual(image.status_code, 200)
        self.assertTrue(image.content.startswith(b"\x89PNG"))
        self.assertLessEqual(max(view["image"]["width"], view["image"]["height"]), 2400)
        self.assertEqual(view["folder"], str(self.path.parent))
        saved = self.ok("POST", "/api/roles/save-image", json={"path": str(self.root / "看图判角")})
        self.assertTrue(saved["path"].endswith("看图判角.png"))
        self.assertEqual(Path(saved["path"]).read_bytes(), image.content)
        prompt = self.ok("GET", "/api/roles/prompt")["prompt"]
        self.assertIn("candidate_names", prompt)

        # Person marks: checked like the dialog's, sent with the next look, earlier answers dropped.
        self.refused("POST", "/api/roles/anchors", 400, "人物标记需包含姓名及页内有效坐标",
                     json={"anchors": [{"name": "任", "x": -5, "y": 10}]})
        marked = self.ok("POST", "/api/roles/anchors", json={"anchors": [{"name": "调度员", "x": 40, "y": 60}]})
        self.assertIn("调度员", marked["names"])
        self.assertEqual(marked["anchors"], [{"name": "调度员", "x": 40, "y": 60}])
        self.assertNotEqual(marked["image"]["key"], view["image"]["key"])
        self.assertIn("下次看图时一起发送", marked["message"])
        self.assertIn("调度员", self.ok("GET", "/api/roles/prompt")["prompt"])

        # A WorkBuddy reply: checked whole; a name outside the list comes back as unknown.
        self.refused("POST", "/api/roles/reply", 400, "不是有效的 JSON", json={"text": "好的"})
        text = reply_for(marked, lambda b: ("路人甲" if b["order"] == 2 else "米娅", ""))
        answered = self.ok("POST", "/api/roles/reply", json={"text": text})
        first, second = (answered["answers"][str(b["id"])] for b in marked["bubbles"][:2])
        self.assertEqual(first["speaker"], {"name": "米娅", "confidence": "high", "level": "较确定",
                                            "evidence": "气泡尾巴指向她。"})
        self.assertTrue(first["offscreen"])
        self.assertEqual(second["speaker"]["name"], "")
        self.assertIn("名单外的人物「路人甲」", second["speaker"]["evidence"])
        self.assertEqual(second["listener"]["level"], "未知")
        self.assertIn("建议已到", answered["message"])

        # The page changed meanwhile: the answer is refused and the room says so.
        def rename():
            project = self.ctx.host.session.project
            first_bubble = project.bubbles(self.page)[0]
            project.update_bubble(replace(first_bubble, source="Stand by, all of you."))
        self.ctx.core.run(rename)
        self.refused("POST", "/api/roles/reply", 400, "判断期间页图、人物或对白已有变化", json={"text": text})
        self.assertEqual(self.ok("GET", "/api/roles")["answers"], {})

        self.ok("POST", "/api/roles/close")
        self.refused("GET", "/api/roles", 404, "角色校对已关闭")

    def test_vision_service(self):
        view = self.ok("POST", "/api/roles/open", json={"pageId": self.page})
        self.assertEqual(view["service"], {"endpoint": "", "model": "", "hasKey": False})
        self.refused("POST", "/api/roles/ask", 400, "", json={"endpoint": "", "model": ""})
        seen = []

        def fake(config, request):
            seen.append((config.base_url, config.model, config.api_key, len(request.bubbles)))
            return parse_roles(reply_for(view), request)
        with mock.patch("server.roles.request_roles", fake):
            answered = self.ok("POST", "/api/roles/ask",
                               json={"endpoint": "http://127.0.0.1:9/v1", "model": "vision-1", "key": "k-1"})
        self.assertEqual(seen, [("http://127.0.0.1:9/v1", "vision-1", "k-1", 7)])
        self.assertEqual(len(answered["answers"]), 7)
        self.assertFalse(answered["asking"])
        # The service is remembered for the window's life; its key is reused, never shown.
        again = self.ok("GET", "/api/roles")
        self.assertEqual(again["service"], {"endpoint": "http://127.0.0.1:9/v1", "model": "vision-1", "hasKey": True})
        with mock.patch("server.roles.request_roles", fake):
            self.ok("POST", "/api/roles/ask", json={"endpoint": "http://127.0.0.1:9/v1", "model": "vision-1"})
        self.assertEqual(seen[-1][2], "k-1")

        def failing(config, request):
            raise ValueError("模型没有返回角色判断。")
        with mock.patch("server.roles.request_roles", failing):
            failed = self.ok("POST", "/api/roles/ask", json={"endpoint": "http://127.0.0.1:9/v1", "model": "vision-1"})
        self.assertEqual(failed["error"], "模型没有返回角色判断。")
        self.assertEqual(len(failed["answers"]), 7)  # the earlier suggestions stay

        # Closed while the model looked: the late answer is dropped.
        def closing(config, request):
            self.ctx.core.run(self.ctx.roles.close)
            return parse_roles(reply_for(view), request)
        with mock.patch("server.roles.request_roles", closing):
            self.assertEqual(self.ok("POST", "/api/roles/ask",
                                     json={"endpoint": "http://127.0.0.1:9/v1", "model": "vision-1"}), {"dropped": True})

    def test_confirm_queues_and_retranslates_only_changed_lines(self):
        view = self.ok("POST", "/api/roles/open", json={"pageId": self.page})
        by_order = {b["order"]: b for b in view["bubbles"]}
        machine, manual, empty = by_order[4], by_order[3], by_order[6]
        self.assertEqual(self.ok("GET", "/api/roles/pending", params={"pageId": self.page})["message"],
                         "本页没有因角色变更而等待重译的对白。")
        done = self.ok("POST", "/api/roles/confirm", json={"choices": {
            str(machine["id"]): ["米娅", "阿乔"], str(manual["id"]): ["阿乔", "主管"],
            str(empty["id"]): [empty["speaker"], empty["listener"]]}})
        self.assertEqual((done["count"], done["message"]), (2, "已更新 2 处角色，1 处可重译。"))
        self.assertEqual((done["affected"], done["language"]), ([machine["id"]], "zh-Hans"))
        saved = {b.id: b for b in self.bubbles()}
        self.assertEqual((saved[machine["id"]].speaker, saved[machine["id"]].listener), ("米娅", "阿乔"))
        self.assertEqual(saved[manual["id"]].speaker, "阿乔")
        self.assertEqual(done["page"]["page"]["id"], self.page)
        self.refused("GET", "/api/roles", 404, "角色校对已关闭")
        pending = self.ok("GET", "/api/roles/pending", params={"pageId": self.page})
        self.assertEqual((pending["affected"], pending["message"]), ([machine["id"]], ""))

        # 重译角色变更的对白: only those lines, at the tier asked (never generative), settings kept.
        plan = self.ok("POST", "/api/translate/plan", json={
            "scope": "roles", "ids": done["affected"], "pageId": self.page, "language": "zh-Hans",
            "tier": "generative", "channel": "workbuddy"})
        self.assertEqual((plan["scope"], plan["targets"], plan["count"]),
                         ("roles", 1, f"将重译 B{machine['id']}。"))
        self.assertNotIn("漏字", plan["count"])
        other = self.ok("POST", "/api/translate/plan", json={
            "scope": "roles", "ids": done["affected"], "pageId": self.page, "language": "en", "tier": "fine"})
        self.assertIn("当前目标语言没有可重译的对白。", other["count"])
        self.assertIn("跳过 1 处", other["count"])
        self.assertEqual((other["ok"], other["destination"]), ("暂无可处理的对白", ""))
        settings = QtCore.QSettings("ComicWorkbench", "Translation")
        settings.setValue("tier", "quick")
        settings.setValue("language", "ja")
        batches = self.ok("GET", f"/api/translate/plans/{plan['planId']}/batches")["batches"]
        self.assertEqual(len(batches), 1)
        reply = json.dumps({"translations": [{
            "id": machine["id"], "text": "要是她不答应呢？", "speaker": "米娅", "listener": "阿乔",
            "lettering": {"tone": "担忧", "style": "dialogue", "weight": "normal", "size_percent": 100,
                          "family": "ChillRoundF", "font_reason": "熟人间的担心。"}}]}, ensure_ascii=False)
        self.ok("POST", "/api/translate/start", json={"planId": plan["planId"], "replies": [reply]})
        self.ctx.translation.join()
        state = self.ok("GET", "/api/translate")
        self.assertEqual(state["error"], "", state)
        self.assertEqual({b.id: b.translation for b in self.bubbles()}[machine["id"]], "要是她不答应呢？")
        self.assertEqual((settings.value("tier"), settings.value("language")), ("quick", "ja"))
        self.assertEqual(self.ok("GET", "/api/roles/pending", params={"pageId": self.page})["affected"], [])

    def test_confirm_refusals(self):
        view = self.ok("POST", "/api/roles/open", json={"pageId": self.page})
        first = view["bubbles"][0]
        self.refused("POST", "/api/roles/confirm", 400, "请分别确认", json={"choices": {str(first["id"]): ["米娅"]}})
        self.refused("POST", "/api/roles/confirm", 400, "不属于本次校对",
                     json={"choices": {"99999": ["米娅", "阿乔"]}})

        def edit():
            project = self.ctx.host.session.project
            project.update_bubble(replace(project.bubbles(self.page)[0], speaker="任"))
        self.ctx.core.run(edit)
        self.refused("POST", "/api/roles/confirm", 400, "已经变化",
                     json={"choices": {str(first["id"]): ["米娅", "阿乔"]}})
        self.assertEqual(self.bubbles()[0].speaker, "任")

        self.ok("POST", "/api/roles/open", json={"pageId": self.page})
        with mock.patch.object(self.ctx.translation, "running", return_value=True):
            self.refused("POST", "/api/roles/confirm", 409, "正在翻译",
                         json={"choices": {str(first["id"]): ["米娅", "阿乔"]}})
        self.refused("POST", "/api/roles/open", 404, "", json={"pageId": 99999})

        def empty_page():
            project = self.ctx.host.session.project
            for b in project.bubbles(self.page):
                project.delete_bubble(b.id)
        self.ctx.core.run(empty_page)
        self.refused("POST", "/api/roles/open", 400, "请先圈选或识别本页的对白。", json={"pageId": self.page})

    def test_advice(self):
        def advise():
            project = self.ctx.host.session.project
            bubble = next(b for b in project.bubbles(self.page) if b.translation_state == "machine")
            project.update_bubble(replace(bubble, listener=""))
            bubble = next(b for b in project.bubbles(self.page) if b.id == bubble.id)
            project.set_translation_advice(bubble, {
                "speaker": "阿乔", "listener": "米娅",
                "lettering": {"tone": "试探", "style": "dialogue", "weight": "bold", "size_percent": 125,
                              "family": "ChillRoundF", "font_reason": "玩笑口吻，用圆润字。"}}, base_font_size=24)
            return bubble.id
        ident = self.ctx.core.run(advise)
        url = f"/api/session/pages/{self.page}/bubbles/{ident}/advice"
        advice = self.ok("GET", url)
        rows = {r["label"]: r["value"] for r in advice["rows"]}
        self.assertEqual(rows["说话人"], "阿乔（已标注）")
        self.assertEqual(rows["听话人"], "米娅")
        self.assertEqual((rows["语气"], rows["字体风格"], rows["模型所选字体"]), ("试探", "日常对白", "ChillRoundF"))
        self.assertEqual((advice["pixels"], advice["weight"]), (30, "粗体"))
        self.assertIn("24 像素的 125%", advice["size"])
        self.assertTrue(advice["rolesEnabled"])
        self.assertIn("ChillRoundF", advice["families"])
        sample = self.api("GET", url + "/sample.png", params={"family": advice["families"][0], "bold": True})
        self.assertTrue(sample.content.startswith(b"\x89PNG"))

        self.refused("POST", url, 400, "请先勾选", json={"base": advice["base"]})
        self.refused("POST", url, 400, "请从列表中选择", json={"base": advice["base"], "lettering": True, "family": "Nope"})
        self.refused("POST", url, 400, "已发生变化", json={"base": "0" * 16, "roles": True})
        done = self.ok("POST", url, json={"base": advice["base"], "roles": True, "lettering": True,
                                          "family": "ChillRoundF"})
        self.assertEqual((done["message"], done["selected"]), ("已采纳所选建议。", ident))
        saved = {b.id: b for b in self.bubbles()}[ident]
        self.assertEqual((saved.speaker, saved.listener), ("阿乔", "米娅"))
        self.assertEqual((saved.font_family, saved.font_size, saved.font_bold, saved.font_source),
                         ("ChillRoundF", 30, True, "manual"))
        other = next(b.id for b in self.bubbles() if b.id != ident)
        self.refused("GET", f"/api/session/pages/{self.page}/bubbles/{other}/advice", 404, "没有对应的角色与字体建议")

    def test_notes(self):
        notes = self.ok("GET", "/api/notes")
        base = notes["values"]
        self.assertEqual((base["synopsis"], notes["language"]), ("剧院排练，即将接受检查。", "简体中文"))
        self.assertEqual(len(base["characters"]), 4)
        values = {**base, "reference_language": "繁體中文", "chapter_summary": "  灯亮前的最后一次走位。 ",
                  "glossary": [{"source": "ledger", "target": ""}]}
        self.refused("PUT", "/api/notes", 400, "请填写术语「ledger」的约定译法。", json={"values": values, "base": base})
        values["glossary"] = [{"source": "ledger", "target": "账本"}, {"source": "", "target": ""}]
        self.refused("PUT", "/api/notes", 400, "同一项只填写一次",
                     json={"values": {**values, "characters": base["characters"] * 2}, "base": base})
        saved = self.ok("PUT", "/api/notes", json={"values": values, "base": base})
        self.assertEqual(saved["message"], "本章资料已保存。")
        self.assertEqual((saved["values"]["reference_language"], saved["values"]["chapter_summary"], saved["language"]),
                         ("zh-Hant", "灯亮前的最后一次走位。", "繁體中文"))
        self.assertEqual(saved["values"]["glossary"], [{"source": "ledger", "target": "账本"}])
        self.refused("PUT", "/api/notes", 400, "章节资料已在其他窗口修改", json={"values": values, "base": base})
        with mock.patch.object(self.ctx.translation, "running", return_value=True):
            self.refused("PUT", "/api/notes", 409, "正在翻译", json={"values": values, "base": saved["values"]})


if __name__ == "__main__":
    unittest.main()
