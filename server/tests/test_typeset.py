"""Lettering detail work (Phase 4c): 长短译文试排, 字太小 · 章节校对, 拟声词图层."""
from __future__ import annotations

import json
import re
import shutil
import time
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from PySide6 import QtCore

import home_view
import translation_provider
from server.app import AppContext, create_app
from server.prefs import Folders
from server.tests.support import PageClient, update

TOKEN = "typeset-token-789"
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


class TypesetTest(unittest.TestCase):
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
        self.path = self.root / f"typeset-{time.monotonic_ns()}.comicproj"
        shutil.copyfile(SAMPLE, self.path)
        session = self.ok("POST", "/api/projects/open", json={"path": str(self.path)})
        self.page = session["pages"][0]["id"]
        self.ids = [b.id for b in self.bubbles()]

    def tearDown(self):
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

    def variants(self, n: int) -> str:
        return f"/api/session/pages/{self.page}/bubbles/{self.ids[n]}/variants"

    # -- 长短译文试排

    def test_variants_preview_save_and_adopt(self):
        url = self.variants(3)                    # B4: a machine draft, 她要是不肯呢？
        view = self.ok("GET", url)
        full = self.bubbles()[3].translation
        self.assertEqual((view["full"], view["short"], view["active"], view["order"]), (full, "", "full", 4))
        self.assertEqual((view["state"], view["shortManual"], view["generated"]), ("机器草稿", False, False))
        crop, bubble = view["crop"], self.bubbles()[3]
        xs, ys = [p[0] for p in bubble.points], [p[1] for p in bubble.points]
        self.assertLess(crop["x"], min(xs))
        self.assertGreater(crop["x"] + crop["w"], max(xs))
        self.assertLess(crop["y"], min(ys))
        self.refused("GET", self.variants(0), 400, "这句还没有译文")

        # Both versions lettered in the same bubble; the short one checked against the full one.
        draft = self.ok("POST", url + "/draft", json={"short": "她3次都不肯？", "manual": True})
        self.assertRegex(draft["full"]["fit"], r"^\d+ px · \d+ 行$")
        self.assertRegex(draft["short"]["fit"], r"^\d+ px · \d+ 行$|^未能完整排入$")
        png = self.api("GET", f"/api/session/pages/{self.page}/bubbles/{self.ids[3]}/draft.png",
                       params={"k": draft["short"]["ink"]["key"]})
        self.assertEqual(png.status_code, 200)
        self.assertTrue(png.content.startswith(b"\x89PNG"))
        self.assertEqual(draft["risks"], ["两版数字或时间写法有差异（「3」），请核对数值及单位；等义写法可保留。"])
        empty = self.ok("POST", url + "/draft", json={"short": "", "manual": False})
        self.assertEqual((empty["short"], empty["risks"]), ({"ink": None, "fit": "—", "overflow": False}, []))
        self.assertEqual(self.bubbles()[3].translation, full)        # previews never save

        # 仅保存精简候选: kept as the hand-made short version; the adopted text is unchanged.
        self.refused("POST", url + "/short", 400, "请填写精简译文",
                     json={"text": "  ", "manual": True, "base": view["base"]})
        saved = self.ok("POST", url + "/short", json={"text": "她不肯呢？", "manual": True, "base": view["base"]})
        self.assertEqual((saved["short"], saved["shortManual"], saved["active"]), ("她不肯呢？", True, "full"))
        self.assertEqual(saved["message"], "精简候选已保存。")
        self.assertEqual(self.bubbles()[3].translation, full)
        self.refused("POST", url + "/short", 400, "长短译稿已发生变化",
                     json={"text": "她不肯？", "manual": True, "base": view["base"]})

        # 采用预览版本: a changed short draft is saved first, then adopted, and the page answers.
        adopted = self.ok("POST", url + "/adopt", json={"which": "short", "text": "要是她不肯？", "manual": True,
                                                        "base": saved["base"]})
        self.assertEqual((adopted["message"], adopted["selected"]), ("已采用精简译文。", self.ids[3]))
        self.assertEqual(self.bubbles()[3].translation, "要是她不肯？")
        line = next(b for b in adopted["page"]["bubbles"] if b["id"] == self.ids[3])
        self.assertEqual(line["translation"], "要是她不肯？")
        again = self.ok("GET", url)
        self.assertEqual((again["active"], again["short"], again["full"]), ("short", "要是她不肯？", full))
        back = self.ok("POST", url + "/adopt", json={"which": "full", "text": again["short"], "manual": True,
                                                     "base": again["base"]})
        self.assertEqual(back["message"], "已采用完整译文。")
        self.assertEqual(self.bubbles()[3].translation, full)

    def test_short_candidates_from_workbuddy_and_a_model(self):
        url = self.variants(3)
        view = self.ok("GET", url)
        self.assertEqual(view["service"], {"endpoint": "", "model": "", "hasKey": False})
        asked = self.ok("POST", url + "/prompt", json={"base": view["base"]})
        self.assertIn('"short"', asked["prompt"])
        self.assertIn(view["full"], asked["prompt"])

        # A WorkBuddy reply: checked whole, never saved.
        self.refused("POST", url + "/reply", 400, "精简稿回复须为有效 JSON",
                     json={"text": "好的", "basis": asked["basis"], "base": view["base"]})
        self.refused("POST", url + "/reply", 400, "只应包含一个 short 字段",
                     json={"text": '{"short":"她不肯？","note":"x"}', "basis": asked["basis"], "base": view["base"]})
        got = self.ok("POST", url + "/reply", json={"text": '```json\n{"short":"她不肯？"}\n```',
                                                    "basis": asked["basis"], "base": view["base"]})
        self.assertEqual(got, {"short": "她不肯？", "same": False})
        self.assertEqual(self.bubbles()[3].translation, view["full"])

        # The chapter's notes changed while WorkBuddy was answering: the candidate is not used.
        notes = self.ok("GET", "/api/notes")
        changed = dict(notes["values"], chapter_summary="主管提前来了。")
        self.ok("PUT", "/api/notes", json={"values": changed, "base": notes["values"]})
        self.refused("POST", url + "/reply", 400, "章节资料或对白上下文已经变化",
                     json={"text": '{"short":"她不肯？"}', "basis": asked["basis"], "base": view["base"]})

        # The model API: checked before anything is sent; the reply comes back unsaved.
        self.refused("POST", url + "/ask", 400, "API", json={"endpoint": "", "model": "", "base": view["base"]})
        with mock.patch.object(translation_provider, "request_chat",
                               return_value=('{"short":"她不肯？"}', 10, 4)) as chat:
            got = self.ok("POST", url + "/ask", json={"endpoint": "http://127.0.0.1:9/v1", "model": "short-1",
                                                      "key": "k-1", "base": view["base"]})
            config, messages = chat.call_args.args
            self.assertEqual((config.base_url, config.model, config.api_key), ("http://127.0.0.1:9/v1", "short-1", "k-1"))
            self.assertIn("主管提前来了。", json.dumps(messages, ensure_ascii=False))
            # Within the same dialog the key is kept for the same address.
            self.ok("POST", url + "/ask", json={"endpoint": "http://127.0.0.1:9/v1", "model": "short-1",
                                                "base": view["base"]})
            self.assertEqual(chat.call_args.args[0].api_key, "k-1")
        self.assertEqual(got, {"short": "她不肯？", "same": False})
        self.assertEqual(self.ok("GET", url)["service"], {"endpoint": "", "model": "", "hasKey": False})

        # A hand-made short version is protected from generated candidates.
        saved = self.ok("POST", url + "/short", json={"text": "她不肯？", "manual": True,
                                                      "base": self.ok("GET", url)["base"]})
        self.refused("POST", url + "/prompt", 400, "精简稿已由人工修改", json={"base": saved["base"]})

    # -- 字太小 · 章节校对

    def test_size_review(self):
        rows = self.ok("POST", "/api/sizes")["rows"]
        lettered = [b for b in self.bubbles() if b.translation.strip()]
        self.assertEqual([r["bubbleId"] for r in rows], [b.id for b in lettered])
        self.assertTrue(all(r["page"] == 1 and r["fit"]["pixels"] > 0 for r in rows))
        self.assertEqual(rows[0]["order"], self.ids.index(rows[0]["bubbleId"]) + 1)
        target = rows[0]["bubbleId"]
        self.ok("POST", f"/api/session/pages/{self.page}/edit",
                json={"op": "update", "id": target, "fields": {"fontSize": 9}})
        page = self.ok("GET", f"/api/sizes/pages/{self.page}")
        row = next(r for r in page["rows"] if r["bubbleId"] == target)
        self.assertEqual(row["requested"], 9)
        self.assertLessEqual(row["fit"]["pixels"], 9)
        self.refused("GET", "/api/sizes/pages/987654", 404, "不在工程中")

    def test_sizes_from_the_original_lettering_and_back(self):
        import auto_dialogue
        import numpy as np
        from auto_dialogue import lettering_pixels

        # The sample's lettered lines all have hand-set sizes; give the two untouched regions a translation.
        fresh = [b.id for b in self.bubbles() if b.font_source == "default"]
        self.assertEqual(len(fresh), 2)
        for bubble_id in fresh:
            self.ok("POST", f"/api/session/pages/{self.page}/edit",
                    json=update(self.client, self.page, bubble_id, {"translation": "好久不见"}, AUTH))
        before = {b.id: b for b in self.bubbles()}
        hand = [b.id for b in before.values() if b.translation.strip() and b.font_source == "manual"]

        class Finder:
            """One 50-wide column at the centre of every region: original lettering of size 40."""
            def detect(self, image):
                lines = []
                for b in before.values():
                    xs, ys = zip(*b.points)
                    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
                    lines.append((np.array([(cx - 25, cy - 60), (cx + 25, cy - 60), (cx + 25, cy + 60),
                                            (cx - 25, cy + 60)], np.float32), .9))
                return [], lines, None

        events = []
        publish = self.ctx.bus.publish
        with mock.patch.object(auto_dialogue, "shared_finder", return_value=Finder()), \
                mock.patch.object(self.ctx.bus, "publish",
                                  side_effect=lambda kind, data=None: (events.append((kind, data)), publish(kind, data))):
            result = self.ok("POST", f"/api/sizes/original/pages/{self.page}")
        self.assertEqual((result["page"], result["kept"], result["missed"], result["same"]), (1, len(hand), 0, 0))
        changed = {row["bubbleId"]: row for row in result["changed"]}
        self.assertEqual(sorted(changed), sorted(fresh))
        after = {b.id: b for b in self.bubbles()}
        for bubble_id in hand:
            self.assertEqual(after[bubble_id].font_size, before[bubble_id].font_size)
        for bubble_id, row in changed.items():
            self.assertEqual(row["size"], lettering_pixels(50))
            self.assertEqual(after[bubble_id].font_size, row["size"])
            self.assertEqual(row["before"]["size"], before[bubble_id].font_size)
            self.assertEqual(after[bubble_id].font_source, "default")
        self.assertIn(("page", {"pageId": self.page, "reason": "sizes"}), events)

        # Put back, all but a line changed again since.
        again = fresh[0]
        self.ok("POST", f"/api/session/pages/{self.page}/edit",
                json={"op": "update", "id": again, "fields": {"fontSize": 55}})
        restored = self.ok("POST", "/api/sizes/original/restore", json={"rows": result["changed"]})
        self.assertEqual((restored["restored"], restored["skipped"]), (1, 1))
        final = {b.id: b for b in self.bubbles()}
        self.assertEqual(final[again].font_size, 55)
        self.assertEqual(final[fresh[1]].font_size, before[fresh[1]].font_size)
        self.refused("POST", "/api/sizes/original/pages/987654", 404, "不在工程中")

    # -- 横排 / 竖排

    def test_writing_one_line_and_the_whole_chapter(self):
        page = f"/api/session/pages/{self.page}"
        detail = self.ok("GET", page)
        lettered = [b for b in detail["bubbles"] if b["translation"].strip() and b["gen"]["mode"] != "generated"]
        self.assertTrue(lettered)
        self.assertEqual({b["writing"] for b in detail["bubbles"]}, {"horizontal"})
        one = next(b for b in lettered if b["translation"].startswith("把账本"))   # tall enough for columns
        ink = one["ink"]["key"]

        # One line: columns right to left, a new image, and the fit counted in columns.
        self.ok("POST", f"{page}/edit", json={"op": "update", "id": one["id"], "fields": {"writing": "vertical"}})
        turned = next(b for b in self.ok("GET", page)["bubbles"] if b["id"] == one["id"])
        self.assertEqual(turned["writing"], "vertical")
        self.assertTrue(turned["fit"]["columns"] and turned["fit"]["complete"])
        self.assertNotEqual(turned["ink"]["key"], ink)
        wide = next(b for b in lettered if b["translation"].startswith("你真要"))      # a low, wide balloon
        self.ok("POST", f"{page}/edit", json={"op": "update", "id": wide["id"], "fields": {"writing": "vertical"}})
        stubby = next(b for b in self.ok("GET", page)["bubbles"] if b["id"] == wide["id"])
        self.assertEqual((stubby["writing"], stubby["fit"]["columns"]), ("vertical", False))   # still lines
        self.ok("POST", f"{page}/edit", json={"op": "update", "id": wide["id"], "fields": {"writing": "horizontal"}})
        self.assertEqual(turned["font"]["source"], one["font"]["source"])         # not a font choice
        self.refused("POST", f"{page}/edit", 400, "横排或竖排",
                     json={"op": "update", "id": one["id"], "fields": {"writing": "diagonal"}})

        self.assertTrue(turned["writingManual"])

        # The whole chapter as the original runs: a region over columns stands up, one over lines (a name
        # card) stays in lines, one with no lettering under it is left alone, and so is the hand-set line.
        import auto_dialogue
        import numpy as np
        others = [b for b in self.bubbles() if b.id != one["id"] and b.gen_mode != "generated"]
        column, row, bare = others[0], others[1], others[2]

        def quad(b, w, h):
            xs, ys = zip(*b.points)
            cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            return np.array([(cx - w, cy - h), (cx + w, cy - h), (cx + w, cy + h), (cx - w, cy + h)], np.float32)

        class Finder:
            def detect(self, image):
                return [], [(quad(column, 12, 50), .9), (quad(row, 50, 12), .9)], None

        self.ok("POST", f"{page}/edit", json={"op": "update", "id": row.id, "fields": {"writing": "vertical"}})
        self.ctx.core.run(lambda: self.ctx.host.session.project.update_bubble(
            replace(self.bubbles()[[b.id for b in self.bubbles()].index(row.id)], writing_manual=False)))
        events = []
        publish = self.ctx.bus.publish
        with mock.patch.object(auto_dialogue, "shared_finder", return_value=Finder()), \
                mock.patch.object(self.ctx.bus, "publish",
                                  side_effect=lambda kind, data=None: (events.append((kind, data)), publish(kind, data))):
            result = self.ok("POST", f"/api/writing/original/pages/{self.page}")
        moved = {r["bubbleId"]: (r["writing"], r["to"]) for r in result["changed"]}
        self.assertEqual(moved, {column.id: ("horizontal", "vertical"), row.id: ("vertical", "horizontal")})
        self.assertGreaterEqual(result["kept"], 1)
        writing = {b.id: b.writing for b in self.bubbles()}
        self.assertEqual((writing[column.id], writing[row.id], writing[bare.id], writing[one["id"]]),
                         ("vertical", "horizontal", "horizontal", "vertical"))
        self.assertIn(("page", {"pageId": self.page, "reason": "writing"}), events)

        restored = self.ok("POST", "/api/writing/restore", json={"rows": result["changed"]})
        self.assertEqual(restored["restored"], 2)
        writing = {b.id: b.writing for b in self.bubbles()}
        self.assertEqual((writing[column.id], writing[row.id]), ("horizontal", "vertical"))

        # 整章改为横排 leaves the hand-set line too.
        flat = self.ok("POST", "/api/writing/chapter", json={"writing": "horizontal"})
        self.assertEqual([r["bubbleId"] for r in flat["changed"]], [row.id])
        self.assertEqual({b.id: b.writing for b in self.bubbles()}[one["id"]], "vertical")
        self.assertEqual(self.api("POST", "/api/writing/chapter", json={"writing": "diagonal"}).status_code, 422)
        self.refused("POST", "/api/writing/original/pages/987654", 404, "不在工程中")

    # -- 拟声词图层

    def test_sound_effects(self):
        base = f"/api/session/pages/{self.page}/effects"
        view = self.ok("GET", base)
        self.assertEqual((view["visible"], view["effects"]), (True, []))
        self.assertIn({"family": "Noto Sans CJK SC", "label": "简体中文 · 日常对白 · 黑体"}, view["fonts"])
        draft = {"text": "咔哒", "family": "Noto Sans CJK SC", "size": 60, "color": "#151515", "visible": True,
                 "x": 40, "y": 50, "width": 220, "height": 120}

        # The edited effect previewed on its page; nothing saved.
        preview = self.ok("POST", base + "/preview", json={"drafts": [draft]})
        png = self.api("GET", f"{base}.png", params={"k": preview["layer"]["key"]})
        self.assertEqual(png.status_code, 200)
        self.assertTrue(png.content.startswith(b"\x89PNG"))
        self.refused("POST", base + "/preview", 400, "正宽高", json={"drafts": [dict(draft, width=0)]})
        self.assertEqual(self.ok("GET", base)["effects"], [])

        self.refused("POST", base, 400, "请填写拟声词文字", json={"draft": dict(draft, text=" "), "version": view["version"]})
        self.refused("POST", base, 400, "页面版本已经变化", json={"draft": draft, "version": view["version"] + 7})
        added = self.ok("POST", base, json={"draft": draft, "version": view["version"]})
        self.assertEqual(added["message"], "拟声词图层已保存")
        self.assertEqual(added["page"]["effects"]["count"], 1)
        self.assertIsNotNone(added["page"]["effects"]["layer"])
        effect = self.ok("GET", base)["effects"][0]
        self.assertEqual({k: effect[k] for k in draft}, draft)

        # Edited and moved against the snapshot it was shown with.
        self.refused("PUT", f"{base}/{effect['id']}", 400, "六位十六进制",
                     json={"base": effect, "change": {"color": "red"}})
        changed = self.ok("PUT", f"{base}/{effect['id']}", json={"base": effect, "change": {"text": "砰", "color": "#a03020"}})
        self.assertEqual(changed["message"], "拟声词图层已保存")
        self.refused("PUT", f"{base}/{effect['id']}", 400, "拟声词或页面版本已经变化",
                     json={"base": effect, "change": {"x": 10}})
        now = self.ok("GET", base)["effects"][0]
        self.assertEqual((now["text"], now["color"]), ("砰", "#a03020"))
        moved = self.ok("PUT", f"{base}/{now['id']}", json={"base": now, "change": {"x": 12.5, "y": 30, "width": 90, "height": 40}})
        self.assertEqual(moved["page"]["effects"]["count"], 1)
        now = self.ok("GET", base)["effects"][0]
        self.assertEqual((now["x"], now["y"], now["width"], now["height"]), (12.5, 30, 90, 40))

        # The whole layer hidden: not on the canvas, not in a preview, not exported.
        hidden = self.ok("POST", base + "/layer", json={"visible": False, "version": view["version"]})
        self.assertEqual((hidden["page"]["effects"]["visible"], hidden["page"]["effects"]["layer"]), (False, None))
        self.assertIn("已隐藏", hidden["message"])
        self.assertIsNone(self.ok("POST", base + "/preview", json={"drafts": [draft]})["layer"])
        shown = self.ok("POST", base + "/layer", json={"visible": True, "version": view["version"]})
        self.assertEqual(shown["message"], "拟声词图层已显示。")

        self.refused("POST", f"{base}/{now['id']}/delete", 400, "拟声词或页面版本已经变化", json={"base": effect})
        gone = self.ok("POST", f"{base}/{now['id']}/delete", json={"base": now})
        self.assertEqual((gone["page"]["effects"]["count"], gone["page"]["effects"]["layer"]), (0, None))
        self.assertTrue(re.match(r"拟声词", gone["message"]))


if __name__ == "__main__":
    unittest.main()
