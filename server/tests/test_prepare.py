"""Page tools (Phase 4d): 裁边与超分, 切换图片版本, Windows 文字识别 · 本页（逐条确认）."""
from __future__ import annotations

import shutil
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from PySide6 import QtCore
from PySide6.QtCore import QBuffer, QIODevice, QRect
from PySide6.QtGui import QColor, QImage, QPainter

import home_view
import ocr_engine
from ocr_engine import OcrLine
from server.app import AppContext, create_app
from server.prefs import Folders
from server.tests.support import PageClient

TOKEN = "prepare-token-321"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SAMPLE = Path(__file__).resolve().parents[2] / "样例" / "独立拟声词图层" / "义演之夜-独立拟声词.comicproj"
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


def screenshot() -> bytes:
    """test_preprocessing.screenshot: a phone capture with a dark letterbox and status icons."""
    image = QImage(150, 200, QImage.Format.Format_RGB32)
    image.fill(QColor("#141621"))
    painter = QPainter(image)
    painter.fillRect(QRect(12, 22, 124, 150), QColor("#f6ecd3"))
    painter.fillRect(QRect(25, 40, 65, 28), QColor("#453327"))
    painter.fillRect(QRect(100, 120, 18, 31), QColor("#8972aa"))
    painter.fillRect(QRect(120, 7, 14, 3), QColor("white"))
    painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


class PrepareTest(unittest.TestCase):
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
        self.path = self.root / f"prepare-{time.monotonic_ns()}.comicproj"
        shutil.copyfile(SAMPLE, self.path)
        session = self.ok("POST", "/api/projects/open", json={"path": str(self.path)})
        self.pages = [p["id"] for p in session["pages"]]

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

    def project(self):
        return self.ctx.host.session.project

    def run_core(self, fn):
        return self.ctx.core.run(fn)

    def detail(self, page):
        return self.ok("GET", f"/api/session/pages/{page}")

    # -- 裁边与超分 and 切换图片版本

    def test_crop_carries_whole_dialogue_and_upscale_doubles_it(self):
        page = self.pages[0]
        url = f"/api/session/pages/{page}"
        before = self.detail(page)
        version = before["page"]["version"]
        self.assertEqual((before["page"]["width"], before["page"]["height"], len(before["bubbles"])), (1140, 852, 6))
        first = before["bubbles"][0]

        # A uniform page has no frame to suggest; nothing to do is refused, as is a stale version.
        self.assertEqual(self.ok("POST", url + "/prepare/suggest", json={"version": version}),
                         {"found": False, "error": "", "left": 0, "top": 0, "right": 0, "bottom": 0})
        self.refused("POST", url + "/prepare", 400, "没有要应用的处理", json={"version": version})
        self.refused("POST", url + "/prepare", 400, "请重新打开裁边与超分", json={"version": version + 99, "scale": 2})
        self.refused("POST", url + "/prepare", 400, "请保留至少一个像素",
                     json={"version": version, "margins": {"left": 600, "right": 600}})

        # Cropping the top label strip away: every region is wholly inside, so all six come along.
        cropped = self.ok("POST", url + "/prepare", json={"version": version, "margins": {"left": 20, "top": 120, "right": 20}})
        self.assertEqual(cropped["message"], "处理版已保存，沿用 6 处对白。裁边涉及的 0 处保留在上一版本。")
        page_now = cropped["page"]["page"]
        self.assertEqual((page_now["width"], page_now["height"], len(page_now["versions"])), (1100, 732, 2))
        moved = cropped["page"]["bubbles"][0]
        self.assertEqual(moved["source"], first["source"])
        self.assertAlmostEqual(moved["points"][0][0], first["points"][0][0] - 20)
        self.assertAlmostEqual(moved["points"][0][1], first["points"][0][1] - 120)

        # 2× upscale of the processed version: the geometry and the type sizes double.
        cropped_version = page_now["version"]
        doubled = self.ok("POST", url + "/prepare", json={"version": cropped_version, "scale": 2})
        self.assertEqual(doubled["message"], "处理版已保存，沿用 6 处对白。裁边涉及的 0 处保留在上一版本。")
        big = doubled["page"]
        self.assertEqual((big["page"]["width"], big["page"]["height"]), (2200, 1464))
        self.assertAlmostEqual(big["bubbles"][0]["points"][0][0], moved["points"][0][0] * 2)
        self.assertEqual(big["bubbles"][0]["font"]["size"], moved["font"]["size"] * 2)
        self.assertEqual(self.ok("GET", "/api/prepare"), {"running": False})

        # A crop through a region leaves that region with the earlier version.
        partial = self.ok("POST", url + "/prepare", json={"version": big["page"]["version"], "margins": {"top": 250}})
        self.assertEqual(partial["message"], "处理版已保存，沿用 5 处对白。裁边涉及的 1 处保留在上一版本。")

        # Back to the original: its regions, as they were.
        versions = partial["page"]["page"]["versions"]
        self.assertEqual(len(versions), 4)
        back = self.ok("POST", url + "/version", json={"version": versions[0]})
        self.assertEqual(back["message"], "已切换到原图。")
        self.assertEqual((back["page"]["page"]["width"], len(back["page"]["bubbles"])), (1140, 6))
        self.assertEqual(back["page"]["bubbles"][0]["points"], first["points"])
        again = self.ok("POST", url + "/version", json={"version": versions[2]})
        self.assertEqual(again["message"], "已切换到处理版 2。")
        self.refused("POST", url + "/version", 400, "不属于这页", json={"version": 987654})

    def test_suggestion_finds_a_phone_frame_and_upscaling_can_be_cancelled(self):
        page = self.pages[2]
        version = self.run_core(lambda: self.project().add_version(page, screenshot()))
        url = f"/api/session/pages/{page}"
        self.assertEqual(self.ok("POST", url + "/prepare/suggest", json={"version": version}),
                         {"found": True, "error": "", "left": 12, "top": 22, "right": 14, "bottom": 28})

        tools = self.ctx.pages
        job = tools.begin(page, 2, "run-1", self.ctx.host.open_id)
        try:
            with self.assertRaisesRegex(RuntimeError, "另一页正在处理"):
                tools.begin(page, 2, "run-2", self.ctx.host.open_id)
            progress = self.ok("GET", "/api/prepare")
            self.assertEqual((progress["running"], progress["pageId"], progress["scale"]), (True, page, 2))
            # 取消 names the processing it means: another run's name stops nothing.
            other = self.api("POST", "/api/prepare/cancel", json={"token": "run-0"})
            self.assertEqual(other.status_code, 409)
            self.assertFalse(self.ok("GET", "/api/prepare")["cancelling"])
            self.assertTrue(self.ok("POST", "/api/prepare/cancel", json={"token": "run-1"})["cancelling"])
            data = self.run_core(lambda: tools.source(page, version))
            with self.assertRaisesRegex(RuntimeError, "已取消超分"):
                tools.make(job, data, {"left": 0, "top": 0, "right": 0, "bottom": 0}, 2)
        finally:
            tools.end(job)
        self.assertEqual(self.ok("GET", "/api/prepare"), {"running": False})

        # The progress of a running upscale counts the model's tiles.
        seen = []
        job = tools.begin(page, 2, "run-3", self.ctx.host.open_id)
        worker = threading.Thread(target=lambda: seen.append(
            tools.make(job, data, {"left": 12, "top": 22, "right": 14, "bottom": 28}, 2)))
        worker.start()
        worker.join(30)
        tools.end(job)
        self.assertEqual((job["done"], job["total"]), (1, 1))
        prepared = seen[0]
        self.assertEqual((prepared.image.width(), prepared.image.height(), prepared.scale), (248, 300, 2))
        self.assertEqual(prepared.crop, QRect(12, 22, 124, 150))

    # -- Windows 文字识别 · 本页（逐条确认）

    def test_page_ocr_lines_are_confirmed_before_they_become_dialogue(self):
        page = self.pages[0]
        url = f"/api/session/pages/{page}"
        before = self.detail(page)
        existing = before["bubbles"][0]["points"]
        title = [(34.0, 30.0), (270.0, 30.0), (270.0, 70.0), (34.0, 70.0)]
        label = [(36.0, 130.0), (140.0, 130.0), (140.0, 148.0), (36.0, 148.0)]
        lines = [
            OcrLine("The council inspector wants the hall empty by six.", [tuple(p) for p in existing]),
            OcrLine("Vale → Mia", label),
            OcrLine("Benefit Night", title),
        ]
        with mock.patch.object(ocr_engine, "recognize", return_value=lines) as read:
            found = self.ok("POST", url + "/ocr", json={"language": "en-GB"})
        self.assertEqual(read.call_args.args[1:], ("en-GB", None))
        self.assertEqual(found["version"], before["page"]["version"])
        by_text = {c["text"]: c for c in found["candidates"]}
        self.assertEqual([(c["blocked"], c["checked"]) for c in found["candidates"]], [(True, False), (False, True), (False, True)])
        self.assertEqual([by_text[t]["id"] for t in ("Benefit Night", "Vale → Mia")],
                         [found["ltr"][0], found["ltr"][1]])
        self.assertEqual(len(found["ltr"]), 3)

        # The blocked line, a line never read and an empty choice are refused.
        blocked = by_text["The council inspector wants the hall empty by six."]
        self.refused("POST", url + "/ocr/add", 400, "请重新识别本页",
                     json={"version": found["version"], "lines": [{"points": blocked["points"], "text": "x"}]})
        self.refused("POST", url + "/ocr/add", 400, "请重新识别本页",
                     json={"version": found["version"], "lines": [{"points": [[0, 0], [9, 0], [9, 9]], "text": "x"}]})
        self.refused("POST", url + "/ocr/add", 400, "请至少勾选一条",
                     json={"version": found["version"], "lines": [{"points": by_text["Benefit Night"]["points"], "text": "  "}]})
        self.refused("POST", url + "/ocr/add", 400, "请重新识别本页",
                     json={"version": found["version"] + 5, "lines": [{"points": label, "text": "Vale"}]})

        # In the list's order: the title as read, the label corrected by hand.
        added = self.ok("POST", url + "/ocr/add", json={"version": found["version"], "lines": [
            {"points": by_text["Benefit Night"]["points"], "text": "Benefit Night"},
            {"points": by_text["Vale → Mia"]["points"], "text": "Vale to Mia"},
        ]})
        self.assertEqual(added["message"], "已添加 2 处原文。")
        new = added["page"]["bubbles"][-2:]
        self.assertEqual([b["source"] for b in new], ["Benefit Night", "Vale to Mia"])
        self.assertEqual(added["selected"], new[-1]["id"])
        stored = {b.id: b for b in self.run_core(lambda: self.project().bubbles(page))}
        self.assertEqual([stored[b["id"]].source_origin for b in new], ["ocr", "manual"])
        self.assertEqual(self.run_core(lambda: self.project().scan_state(page, found["version"]))[0], "done")

        # Each recognition is answered once.
        self.refused("POST", url + "/ocr/add", 400, "请重新识别本页",
                     json={"version": found["version"], "lines": [{"points": label, "text": "Vale"}]})

    # -- 4e: the flow menus' remaining actions

    def test_marked_checked_language_confirmed_and_local_lettering(self):
        page = self.pages[1]
        url = f"/api/session/pages/{page}"
        version = self.detail(page)["page"]["version"]
        self.run_core(lambda: self.project().set_scan_state(page, "unscanned", version_id=version, error=""))
        marked = self.ok("POST", url + "/checked")
        self.assertEqual(marked["message"], "本页已标记为人工核对完成。")
        self.assertEqual(self.run_core(lambda: self.project().scan_state(page, version))[0], "done")

        languages = self.ok("GET", "/api/languages")["languages"]
        self.assertEqual(languages[:2], [{"label": "简体中文", "value": "zh-Hans"}, {"label": "繁體中文", "value": "zh-Hant"}])

        # 定稿并指定语言…: final in the language chosen; Ctrl+Z puts the draft and its language back.
        line = self.detail(page)["bubbles"][0]
        before = self.run_core(lambda: next(b for b in self.project().bubbles(page) if b.id == line["id"]))
        self.assertEqual(before.translation_state, "machine")
        stale = self.api("POST", url + "/edit", json={"op": "confirmAs", "id": line["id"], "language": "zh-Hant", "source": line["source"],
                                                      "text": line["translation"] + "（旧）"})
        self.assertEqual(stale.status_code, 400)
        done = self.ok("POST", url + "/edit", json={"op": "confirmAs", "id": line["id"], "language": "zh-Hant", "source": line["source"],
                                                    "text": line["translation"]})
        self.assertEqual(done["message"], "已定稿，译文语言为繁體中文。Ctrl+Z 可撤回。")
        after = self.run_core(lambda: next(b for b in self.project().bubbles(page) if b.id == line["id"]))
        self.assertEqual((after.translation_state, after.translation_language), ("confirmed", "zh-Hant"))
        same = self.ok("POST", url + "/edit", json={"op": "confirmAs", "id": line["id"], "language": "zh-Hant", "source": line["source"],
                                                    "text": line["translation"]})
        self.assertEqual(same["message"], "这句已按繁體中文定稿。")
        self.ok("POST", "/api/session/undo")
        undone = self.run_core(lambda: next(b for b in self.project().bubbles(page) if b.id == line["id"]))
        self.assertEqual((undone.translation_state, undone.translation_language),
                         (before.translation_state, before.translation_language))

        # 所选生成字层改用本地嵌字.
        no_layer = self.ok("POST", url + "/edit", json={"op": "localInk", "id": line["id"]})
        self.assertEqual(no_layer["message"], "这句没有生成字层，已在使用本地嵌字。")

        def generate():
            from PySide6.QtGui import QColor
            ink = QImage(40, 20, QImage.Format.Format_ARGB32)
            ink.fill(QColor(0, 0, 0, 0))
            buffer = QBuffer()
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            ink.save(buffer, "PNG")
            current = next(b for b in self.project().bubbles(page) if b.id == line["id"])
            self.project().set_generated_lettering(current, bytes(buffer.data()), model="gen-test")
        self.run_core(generate)
        self.assertEqual(self.detail(page)["bubbles"][0]["gen"]["mode"], "generated")
        local = self.ok("POST", url + "/edit", json={"op": "localInk", "id": line["id"]})
        self.assertEqual(local["message"], "已改用本地嵌字。")
        self.assertEqual(local["page"]["bubbles"][0]["gen"],
                         {"mode": "local", "model": "gen-test", "note": "已手动切换为本地嵌字。"})


if __name__ == "__main__":
    unittest.main()
