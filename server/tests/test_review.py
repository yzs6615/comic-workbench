"""整章校对 (Phase 3b): the dialog's checks, draft previews, linked saves, phrase memory, reloads."""
from __future__ import annotations

import time
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from PySide6 import QtCore

import home_view
from library_store import LibraryStore
from server.app import AppContext, create_app
from server.prefs import Folders
from server.tests.test_editor import png
from server.tests.support import PageClient, update

TOKEN = "review-token-456"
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


class ReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.ctx = AppContext.create(folders=Folders(cls.root / "projects", cls.root / "data" / "library.sqlite3"),
                                    token=TOKEN, web_root=None)
        cls.client = PageClient(create_app(cls.ctx), cls.ctx)
        # 逐句定稿: the dialog's checks in full, an untouched machine draft among them.
        cls.client.request("PUT", "/api/prefs", headers=AUTH, json={"autoFind": False, "reviewMode": "every"})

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
        while job["status"] == "running":
            time.sleep(0.03)
            job = self.ok("GET", f"/api/jobs/{job['id']}")
        self.assertEqual(job["status"], "done", job.get("error"))
        return job["result"]

    def chapter(self, lines, name="chapter"):
        """A chapter whose pages hold these (source, translation, state, speaker, listener) lines."""
        folder = self.root / f"{name}-{time.monotonic_ns()}"
        folder.mkdir()
        data = self.ctx.core.run(png)
        for i in range(1, len(lines) + 1):
            (folder / f"{i:02d}.png").write_bytes(data)
        result = self.wait(self.ok("POST", "/api/import/run", json={"paths": [str(folder)]}))
        pages = [p["id"] for p in result["pages"]]

        def fill():
            project = self.ctx.host.session.project
            ids = []
            for page, rows in zip(pages, lines):
                for n, (source, target, state, speaker, listener) in enumerate(rows):
                    y = 20 + n * 160
                    region = project.add_bubble(page, [(20, y), (380, y), (380, y + 140), (20, y + 140)])
                    project.update_bubble(replace(region, source=source, speaker=speaker, listener=listener))
                    region = project.bubbles(page)[n]
                    if target:
                        region = project.set_translation(region, target, state, "zh-Hans")
                    ids.append(region.id)
            return ids
        self.pages = pages
        return self.ctx.core.run(fill)

    def scan(self) -> dict:
        return self.wait(self.ok("POST", "/api/review/scan"))

    def line(self, review, ident) -> dict:
        return next(line for line in review["lines"] if line["id"] == ident)

    def save(self, review, ident, text, **extra) -> dict:
        line = self.line(review, ident)
        body = {"id": ident, "base": line["base"], "text": text, "expectedRule": line["rule"],
                "expectedPair": line["pair"] and {"reveal": line["pair"]["reveal"], "secret": line["pair"]["secret"]}}
        if extra.get("partner"):
            body["partnerBase"] = self.line(review, extra["partner"])["base"]
        return self.ok("POST", "/api/review/save", json={**body, **extra})

    # -- opening

    def test_only_anomalies_leaves_untouched_drafts_out_of_the_checklist(self):
        missing, draft = self.chapter([[("先生", "", "empty", "甲", "乙"),
                                        ("行くぞ", "走吧", "machine", "甲", "乙")]])
        self.ok("PUT", "/api/prefs", json={"reviewMode": "anomalies"})
        try:
            review = self.scan()
            self.assertEqual(self.line(review, missing)["issues"], ["漏译"])
            self.assertEqual(self.line(review, draft)["issues"], [])
            self.assertEqual(self.line(review, draft)["rank"], 5)
            self.assertEqual(review["pending"], 1)
        finally:
            self.ok("PUT", "/api/prefs", json={"reviewMode": "every"})

    def test_scan_lists_every_line_with_the_dialogs_checks_and_order(self):
        missing, draft, done = self.chapter([[("先生", "", "empty", "甲", "乙"),
                                               ("行くぞ", "走吧", "machine", "", ""),
                                               ("はい", "好的", "confirmed", "甲", "乙")]])
        self.ctx.core.run(lambda: self.ctx.host.session.project.save_translation_metadata(
            {"glossary": [{"source": "はい", "target": "是"}]}))
        review = self.scan()
        self.assertEqual([line["id"] for line in review["lines"]], [missing, draft, done])
        self.assertEqual(self.line(review, missing)["issues"], ["漏译"])
        self.assertEqual(self.line(review, draft)["issues"], ["说话人待核对", "机器稿待定稿"])
        self.assertEqual(self.line(review, done)["issues"], ["核对译名「はい → 是」"])
        self.assertEqual([self.line(review, i)["rank"] for i in (missing, draft, done)], [0, 3, 2])
        self.assertEqual(self.line(review, draft)["location"], "第 1 页 · 2 句")
        self.assertEqual(review["pending"], 3)
        self.assertIn("书架", review["note"])

    def test_an_empty_chapter_says_so_and_nothing_is_open(self):
        self.ok("POST", "/api/projects/new", json={"name": "空章"})
        self.refused("POST", "/api/review/scan", 400, "请先导入漫画")
        self.chapter([[]])
        self.assertEqual(self.scan(), {"empty": True, "message": "本章还没有对白。请先识别文字或手动画框。"})
        self.refused("POST", "/api/review/reload", 404, "已过期", json={"id": 1})

    def test_a_draft_previews_its_lettering_and_fit_without_saving(self):
        (ident,) = self.chapter([[("先生", "老师", "machine", "甲", "乙")]])
        self.scan()
        page = self.pages[0]
        blank = self.ok("POST", "/api/review/draft", json={"pageId": page, "bubbleId": ident, "text": ""})
        self.assertEqual((blank["info"], blank["ink"]), ("待翻译", None))
        shown = self.ok("POST", "/api/review/draft", json={"pageId": page, "bubbleId": ident, "text": "老师好"})
        self.assertRegex(shown["info"], r"^\d+ px · \d+ 行$")
        picture = self.api("GET", f"/api/session/pages/{page}/bubbles/{ident}/draft.png",
                           params={"k": shown["ink"]["key"]})
        self.assertEqual((picture.status_code, picture.content[:4]), (200, b"\x89PNG"))
        long = self.ok("POST", "/api/review/draft", json={"pageId": page, "bubbleId": ident, "text": "很长" * 400})
        self.assertLess(int(long["info"].split()[0]), int(shown["info"].split()[0]))
        stored = self.ctx.core.run(lambda: self.ctx.host.session.project.bubbles(page)[0])
        self.assertEqual(stored.translation, "老师")

    # -- saving

    def test_saving_an_unchanged_draft_finalises_it_and_a_stale_page_is_refused(self):
        draft, other = self.chapter([[("行くぞ", "走吧", "machine", "甲", "乙"), ("はい", "好", "machine", "甲", "乙")]])
        review = self.scan()
        stale = self.line(review, other)["base"]
        review = self.save(review, draft, "走吧")
        self.assertEqual(self.line(review, draft)["state"], "confirmed")
        self.assertEqual(self.line(review, draft)["issues"], [])
        self.assertEqual(review["pending"], 1)
        review = self.save(review, other, "好的")
        self.assertEqual((self.line(review, other)["state"], self.line(review, other)["target"]), ("manual", "好的"))
        self.refused("POST", "/api/review/save", 400, "对白或排字已经变化",
                     json={"id": other, "base": stale, "text": "好"})

    def test_a_foreshadowing_pair_keeps_its_secret_out_of_the_setup(self):
        setup, reveal = self.chapter([[("あの人", "那个人", "manual", "甲", "乙")],
                                      [("先生だ", "", "empty", "甲", "乙")]])
        review = self.scan()
        self.refused("POST", "/api/review/save", 400, "铺垫中已出现谜底「老师」", json={
            "id": setup, "base": self.line(review, setup)["base"], "text": "老师", "partner": reveal,
            "partnerBase": self.line(review, reveal)["base"], "otherText": "是老师", "secret": "老师"})
        review = self.save(review, setup, "那个人", partner=reveal, otherText="是老师", secret="老师")
        self.assertEqual(self.line(review, setup)["pair"], {"reveal": reveal, "secret": "老师", "hidden": False})
        self.assertEqual(self.line(review, reveal)["target"], "是老师")
        # The canvas keeps the same promise.
        refused = self.api("POST", f"/api/session/pages/{self.pages[0]}/edit",
                           json=update(self.client, self.pages[0], setup, {"translation": "老师来了"}, AUTH))
        self.assertEqual(refused.status_code, 400)
        self.assertIn("谜底「老师」", refused.json()["detail"])

    def test_remembered_wording_reaches_the_next_chapter_on_the_same_shelf(self):
        (first,) = self.chapter([[("先生", "", "empty", "", "")]], "first")
        review = self.scan()
        self.refused("POST", "/api/review/save", 400, "请先回画布填写说话人和听话人", json={
            "id": first, "base": self.line(review, first)["base"], "text": "老师", "scope": 1,
            "phrase": "先生", "wording": "老师"})
        review = self.save(review, first, "老师", scope=2, phrase="先生", wording="老师")
        self.assertEqual(self.line(review, first)["rule"], {"phrase": "先生", "wording": "老师", "byRole": False})
        earlier = self.ctx.core.run(lambda: self.ctx.host.session.project.path)
        (later,) = self.chapter([[("先生、おはよう", "先生早", "machine", "甲", "乙")]], "later")
        current = self.ctx.core.run(lambda: self.ctx.host.session.project.path)
        self.ctx.folders.library.parent.mkdir(parents=True, exist_ok=True)
        with closing(LibraryStore(self.ctx.folders.library)) as shelf:
            shelf.add_chapters(shelf.create_book("师生").id, [earlier, current])
        review = self.scan()
        line = self.line(review, later)
        self.assertEqual(review["note"], "《师生》 · 读取前章译法 1 条")
        self.assertIn("有前章建议", line["issues"])
        self.assertEqual(line["hints"][0]["wording"], "老师")
        self.assertTrue(line["hints"][0]["text"].startswith("先生 → 老师   ·   全作品   ·   "))

    def test_reload_takes_the_latest_text_and_a_deleted_line_is_named(self):
        ident, gone = self.chapter([[("先生", "老师", "machine", "甲", "乙"), ("はい", "好", "machine", "甲", "乙")]])
        review = self.scan()

        def outside():
            project = self.ctx.host.session.project
            bubble, other = project.bubbles(self.pages[0])
            project.update_bubble(replace(bubble, translation="老师们"))
            project.delete_regions(self.pages[0], [other.id])
        self.ctx.core.run(outside)
        self.refused("POST", "/api/review/save", 400, "对白或排字已经变化",
                     json={"id": ident, "base": self.line(review, ident)["base"], "text": "老师"})
        review = self.ok("POST", "/api/review/reload", json={"id": ident})
        self.assertEqual(self.line(review, ident)["target"], "老师们")
        self.refused("POST", "/api/review/reload", 400, "对白已删除或已切换页面版本", json={"id": gone})

    def test_saving_waits_for_a_running_translation(self):
        (ident,) = self.chapter([[("先生", "老师", "machine", "甲", "乙")]])
        review = self.scan()
        with mock.patch.object(self.ctx.translation, "running", return_value=True):
            self.refused("POST", "/api/review/save", 409, "正在翻译",
                         json={"id": ident, "base": self.line(review, ident)["base"], "text": "老师"})
            self.refused("POST", "/api/review/scan", 409, "正在翻译")


if __name__ == "__main__":
    unittest.main()
