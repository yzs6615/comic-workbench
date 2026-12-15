"""导出 (Phase 3c): the dialog's nine formats, where each goes, progress, replacing, freshness, single files."""
from __future__ import annotations

import json
import os
import time
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from zipfile import ZipFile

from PySide6 import QtCore

import home_view
from server.app import AppContext, create_app
from server.prefs import Folders
from server.tests.test_editor import png
from server.tests.support import PageClient

TOKEN = "export-token-789"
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


class ExportTest(unittest.TestCase):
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

    def wait(self, job) -> dict:
        seen = [(job["done"], job["total"])]
        while job["status"] == "running":
            time.sleep(0.02)
            job = self.ok("GET", f"/api/jobs/{job['id']}")
            seen.append((job["done"], job["total"]))
        self.assertEqual(job["status"], "done", job.get("error"))
        self.progress = seen
        return job["result"]

    def failed(self, job) -> str:
        while job["status"] == "running":
            time.sleep(0.02)
            job = self.ok("GET", f"/api/jobs/{job['id']}")
        self.assertEqual(job["status"], "error")
        return job["error"]

    def seen(self, extension: str) -> str:
        """The plan's record of the chapter file there now, as 替换 hands it back."""
        entry = next(f for f in self.ok("GET", "/api/export/plan")["formats"] if f["extension"] == extension)
        return entry["seen"]

    def chapter(self, pages=2, *, final=True):
        """A scanned chapter of ``pages`` pages, one confirmed (or machine) line on each."""
        folder = self.root / f"漫画-{time.monotonic_ns()}"
        folder.mkdir()
        data = self.ctx.core.run(png)
        for i in range(1, pages + 1):
            (folder / f"{i:02d}.png").write_bytes(data)
        result = self.wait(self.ok("POST", "/api/import/run", json={"paths": [str(folder)]}))
        ids = [p["id"] for p in result["pages"]]

        def fill():
            project = self.ctx.host.session.project
            for n, page in enumerate(ids, 1):
                region = project.add_bubble(page, [(20, 20), (380, 20), (380, 160), (20, 160)])
                project.update_bubble(replace(region, source=f"原文{n}", speaker="阿明", listener="小林"))
                region = project.bubbles(page)[0]
                project.set_translation(region, f"译文{n}", "confirmed" if final else "machine", "zh-Hans")
                project.mark_scanned(page)
            return project.path
        self.pages = ids
        self.path = self.ctx.core.run(fill)
        return self.path

    def folder(self) -> Path:
        return self.path.parent / f"{self.path.stem} 导出"

    def state(self) -> dict:
        return self.ok("GET", "/api/session/state")["session"]["workflow"]

    # -- the dialog

    def test_plan_lists_the_nine_formats_where_the_dialog_put_them(self):
        self.refused("GET", "/api/export/plan", 404, "没有打开的工程")
        path = self.chapter(3)
        plan = self.ok("GET", "/api/export/plan")
        folder = self.folder()
        self.assertEqual(plan["folder"], str(folder))
        self.assertEqual(plan["heading"], "共 3 页   ·   按当前版本和页序")
        self.assertEqual([f["name"] for f in plan["formats"]],
                         ["PNG", "JPEG", "WebP", "CBZ", "PDF", "EPUB", "PSD", "JSON", "TXT"])
        self.assertEqual([f["group"] for f in plan["formats"][::3]], ["成品图片", "阅读分享", "继续编辑"])
        targets = {f["name"]: f["target"] for f in plan["formats"]}
        self.assertEqual(targets["PNG"], str(folder))
        self.assertEqual(targets["JPEG"], str(folder / "JPEG"))
        self.assertEqual(targets["PSD"], str(folder / "PSD"))
        self.assertEqual(targets["EPUB"], str(folder / f"{path.stem}.epub"))
        png_format = plan["formats"][0]
        self.assertEqual(png_format["summary"], "每页一份   ·   3 个文件")
        self.assertIn("保留清晰线条和透明背景", png_format["description"])
        self.assertEqual(plan["formats"][3]["summary"], "整章合并为 1 个文件")
        self.assertEqual([d["value"] for d in plan["directions"]], ["auto", "rtl", "ltr"])
        self.assertIsNone(plan["lastOutput"])

        elsewhere = self.root / "交付"
        moved = self.ok("GET", "/api/export/plan", params={"folder": str(elsewhere)})
        self.assertEqual(moved["formats"][4]["target"], str(elsewhere / f"{path.stem}.pdf"))
        self.refused("GET", "/api/export/plan", 400, "完整路径", params={"folder": "相对/路径"})

    def test_png_export_reports_each_page_and_marks_the_chapter_exported(self):
        self.chapter(3)
        self.assertEqual(self.ok("GET", "/api/export/output")["message"],
                         f"还没有导出过。导出后会放在工程旁的「{self.folder().name}」文件夹。")
        self.assertFalse(self.state()["exportUpToDate"])
        result = self.wait(self.ok("POST", "/api/export/start", json={"extension": ".png"}))
        folder = self.folder()
        self.assertEqual(result["message"], f"已导出 3 页到「{folder.name}」。")
        self.assertEqual(result["folder"], str(folder))
        self.assertEqual(sorted(p.name for p in folder.glob("*.png")), ["01.png", "02.png", "03.png"])
        self.assertEqual(self.progress[-1], (3, 3))
        workflow = self.state()
        self.assertTrue(workflow["exportUpToDate"])
        self.assertEqual(workflow["task"]["action"], "open")
        self.assertEqual(workflow["task"]["title"], "已导出全章 3 页")
        self.assertTrue(workflow["steps"][4]["done"])
        self.assertEqual(self.ok("GET", "/api/export/output")["path"], str(folder))
        self.assertEqual(self.ok("GET", "/api/export/plan")["lastOutput"], str(folder))

        # A page file moved away (the folder kept): not 已导出 any more, and it says why.
        moved = folder / "02.png"
        moved.rename(self.root / f"挪走-{time.monotonic_ns()}.png")
        workflow = self.state()
        self.assertFalse(workflow["exportUpToDate"])
        self.assertEqual((workflow["task"]["title"], workflow["task"]["action"]), ("导出的成品找不到了", "export"))
        self.assertFalse(workflow["steps"][4]["done"])
        self.wait(self.ok("POST", "/api/export/start", json={"extension": ".png"}))
        self.assertTrue(self.state()["exportUpToDate"])

        # The whole folder moved away: 打开导出文件夹 says it was exported there, not "never exported".
        away = self.root / f"整夹挪走-{time.monotonic_ns()}"
        folder.rename(away)
        output = self.ok("GET", "/api/export/output")
        self.assertIsNone(output["path"])
        self.assertIn(f"上次导出到「{folder.name}」，现在找不到这个文件夹了", output["message"])
        self.assertEqual(self.state()["task"]["title"], "导出的成品找不到了")
        away.rename(folder)
        self.assertTrue(self.state()["exportUpToDate"])

        # An older copy put back under an exported name: the folder is complete, but that file is not
        # what this export wrote, so the chapter is not 已导出 (it says the file was replaced).
        old_copy = self.root / f"旧版-{time.monotonic_ns()}.png"
        old_copy.write_bytes((folder / "02.png").read_bytes() + b"old")
        os.replace(old_copy, folder / "02.png")
        workflow = self.state()
        self.assertFalse(workflow["exportUpToDate"])
        self.assertEqual((workflow["task"]["title"], workflow["task"]["action"]), ("导出的成品被换过了", "export"))
        self.wait(self.ok("POST", "/api/export/start", json={"extension": ".png", "replace": True}))
        self.assertTrue(self.state()["exportUpToDate"])

        # An edit after the export: the files no longer match, the step goes out again.
        def touch():
            project = self.ctx.host.session.project
            region = project.bubbles(self.pages[0])[0]
            project.set_translation(region, "改过的译文", "confirmed", "zh-Hans")
        self.ctx.core.run(touch)
        workflow = self.state()
        self.assertFalse(workflow["exportUpToDate"])
        self.assertEqual(workflow["task"]["action"], "export")

    def test_other_image_formats_go_to_their_own_folder(self):
        self.chapter(2)
        result = self.wait(self.ok("POST", "/api/export/start", json={"extension": ".jpg"}))
        self.assertEqual(Path(result["folder"]), self.folder() / "JPEG")
        self.assertEqual(sorted(p.name for p in (self.folder() / "JPEG").iterdir() if not p.name.startswith(".")),
                         ["01.jpg", "02.jpg"])
        result = self.wait(self.ok("POST", "/api/export/start", json={"extension": ".psd"}))
        self.assertEqual(result["message"], "已导出 2 页到「PSD」。")
        self.assertEqual((self.folder() / "PSD" / "01.psd").read_bytes()[:4], b"8BPS")

    def test_a_chapter_file_is_replaced_only_when_asked(self):
        path = self.chapter(2)
        target = self.folder() / f"{path.stem}.cbz"
        result = self.wait(self.ok("POST", "/api/export/start", json={"extension": ".cbz"}))
        self.assertEqual(result["message"], f"已导出到「{self.folder().name}」：{target.name}")
        with ZipFile(target) as archive:
            self.assertEqual(archive.namelist(), ["0001.png", "0002.png"])
        self.assertTrue(self.ok("GET", "/api/export/plan")["formats"][3]["exists"])
        self.refused("POST", "/api/export/start", 409, f"「{target.name}」已经存在，要替换它吗？",
                     json={"extension": ".cbz"})
        self.wait(self.ok("POST", "/api/export/start", json={"extension": ".cbz", "replace": True,
                                                             "seen": self.seen(".cbz")}))

        self.wait(self.ok("POST", "/api/export/start", json={"extension": ".txt"}))
        text = (self.folder() / f"{path.stem}.txt").read_text(encoding="utf-8-sig")
        self.assertIn("1. 阿明 → 小林\n原文1\n译文1", text)
        self.wait(self.ok("POST", "/api/export/start", json={"extension": ".json"}))
        data = json.loads((self.folder() / f"{path.stem}.json").read_text(encoding="utf-8"))
        self.assertEqual(data["pages"][1]["bubbles"][0]["translation"], "译文2")

        elsewhere = self.root / "交付" / "EPUB"
        result = self.wait(self.ok("POST", "/api/export/start",
                                   json={"extension": ".epub", "folder": str(elsewhere), "direction": "ltr"}))
        self.assertTrue((elsewhere / f"{path.stem}.epub").is_file())
        self.assertEqual(self.ok("GET", "/api/export/output")["path"], str(elsewhere))
        self.assertIn("阅读方向", self.failed(self.ok("POST", "/api/export/start",
                                                     json={"extension": ".pdf", "direction": "up"})))
        self.refused("POST", "/api/export/start", 400, "不支持该导出格式", json={"extension": ".gif"})

    def test_one_page_its_sound_effects_and_the_book_saved_elsewhere(self):
        path = self.chapter(2)
        page = self.pages[1]
        suggestion = self.ok("GET", "/api/export/suggest", params={"kind": "page", "pageId": page})
        self.assertEqual(suggestion, {"folder": str(path.parent), "name": "02-译文.png"})
        self.assertEqual(self.ok("GET", "/api/export/suggest", params={"kind": "effects", "pageId": page})["name"],
                         "02-拟声词.png")
        self.assertEqual(self.ok("GET", "/api/export/suggest", params={"kind": "book"})["name"], f"{path.stem}.cbz")

        target = self.root / "单页" / "二"
        self.assertEqual(self.ok("POST", "/api/export/exists", json={"kind": "page", "path": str(target), "pageId": page}),
                         {"path": str(target) + ".png", "exists": False, "seen": ""})
        result = self.wait(self.ok("POST", "/api/export/file",
                                   json={"kind": "page", "path": str(target) + ".webp", "pageId": page}))
        self.assertEqual(result["message"], f"已导出到 {target}.webp")
        self.assertEqual((self.root / "单页" / "二.webp").read_bytes()[8:12], b"WEBP")
        self.wait(self.ok("POST", "/api/export/file", json={"kind": "effects", "path": str(target), "pageId": page}))
        self.assertTrue((self.root / "单页" / "二.png").is_file())
        book = self.root / "单页" / "全章"
        self.assertEqual(self.wait(self.ok("POST", "/api/export/file", json={"kind": "book", "path": str(book)}))["path"],
                         str(book) + ".cbz")
        self.assertTrue(self.ok("POST", "/api/export/exists", json={"kind": "book", "path": str(book)})["exists"])
        self.refused("POST", "/api/export/file", 400, "完整路径", json={"kind": "page", "path": "a.png", "pageId": page})
        self.refused("POST", "/api/export/file", 400, "扩展名", json={"kind": "page", "path": str(target) + ".gif",
                                                                    "pageId": page})
        self.refused("POST", "/api/export/file", 404, "找不到这一页", json={"kind": "page", "path": str(target),
                                                                       "pageId": 99999})

    def test_a_file_that_appears_or_changes_while_exporting_is_never_replaced_unasked(self):
        import exports
        path = self.chapter(2)
        target = self.folder() / f"{path.stem}.cbz"
        real = exports._render

        def meanwhile(write):
            """exports._render, with ``write`` done to the target once, as page 1 is drawn."""
            done = []

            def render(project, page_id):
                if not done:
                    done.append(True)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    write()
                return real(project, page_id)
            return mock.patch.object(exports, "_render", render)

        def old_book(name="old.png"):
            with ZipFile(target, "w") as archive:
                archive.writestr(name, b"x")

        def names():
            with ZipFile(target) as archive:
                return archive.namelist()

        # Not there when 导出 was pressed, there before it was written (a sync tool): kept.
        with meanwhile(old_book):
            error = self.failed(self.ok("POST", "/api/export/start", json={"extension": ".cbz"}))
        self.assertIn("出现了同名文件，没有覆盖它", error)
        self.assertEqual(names(), ["old.png"])
        # 替换 without saying which file, or about a file that changed after it was asked about
        # (a different length, as another program would leave it): asked again, the file kept.
        asked = self.seen(".cbz")
        self.refused("POST", "/api/export/start", 409, "要替换", json={"extension": ".cbz", "replace": True})
        old_book("changed-after-asking.png")
        self.refused("POST", "/api/export/start", 409, "在询问之后又被改过，没有替换",
                     json={"extension": ".cbz", "replace": True, "seen": asked})
        self.assertEqual(names(), ["changed-after-asking.png"])
        # Replacing was agreed to, then the file changed again while the chapter was written: kept.
        with meanwhile(lambda: old_book("newer.png")):
            error = self.failed(self.ok("POST", "/api/export/start",
                                        json={"extension": ".cbz", "replace": True, "seen": self.seen(".cbz")}))
        self.assertIn("确认替换之后又被改过", error)
        self.assertEqual(names(), ["newer.png"])
        # Agreed to and unchanged: replaced.
        self.wait(self.ok("POST", "/api/export/start", json={"extension": ".cbz", "replace": True,
                                                             "seen": self.seen(".cbz")}))
        self.assertEqual(names(), ["0001.png", "0002.png"])

        # …另存到…: the same, through what /api/export/exists saw.
        single = self.root / "另存" / "全章.cbz"
        single.parent.mkdir(parents=True, exist_ok=True)
        seen = self.ok("POST", "/api/export/exists", json={"kind": "book", "path": str(single)})["seen"]
        self.assertEqual(seen, "")
        target = single
        with meanwhile(old_book):
            error = self.failed(self.ok("POST", "/api/export/file", json={"kind": "book", "path": str(single), "seen": seen}))
        self.assertIn("出现了同名文件", error)
        self.assertEqual(names(), ["old.png"])
        seen = self.ok("POST", "/api/export/exists", json={"kind": "book", "path": str(single)})["seen"]
        self.wait(self.ok("POST", "/api/export/file", json={"kind": "book", "path": str(single), "seen": seen}))
        self.assertEqual(names(), ["0001.png", "0002.png"])
        leftovers = [p.name for folder in (self.folder(), single.parent) for p in folder.iterdir()
                     if p.name.startswith(".comic-export-")]
        self.assertEqual(leftovers, [])

    def test_export_waits_for_translation_and_dialogue_finding(self):
        self.chapter(1)
        with mock.patch.object(self.ctx.translation, "running", return_value=True):
            self.refused("POST", "/api/export/start", 409, "正在翻译", json={"extension": ".png"})
            self.refused("POST", "/api/export/file", 409, "正在翻译",
                         json={"kind": "book", "path": str(self.root / "x.cbz")})
        with mock.patch.object(self.ctx.scan, "running", return_value=True):
            self.refused("POST", "/api/export/start", 409, "正在找对白", json={"extension": ".png"})


if __name__ == "__main__":
    unittest.main()
