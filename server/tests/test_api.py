"""Local API over the real workbench modules (offscreen Qt, isolated settings and folders)."""
from __future__ import annotations

import base64
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from fastapi.testclient import TestClient
from PySide6 import QtCore

import home_view
from server import imaging, session_host
from server.app import AppContext, create_app
from server.prefs import Folders
from server.tests.support import PageClient

TOKEN = "test-token-123"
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

    # Recent projects live in temp folders here; the real list ignores those.
    # These tests import pages; the real recognition models must not start a scan behind them.
    _patchers.append(mock.patch.object(session_host, "models_available", return_value=False))
    _patchers.extend([mock.patch.object(QtCore, "QSettings", IsolatedSettings),
                      mock.patch.object(home_view, "QSettings", IsolatedSettings),
                      mock.patch.object(home_view, "_is_temporary", return_value=False)])
    for patcher in _patchers:
        patcher.start()


def tearDownModule():
    for patcher in reversed(_patchers):
        patcher.stop()
    _settings_dir.cleanup()


def png(width=120, height=170, color="#FFFFFF") -> bytes:
    from PySide6.QtGui import QColor, QImage
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    return imaging.encode(image)


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        root = Path(cls.tmp.name)
        dist = root / "dist"
        dist.mkdir()
        (dist / "index.html").write_text(
            '<!DOCTYPE html><html lang="zh-CN" data-theme="light" data-large="false" data-shell="browser">'
            '<body>ok</body></html>', encoding="utf-8")
        (dist / "app.js").write_text("console.log(1)", encoding="utf-8")
        cls.folders = Folders(root / "projects", root / "data" / "library.sqlite3")
        cls.ctx = AppContext.create(folders=cls.folders, token=TOKEN, web_root=dist)
        cls.client = PageClient(create_app(cls.ctx), cls.ctx)
        cls.root = root

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        cls.ctx.close()
        cls.tmp.cleanup()

    def tearDown(self):
        self.ctx.core.run(self.ctx.host.close)

    # -- helpers

    def api(self, method, url, **kwargs):
        return self.client.request(method, url, headers=AUTH, **kwargs)

    def wait_job(self, job: dict, timeout=60.0) -> dict:
        deadline = time.monotonic() + timeout
        while job["status"] == "running":
            self.assertLess(time.monotonic(), deadline, "job did not finish")
            time.sleep(0.05)
            job = self.api("GET", f"/api/jobs/{job['id']}").json()
        return job

    def images(self, folder: Path, count: int, *, prefix="p") -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        data = self.ctx.core.run(png)
        for i in range(1, count + 1):
            (folder / f"{prefix}{i}.png").write_bytes(data)
        return folder

    # -- guard

    def test_api_needs_the_launch_token(self):
        self.assertEqual(self.client.get("/api/health").status_code, 401)
        self.assertEqual(self.client.get("/api/health", headers={"Authorization": "Bearer nope"}).status_code, 401)
        ok = self.api("GET", "/api/health")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.headers["cache-control"], "no-store")
        self.assertEqual(self.client.get(f"/api/health?t={TOKEN}").status_code, 200)
        # The built page itself needs no token: it only contains the UI bundle.
        self.assertEqual(self.client.get("/app.js").status_code, 200)

    def test_foreign_host_header_is_refused(self):
        guarded = create_app(self.ctx, allowed_hosts={"127.0.0.1:5555"})
        with TestClient(guarded) as client:
            self.assertEqual(client.get("/api/health", headers=AUTH).status_code, 421)
            self.assertEqual(client.get("/api/health", headers={**AUTH, "Host": "127.0.0.1:5555"}).status_code, 200)

    # -- preferences and first paint

    def test_first_paint_uses_saved_theme(self):
        boot = self.api("GET", "/api/bootstrap").json()
        self.assertEqual(boot["prefs"]["theme"], "light")
        self.assertIsInstance(boot["modelsAvailable"], bool)
        self.assertGreater(boot["fonts"], 0)
        self.assertIn('data-theme="light"', self.client.get("/").text)
        self.assertEqual(self.api("PUT", "/api/prefs", json={"theme": "dark", "largeText": True}).status_code, 200)
        try:
            page = self.client.get("/")
            self.assertIn('data-theme="dark"', page.text)
            self.assertIn('data-large="true"', page.text)
            self.assertEqual(page.headers["cache-control"], "no-store")
        finally:
            self.api("PUT", "/api/prefs", json={"theme": "light", "largeText": False})
        self.assertEqual(self.api("PUT", "/api/prefs", json={"theme": "neon"}).status_code, 400)

    def test_a_change_made_earlier_and_arriving_later_does_not_undo_the_last_one(self):
        def tint(value, stamp=None):
            body = {"tint": value} if stamp is None else {"tint": value, "stamp": stamp}
            reply = self.api("PUT", "/api/prefs", json=body)
            self.assertEqual(reply.status_code, 200)
            return reply.json()["tint"]
        try:
            self.assertTrue(tint(True, 2000))
            self.assertFalse(tint(False, 3000))
            # Made at 2500 (sent before a reload, held up on its way), heard after the change at 3000.
            self.assertFalse(tint(True, 2500))
            self.assertFalse(self.api("GET", "/api/bootstrap").json()["prefs"]["tint"])
            # Only that setting is held to its last change: another in the same write still applies.
            reply = self.api("PUT", "/api/prefs", json={"tint": True, "foldRoles": True, "stamp": 2600}).json()
            self.assertFalse(reply["tint"])
            self.assertTrue(reply["foldRoles"])
            self.assertTrue(tint(True, 4000))
        finally:
            tint(False)
            self.api("PUT", "/api/prefs", json={"foldRoles": False})

    def test_runs_are_numbered_before_the_first_one(self):
        # 0 before any run of this service: a page can tell this picture from a run started since.
        translate = self.api("GET", "/api/translate").json()
        self.assertFalse(translate["running"])
        self.assertIsInstance(translate.get("token"), int)
        scan = self.api("GET", "/api/session/scan").json()
        self.assertFalse(scan["running"])
        self.assertIsInstance(scan.get("token"), int)

    def test_auto_switches_are_shared_with_desktop_window(self):
        self.api("PUT", "/api/prefs", json={"autoFind": False, "autoContinue": True})
        try:
            settings = QtCore.QSettings("ComicWorkbench", "Workbench")
            self.assertFalse(settings.value("auto/after_import", True, type=bool))
            self.assertTrue(settings.value("web/auto_continue", False, type=bool))
        finally:
            self.api("PUT", "/api/prefs", json={"autoFind": True, "autoContinue": False})

    # -- opening

    def test_practice_chapter_opens_and_appears_in_recent(self):
        summary = self.api("POST", "/api/projects/practice").json()
        self.assertEqual(len(summary["pages"]), 1)
        self.assertEqual([s["name"] for s in summary["workflow"]["steps"]], ["导入", "找对白", "翻译", "校对", "导出"])
        self.assertTrue(summary["workflow"]["steps"][0]["done"])
        self.assertIn("Ctrl+Enter", summary["notice"])
        self.assertEqual(self.api("GET", "/api/session").json()["session"]["path"], summary["path"])

        recent = self.api("GET", "/api/recent").json()["items"]
        self.assertEqual(Path(recent[0]["path"]), Path(summary["path"]))
        self.assertEqual(recent[0]["pages"], 1)
        self.assertEqual(recent[0]["progress"]["regions"], 2)
        self.assertEqual(recent[0]["openedLabel"], "刚刚")

        thumb = self.client.get("/api/thumbnail", params={"path": summary["path"], "w": 120, "t": TOKEN})
        self.assertEqual(thumb.headers["content-type"], "image/jpeg")
        self.assertTrue(thumb.content.startswith(b"\xff\xd8"))
        page_id = summary["pages"][0]["id"]
        page_thumb = self.api("GET", f"/api/session/pages/{page_id}/thumbnail?w=90")
        self.assertTrue(page_thumb.content.startswith(b"\xff\xd8"))
        self.assertEqual(self.api("GET", "/api/session/pages/999999/thumbnail").status_code, 404)

    def test_new_project_by_name_and_by_path(self):
        summary = self.api("POST", "/api/projects/new", json={"name": "第1话/草稿?"}).json()
        self.assertEqual(Path(summary["path"]).parent, self.folders.projects_home.resolve())
        self.assertEqual(summary["name"], "第1话草稿")
        self.assertEqual(summary["pages"], [])
        self.assertEqual(summary["workflow"]["task"]["action"], "add")

        target = self.root / "elsewhere" / "单独工程"
        made = self.api("POST", "/api/projects/new", json={"path": str(target)}).json()
        self.assertEqual(Path(made["path"]).name, "单独工程.comicproj")
        again = self.api("POST", "/api/projects/new", json={"path": str(target) + ".comicproj"})
        self.assertEqual(again.status_code, 400)
        self.assertIn("已经存在", again.json()["detail"])

    def test_open_refuses_what_is_not_a_project(self):
        note = self.root / "note.txt"
        note.write_text("x", encoding="utf-8")
        self.assertEqual(self.api("POST", "/api/projects/open", json={"path": str(note)}).status_code, 400)
        missing = self.api("POST", "/api/projects/open", json={"path": str(self.root / "无.comicproj")})
        self.assertEqual(missing.status_code, 400)
        fake = self.root / "fake.comicproj"
        fake.write_bytes(b"not sqlite at all")
        self.assertEqual(self.api("POST", "/api/projects/open", json={"path": str(fake)}).status_code, 400)

    def test_close_session(self):
        made = self.api("POST", "/api/projects/new", json={"name": "关闭测试"}).json()
        # A close names the opening it closes; none, or an earlier one, closes nothing.
        for opening in ({"X-Open-Id": ""}, {"X-Open-Id": "earlier"}):
            refused = self.client.request("POST", "/api/session/close", headers={**AUTH, **opening})
            self.assertEqual(refused.status_code, 409, refused.text)
        self.assertIsNotNone(self.api("GET", "/api/session").json()["session"])
        closed = self.client.request("POST", "/api/session/close", headers={**AUTH, "X-Open-Id": made["openId"]})
        self.assertIsNone(closed.json()["session"])
        self.assertIsNone(self.api("GET", "/api/session").json()["session"])

    def test_project_is_only_touched_in_the_core_thread(self):
        with self.assertRaises(RuntimeError):
            self.ctx.host.summary()

    # -- importing

    def test_import_pages_creates_a_project_in_natural_order(self):
        folder = self.images(self.root / "单章" / "第3话", 3)
        (folder / "p10.png").write_bytes((folder / "p1.png").read_bytes())
        plan = self.api("POST", "/api/import/plan", json={"paths": [str(folder)]}).json()
        self.assertEqual(plan["kind"], "pages")
        self.assertEqual(plan["imageCount"], 4)
        self.assertIn("第3话", plan["title"])
        job = self.wait_job(self.api("POST", "/api/import/run", json={"paths": [str(folder)]}).json())
        self.assertEqual(job["status"], "done", job["error"])
        self.assertEqual((job["done"], job["total"]), (4, 4))
        names = [p["name"] for p in job["result"]["pages"]]
        self.assertEqual(names, ["p1.png", "p2.png", "p3.png", "p10.png"])
        self.assertEqual(job["result"]["name"], "第3话")

    def test_import_series_registers_every_chapter_on_the_shelf(self):
        series = self.root / "某作品"
        self.images(series / "第1话", 2)
        self.images(series / "第2话", 1)
        plan = self.api("POST", "/api/import/plan", json={"paths": [str(series)]}).json()
        self.assertEqual(plan["kind"], "series")
        self.assertEqual([c["pages"] for c in plan["chapters"]], [2, 1])
        job = self.wait_job(self.api("POST", "/api/import/run", json={"paths": [str(series)]}).json())
        self.assertEqual(job["status"], "done", job["error"])
        self.assertIn("共 2 章（3 页）", job["result"]["notice"])
        books = self.api("GET", "/api/shelf").json()["books"]
        book = next(b for b in books if b["title"] == "某作品")
        self.assertEqual([c["title"] for c in book["chapters"]], ["第1话", "第2话"])
        self.assertEqual(book["resume"]["title"], "第1话")

    def test_import_with_two_raw_folders_asks_which(self):
        chapter = self.root / "双候选"
        self.images(chapter / "original", 2)
        self.images(chapter / "raw", 1)
        plan = self.api("POST", "/api/import/plan", json={"paths": [str(chapter)]}).json()
        self.assertEqual(plan["kind"], "choose")
        self.assertTrue(plan["needsChoice"])
        self.assertEqual([c["label"] for c in plan["candidates"]], ["original", "raw"])
        failed = self.wait_job(self.api("POST", "/api/import/run", json={"paths": [str(chapter)]}).json())
        self.assertEqual(failed["status"], "error")
        self.assertIn("请选择原图文件夹", failed["error"])
        job = self.wait_job(self.api("POST", "/api/import/run",
                                     json={"paths": [str(chapter)], "choice": 1}).json())
        self.assertEqual(job["status"], "done", job["error"])
        self.assertEqual(len(job["result"]["pages"]), 1)

    def test_import_plan_for_nothing_usable(self):
        plan = self.api("POST", "/api/import/plan", json={"paths": [str(self.root / "不存在")]}).json()
        self.assertEqual(plan["kind"], "empty")
        self.assertEqual(self.api("POST", "/api/import/plan", json={"paths": ["relative.png"]}).status_code, 400)

    def test_import_plan_for_a_project_file_opens_it(self):
        made = self.api("POST", "/api/projects/new", json={"name": "拖入打开"}).json()
        self.client.request("POST", "/api/session/close", headers={**AUTH, "X-Open-Id": made["openId"]})
        plan = self.api("POST", "/api/import/plan", json={"paths": [made["path"]]}).json()
        self.assertEqual(plan["kind"], "project")
        job = self.wait_job(self.api("POST", "/api/import/run", json={"paths": [made["path"]]}).json())
        self.assertEqual(job["result"]["path"], made["path"])

    def test_pasted_screenshot_becomes_a_project(self):
        data = base64.b64encode(self.ctx.core.run(png)).decode()
        job = self.wait_job(self.api("POST", "/api/import/pasted",
                                     json={"items": [{"name": "粘贴.png", "data": data}]}).json())
        self.assertEqual(job["status"], "done", job["error"])
        self.assertTrue(job["result"]["name"].startswith("截图 "))
        bad = self.api("POST", "/api/import/pasted", json={"items": [{"name": "x.png", "data": "@@@"}]})
        self.assertEqual(bad.status_code, 400)
        broken = base64.b64encode(b"not an image").decode()
        failed = self.wait_job(self.api("POST", "/api/import/pasted",
                                        json={"items": [{"name": "坏.png", "data": broken}]}).json())
        self.assertEqual(failed["status"], "error")
        self.assertIn("无法读取图片", failed["error"])

    # -- start page sample

    def test_showcase_is_lettered_by_the_export_renderer(self):
        original = self.client.get(f"/api/showcase/original.png?t={TOKEN}")
        lettered = self.client.get(f"/api/showcase/lettered.png?t={TOKEN}")
        self.assertTrue(original.content.startswith(b"\x89PNG"))
        self.assertTrue(lettered.content.startswith(b"\x89PNG"))
        self.assertNotEqual(original.content, lettered.content)
        self.assertEqual(self.api("GET", "/api/showcase/other.png").status_code, 404)


if __name__ == "__main__":
    unittest.main()
