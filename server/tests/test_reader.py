"""作品书架 and the reader (Phase 4a): shelf management, reading progress, pages, bookmarks, in-place edits."""
from __future__ import annotations

import shutil
import time
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from PySide6 import QtCore

import home_view
from server.app import AppContext, create_app
from server.prefs import Folders
from server.tests.test_editor import png
from server.tests.support import PageClient
from storage import Project

TOKEN = "reader-token-321"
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


class ReaderTest(unittest.TestCase):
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

    reading = ""

    def tearDown(self):
        self.ctx.core.run(self.ctx.reader.close)
        self.ctx.core.run(self.ctx.host.close)
        self.reading = ""

    def api(self, method, url, **kwargs):
        """As the page asks: naming the reader opening it was last given (X-Reading-Id)."""
        headers = {**AUTH, **({"X-Reading-Id": self.reading} if self.reading else {}), **kwargs.pop("headers", {})}
        response = self.client.request(method, url, headers=headers, **kwargs)
        if response.status_code == 200 and response.headers.get("content-type", "").startswith("application/json"):
            body = response.json()
            if isinstance(body, dict) and body.get("reading"):
                self.reading = body["reading"]
        return response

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
            time.sleep(0.02)
            job = self.ok("GET", f"/api/jobs/{job['id']}")
        self.assertEqual(job["status"], "done", job.get("error"))
        return job["result"]

    def chapter(self, name: str, pages: int = 2, color: str = "#FFFFFF", colors: tuple = ()) -> Path:
        """A chapter project of ``pages`` pages with one translated line each; left open in the session.
        ``colors`` gives the pages their own pictures (``color`` for the rest)."""
        folder = self.root / f"{name}-{time.monotonic_ns()}"
        folder.mkdir()
        for i in range(1, pages + 1):
            shade = colors[i - 1] if i <= len(colors) else color
            (folder / f"{i:02d}.png").write_bytes(self.ctx.core.run(lambda: png(color=shade)))
        self.wait(self.ok("POST", "/api/import/run", json={"paths": [str(folder)]}))

        def fill():
            project = self.ctx.host.session.project
            for n, page in enumerate(project.pages(), 1):
                region = project.add_bubble(page.id, [(20, 20), (380, 20), (380, 160), (20, 160)])
                project.update_bubble(replace(region, source=f"原文{n}"))
                project.set_translation(project.bubbles(page.id)[0], f"译文{n}", "confirmed", "zh-Hans")
            return project.path
        path = self.ctx.core.run(fill)
        target = path.with_name(f"{name}.comicproj")
        self.ctx.core.run(self.ctx.host.close)
        path.rename(target)
        return target

    def book(self, *names) -> tuple[int, list[Path]]:
        paths = [self.chapter(n) for n in names]
        book = self.ok("POST", "/api/shelf/books", json={"title": f"作品{time.monotonic_ns()}"})["id"]
        self.ok("POST", f"/api/shelf/books/{book}/chapters", json={"paths": [str(p) for p in paths]})
        return book, paths

    def shelf_book(self, book_id) -> dict:
        return next(b for b in self.ok("GET", "/api/shelf")["books"] if b["id"] == book_id)

    # -- 书架

    def test_the_shelf_is_managed_like_the_dialog(self):
        self.refused("POST", "/api/shelf/books", 400, "请输入作品名称", json={"title": "  "})
        book, paths = self.book("第10话", "第2话")
        shelf = self.shelf_book(book)
        self.assertEqual([c["title"] for c in shelf["chapters"]], ["第2话", "第10话"])  # natural order
        first, second = (c["id"] for c in shelf["chapters"])

        self.ok("POST", f"/api/shelf/chapters/{second}/move", json={"offset": -1})
        self.assertEqual([c["title"] for c in self.shelf_book(book)["chapters"]], ["第10话", "第2话"])
        self.ok("PUT", f"/api/shelf/chapters/{first}/read", json={"isRead": True})
        self.assertEqual(self.shelf_book(book)["readCount"], 1)

        moved = paths[0].with_name("搬走的第10话.comicproj")
        paths[0].rename(moved)
        self.assertFalse(next(c for c in self.shelf_book(book)["chapters"] if c["id"] == second)["exists"])
        self.refused("POST", f"/api/shelf/chapters/{second}/relink", 400, "找不到工程文件：第10话.comicproj",
                     json={"path": str(paths[0])})
        not_project = self.root / "随便.comicproj"
        not_project.write_bytes(b"not a database")
        self.refused("POST", f"/api/shelf/chapters/{second}/relink", 400, "文件并非漫画工作台工程：随便.comicproj",
                     json={"path": str(not_project)})
        self.ok("POST", f"/api/shelf/chapters/{second}/relink", json={"path": str(moved)})
        self.assertTrue(all(c["exists"] for c in self.shelf_book(book)["chapters"]))

        # 加入当前工程: the chapter open in the editor.
        self.ok("POST", "/api/projects/open", json={"path": str(paths[1])})
        self.assertEqual(self.ok("POST", f"/api/shelf/books/{book}/current")["count"], 1)
        self.assertEqual(self.shelf_book(book)["chapterCount"], 2)  # already there: no duplicate

        self.ok("DELETE", f"/api/shelf/chapters/{first}")
        self.assertEqual([c["title"] for c in self.shelf_book(book)["chapters"]], ["第10话"])  # relinked, same title
        self.ok("DELETE", f"/api/shelf/books/{book}")
        self.assertFalse(any(b["id"] == book for b in self.ok("GET", "/api/shelf")["books"]))
        self.assertTrue(moved.is_file())  # the projects stay on disk
        self.refused("POST", f"/api/shelf/books/{book}/chapters", 404, "移出书架", json={"paths": [str(moved)]})

    # -- reading

    def test_reading_resumes_where_it_stopped_and_draws_the_lettered_page(self):
        book, paths = self.book("一", "二")
        opened = self.ok("POST", "/api/reader/open", json={"bookId": book})
        self.assertEqual(opened["chapter"]["title"], "一")
        self.assertIsNone(opened["position"])
        self.assertEqual([c["title"] for c in opened["chapters"]], ["一", "二"])
        pages = opened["pages"]
        self.assertEqual(len(pages), 2)
        self.assertGreater(pages[0]["width"], 0)
        self.assertFalse(opened["chapter"]["current"])

        lettered = self.api("GET", f"/api/reader/pages/{pages[0]['id']}/image", params={"k": pages[0]["stamp"], "r": self.reading})
        self.assertEqual(lettered.headers["content-type"], "image/png")
        source = self.api("GET", f"/api/reader/pages/{pages[0]['id']}/image", params={"layer": "source", "r": self.reading})
        self.assertEqual(source.content, self.ctx.core.run(png))
        self.assertNotEqual(lettered.content, source.content)
        detail = self.ok("GET", f"/api/reader/pages/{pages[1]['id']}")
        self.assertEqual(detail["lines"], [{"id": detail["regions"][0]["id"], "number": 1, "source": "原文2",
                                            "translation": "译文2"}])
        self.assertEqual(len(detail["regions"][0]["points"]), 4)

        # The second chapter, half way down its second page, in continuous mode.
        two = self.ok("POST", "/api/reader/go", json={"chapterId": opened["chapters"][1]["id"]})
        self.ok("POST", "/api/reader/progress", json={"chapterId": two["chapter"]["id"],
                                                      "pageId": two["pages"][1]["id"], "offset": 0.5,
                                                      "mode": "continuous"})
        self.assertEqual(self.api("POST", "/api/reader/progress", json={"chapterId": 1, "pageId": 1, "offset": 2,
                                                                         "mode": "paged"}).status_code, 422)
        again = self.ok("POST", "/api/reader/open", json={"bookId": book})
        self.assertEqual(again["chapter"]["title"], "二")
        self.assertEqual(again["position"], {"pageId": two["pages"][1]["id"], "offset": 0.5, "mode": "continuous"})
        self.assertTrue(self.shelf_book(book)["resume"]["started"])

        # Bookmarks: 已收藏第 N 页的当前位置, listed as 第 N 页 · 25%.
        added = self.ok("POST", "/api/reader/bookmarks", json={"pageId": two["pages"][1]["id"], "offset": 0.25})
        self.assertEqual(added["message"], "已收藏第 2 页的当前位置")
        self.assertEqual([m["label"] for m in added["bookmarks"]], ["第 2 页 · 25%"])
        left = self.ok("DELETE", f"/api/reader/bookmarks/{added['bookmarks'][0]['id']}")
        self.assertEqual(left["bookmarks"], [])

        # J-03: a bookmark of chapter 二 shown by mistake in chapter 一 is not removed from there.
        mark = self.ok("POST", "/api/reader/bookmarks", json={"pageId": two["pages"][1]["id"], "offset": 0})["bookmarks"][0]
        self.ok("POST", "/api/reader/go", json={"chapterId": opened["chapters"][0]["id"]})
        self.refused("DELETE", f"/api/reader/bookmarks/{mark['id']}", 404, "不属于正在阅读的这一章")
        back = self.ok("POST", "/api/reader/go", json={"chapterId": two["chapter"]["id"]})
        self.assertEqual([m["id"] for m in back["bookmarks"]], [mark["id"]])
        self.assertEqual(self.ok("DELETE", f"/api/reader/bookmarks/{mark['id']}")["bookmarks"], [])

        # A chapter whose file went away says so instead of failing.
        paths[0].rename(paths[0].with_suffix(".bak"))
        gone = self.ok("POST", "/api/reader/go", json={"chapterId": opened["chapters"][0]["id"]})
        self.assertEqual(gone["pages"], [])
        self.assertIn("无法打开本章，请在书架核对工程路径。", gone["message"])
        empty = self.ok("POST", "/api/shelf/books", json={"title": "空作品"})["id"]
        self.assertEqual(self.ok("POST", "/api/reader/open", json={"bookId": empty})["message"], "这部作品尚未添加章节。")
        self.refused("POST", "/api/reader/open", 404, "移出书架", json={"bookId": 99999})

    def test_a_line_is_corrected_in_place_and_the_page_redrawn(self):
        book, paths = self.book("校改")
        opened = self.ok("POST", "/api/reader/open", json={"bookId": book})
        page = opened["pages"][0]
        bubble = self.ok("GET", f"/api/reader/pages/{page['id']}")["regions"][0]["id"]
        edit = self.ok("GET", f"/api/reader/pages/{page['id']}/bubbles/{bubble}")
        self.assertEqual((edit["source"], edit["translation"]), ("原文1", "译文1"))
        self.assertRegex(edit["info"], r"^实际 \d+ px · \d+ 行$")
        self.assertFalse(edit["changed"])
        png_bytes = self.api("GET", "/api/reader/draft.png", params={"k": edit["preview"]["key"]}).content
        self.assertEqual(png_bytes[:4], b"\x89PNG")

        draft = self.ok("POST", "/api/reader/draft", json={"pageId": page["id"], "bubbleId": bubble,
                                                           "fields": {"translation": "改好的一句很长很长的译文"}})
        self.assertTrue(draft["changed"])
        self.assertNotEqual(draft["preview"]["key"], edit["preview"]["key"])

        saved = self.ok("POST", "/api/reader/save", json={
            "pageId": page["id"], "bubbleId": bubble, "base": edit["base"],
            "fields": {"translation": "改好的译文", "speaker": " 阿明 "}})
        self.assertEqual(saved["message"], "已保存这句对白。")
        self.assertNotEqual(saved["stamp"], page["stamp"])
        again = self.ok("GET", f"/api/reader/pages/{page['id']}/bubbles/{bubble}")
        self.assertEqual((again["translation"], again["speaker"]), ("改好的译文", "阿明"))
        # The snapshot it was shown is gone now: an old base is refused.
        self.refused("POST", "/api/reader/save", 400, "已在别处修改", json={
            "pageId": page["id"], "bubbleId": bubble, "base": edit["base"], "fields": {"translation": "再改"}})
        self.refused("GET", f"/api/reader/pages/{page['id']}/bubbles/99999", 404, "已移动或删除")

        # The chapter open in the editor waits for a running translation, like any other edit of it.
        self.ok("POST", "/api/projects/open", json={"path": str(paths[0])})
        opened = self.ok("POST", "/api/reader/open", json={"bookId": book})
        self.assertTrue(opened["chapter"]["current"])
        with mock.patch.object(self.ctx.translation, "running", return_value=True):
            self.refused("POST", "/api/reader/save", 409, "正在翻译", json={
                "pageId": page["id"], "bubbleId": bubble, "base": again["base"], "fields": {"translation": "x"}})
        saved = self.ok("POST", "/api/reader/save", json={
            "pageId": page["id"], "bubbleId": bubble, "base": again["base"], "fields": {"source": "改过的原文"}})
        self.assertTrue(saved["current"])
        bubbles = self.ctx.core.run(lambda: self.ctx.host.session.project.bubbles(page["id"]))
        self.assertEqual((bubbles[0].source, bubbles[0].source_origin), ("改过的原文", "manual"))


    def test_another_project_copied_over_the_chapter_is_drawn_from_its_own_pictures(self):
        book, (path,) = self.book("换过的文件")
        other = self.chapter("另一份", color="#2040C0")          # same pages and lines, another picture

        def page_image():
            opened = self.ok("POST", "/api/reader/open", json={"bookId": book})
            page = opened["pages"][0]
            lettered = self.api("GET", f"/api/reader/pages/{page['id']}/image", params={"k": page["stamp"], "r": self.reading})
            self.assertEqual(lettered.status_code, 200)
            bubble = self.ok("GET", f"/api/reader/pages/{page['id']}")["regions"][0]["id"]
            edit = self.ok("GET", f"/api/reader/pages/{page['id']}/bubbles/{bubble}")
            preview = self.api("GET", "/api/reader/draft.png", params={"k": edit["preview"]["key"]}).content
            self.ctx.core.run(self.ctx.reader.close)
            return page["stamp"], lettered.content, edit["preview"]["key"], preview

        stamp, before, key, preview = page_image()
        time.sleep(0.05)
        shutil.copyfile(other, path)
        stamp_again, after, key_again, preview_again = page_image()
        self.assertEqual(stamp_again, stamp)                    # nothing in the chapter tells them apart…
        self.assertNotEqual(after, before)                      # …but the page is drawn from the new file
        self.assertNotEqual(key_again, key)
        self.assertNotEqual(preview_again, preview)

    def test_a_line_corrected_after_another_project_was_copied_over_the_open_chapter_is_not_saved(self):
        self.copied_over_is_refused("被覆盖的章", colors=("#2040C0", "#2040C0"))

    def test_another_version_with_the_same_page_but_other_pages_copied_over_is_refused_too(self):
        # The page being corrected is the same picture with the same lines; the next page is not.
        self.copied_over_is_refused("被另一版覆盖的章", colors=("#FFFFFF", "#2040C0"))

    def test_a_page_version_chosen_elsewhere_while_reading_asks_for_the_chapter_again(self):
        # The editor choosing another version of a page is told from a file put in place no more
        # than by its pictures: the line is not saved, and saves again once the chapter is reopened.
        book, (path,) = self.book("阅读中换版本")
        opened = self.ok("POST", "/api/reader/open", json={"bookId": book})
        page = opened["pages"][0]
        bubble = self.ok("GET", f"/api/reader/pages/{page['id']}")["regions"][0]["id"]
        edit = self.ok("GET", f"/api/reader/pages/{page['id']}/bubbles/{bubble}")

        def clean():
            with closing(Project.open(path)) as project:
                project.add_version(project.pages()[1].id, png(color="#2040C0"))
        self.ctx.core.run(clean)
        self.refused("POST", "/api/reader/save", 400, "处理版本", json={
            "pageId": page["id"], "bubbleId": bubble, "base": edit["base"], "fields": {"translation": "换版本时改的"}})
        self.ctx.core.run(self.ctx.reader.close)
        self.ok("POST", "/api/reader/open", json={"bookId": book})
        edit = self.ok("GET", f"/api/reader/pages/{page['id']}/bubbles/{bubble}")
        saved = self.ok("POST", "/api/reader/save", json={
            "pageId": page["id"], "bubbleId": bubble, "base": edit["base"], "fields": {"translation": "重开后改的"}})
        self.assertTrue(saved["saved"])

    def test_another_version_of_the_same_import_copied_over_is_refused_too(self):
        # Every imported picture the same: the other version shows a cleaned picture on page 2.
        self.copied_over_is_refused("被同源版本覆盖的章", colors=("#FFFFFF", "#FFFFFF"), cleaned=1)

    def copied_over_is_refused(self, name, colors, cleaned=None):
        book, (path,) = self.book(name)
        other = self.chapter(f"{name}的另一份", colors=colors)      # same page numbers, versions and lines
        if cleaned is not None:
            def clean():
                with closing(Project.open(other)) as project:
                    project.add_version(project.pages()[cleaned].id, png(color="#2040C0"))
            self.ctx.core.run(clean)
        opened = self.ok("POST", "/api/reader/open", json={"bookId": book})
        page = opened["pages"][0]
        bubble = self.ok("GET", f"/api/reader/pages/{page['id']}")["regions"][0]["id"]
        edit = self.ok("GET", f"/api/reader/pages/{page['id']}/bubbles/{bubble}")
        # Renaming the open file away is refused on Windows; copying over it in place is not.
        shutil.copyfile(other, path)
        self.refused("POST", "/api/reader/save", 400, "被换成另一份", json={
            "pageId": page["id"], "bubbleId": bubble, "base": edit["base"], "fields": {"translation": "只给红色这份的译文"}})
        self.ctx.core.run(self.ctx.reader.close)

        def first_line(of):
            with closing(Project.open(of, readonly=True)) as project:
                return project.bubbles(project.pages()[0].id)[0]
        line = self.ctx.core.run(lambda: first_line(path))
        self.assertEqual((line.translation, line.translation_state), ("译文1", "confirmed"))

        # Opened again, the chapter is the file now at the path, and saves as usual.
        opened = self.ok("POST", "/api/reader/open", json={"bookId": book})
        edit = self.ok("GET", f"/api/reader/pages/{page['id']}/bubbles/{bubble}")
        saved = self.ok("POST", "/api/reader/save", json={
            "pageId": page["id"], "bubbleId": bubble, "base": edit["base"], "fields": {"translation": "重开后改的译文"}})
        self.assertTrue(saved["saved"])

    def test_a_line_s_preview_shows_its_neighbours_as_they_are_now(self):
        book, (path,) = self.book("邻句")

        def add_neighbour(text):
            def work():
                with closing(Project.open(path)) as project:
                    with project.transaction():
                        page = project.pages()[0]
                        lines = project.bubbles(page.id)
                        if len(lines) < 2:
                            region = project.add_bubble(page.id, [(20, 200), (380, 200), (380, 340), (20, 340)])
                            project.update_bubble(replace(region, source="邻句原文"))
                            lines = project.bubbles(page.id)
                        project.set_translation(lines[1], text, "confirmed", "zh-Hans")
            self.ctx.core.run(work)

        add_neighbour("OLD 111")
        opened = self.ok("POST", "/api/reader/open", json={"bookId": book})
        page = opened["pages"][0]
        bubble = self.ok("GET", f"/api/reader/pages/{page['id']}")["regions"][0]["id"]
        first = self.ok("GET", f"/api/reader/pages/{page['id']}/bubbles/{bubble}")
        self.ctx.core.run(self.ctx.reader.close)
        add_neighbour("NEW 7777777")                            # the line next to it, changed elsewhere
        self.ok("POST", "/api/reader/open", json={"bookId": book})
        again = self.ok("GET", f"/api/reader/pages/{page['id']}/bubbles/{bubble}")
        self.assertNotEqual(again["preview"]["key"], first["preview"]["key"])

    def test_a_window_left_on_another_chapter_neither_reads_nor_writes_the_one_open_now(self):
        # Two chapters made alike: page 1, line 1 carry the same text, so the old snapshot of one
        # would match the other. Window A shows chapter 1; window B then opens chapter 2.
        book, paths = self.book("窗口第1话", "窗口第2话")
        one = self.ok("POST", "/api/reader/open", json={"bookId": book})
        page = one["pages"][0]
        bubble = self.ok("GET", f"/api/reader/pages/{page['id']}")["regions"][0]["id"]
        edit = self.ok("GET", f"/api/reader/pages/{page['id']}/bubbles/{bubble}")
        a = self.reading
        two = self.ok("POST", "/api/reader/open", json={"bookId": book, "chapterId": one["chapters"][1]["id"]})
        b = self.reading
        self.assertNotEqual(a, b)

        # A's save of a line of chapter 1 is refused: chapter 2 is the one open now.
        self.refused("POST", "/api/reader/save", 404, "阅读器已在别处换了章节或关闭", headers={"X-Reading-Id": a},
                     json={"pageId": page["id"], "bubbleId": bubble, "base": edit["base"],
                           "fields": {"translation": "只属于第一章"}})
        for request in (("GET", f"/api/reader/pages/{page['id']}"),
                        ("GET", f"/api/reader/pages/{page['id']}/bubbles/{bubble}"),
                        ("POST", "/api/reader/go", {"chapterId": one["chapters"][0]["id"]}),
                        ("POST", "/api/reader/bookmarks", {"pageId": page["id"], "offset": 0.5})):
            method, url, *body = request
            self.refused(method, url, 404, "请从书架重新打开", headers={"X-Reading-Id": a},
                         **({"json": body[0]} if body else {}))
        self.refused("GET", f"/api/reader/pages/{page['id']}", 404, "请从书架重新打开", headers={"X-Reading-Id": ""})
        self.assertEqual(self.api("GET", f"/api/reader/pages/{page['id']}/image", params={"r": a}).status_code, 404)

        def translations():
            from storage import Project
            out = []
            for path in paths:
                project = Project.open(path, readonly=True)
                try:
                    out.append(project.bubbles(project.pages()[0].id)[0].translation)
                finally:
                    project.close()
            return out
        self.assertEqual(self.ctx.core.run(translations), ["译文1", "译文1"])

        # Where A stopped reading, sent late: refused, B's place to resume is kept.
        self.ok("POST", "/api/reader/progress", headers={"X-Reading-Id": b}, json={
            "chapterId": two["chapter"]["id"], "pageId": two["pages"][0]["id"], "offset": 0.25, "mode": "paged"})
        self.refused("POST", "/api/reader/progress", 404, "请从书架重新打开", headers={"X-Reading-Id": a}, json={
            "chapterId": one["chapter"]["id"], "pageId": page["id"], "offset": 0.0, "mode": "paged"})
        self.refused("POST", "/api/reader/progress", 404, "请从书架重新打开", headers={"X-Reading-Id": ""}, json={
            "chapterId": two["chapter"]["id"], "pageId": two["pages"][0]["id"], "offset": 0.0, "mode": "paged"})
        resume = self.shelf_book(book)["resume"]
        self.assertEqual(resume["chapterId"], two["chapter"]["id"])

        # A's late close (from leaving the reader before) leaves B's chapter open; so does a close
        # that names no opening at all (a reader left before it learned its own).
        self.ok("POST", "/api/reader/close", headers={"X-Reading-Id": a})
        self.ok("POST", "/api/reader/close", headers={"X-Reading-Id": ""})
        self.assertEqual(self.ok("GET", f"/api/reader/pages/{two['pages'][0]['id']}",
                                 headers={"X-Reading-Id": b})["lines"][0]["translation"], "译文1")
        saved = self.ok("POST", "/api/reader/save", headers={"X-Reading-Id": b}, json={
            "pageId": two["pages"][0]["id"], "bubbleId": bubble, "base": edit["base"],
            "fields": {"translation": "第二章的新译文"}})
        self.assertTrue(saved["saved"])
        self.assertEqual(self.ctx.core.run(translations), ["译文1", "第二章的新译文"])
        # B's own close does let go of it.
        self.ok("POST", "/api/reader/close", headers={"X-Reading-Id": b})
        self.refused("GET", f"/api/reader/pages/{two['pages'][0]['id']}", 404, "请从书架重新打开",
                     headers={"X-Reading-Id": b})
        # ?all=1 (tests, shutting down) lets go of whatever is open.
        self.ok("POST", "/api/reader/open", json={"bookId": book})
        self.ok("POST", "/api/reader/close", params={"all": 1}, headers={"X-Reading-Id": ""})
        self.refused("GET", f"/api/reader/pages/{page['id']}", 404, "请从书架重新打开")

    def test_an_open_asked_earlier_never_replaces_a_later_one_and_places_keep_their_order(self):
        book, _paths = self.book("次序第1话", "次序第2话")
        later = self.ok("POST", "/api/reader/open", json={"bookId": book, "sent": 2000})
        b = self.reading
        # An open asked before it (held up on its way) arrives after: refused, B stays open.
        self.refused("POST", "/api/reader/open", 409, "这次打开没有生效", json={"bookId": book, "sent": 1000})
        self.assertEqual(self.api("GET", f"/api/reader/pages/{later['pages'][0]['id']}",
                                  headers={"X-Reading-Id": b}).status_code, 200)
        # One asked after it opens as before.
        self.ok("POST", "/api/reader/open", json={"bookId": book, "sent": 3000})
        c = self.reading
        self.assertNotEqual(b, c)
        chapter, pages = later["chapter"]["id"], later["pages"]

        def place(seq, offset):
            return self.ok("POST", "/api/reader/progress", headers={"X-Reading-Id": c}, json={
                "chapterId": chapter, "pageId": pages[0]["id"], "offset": offset, "mode": "paged", "seq": seq})
        self.assertTrue(place(2, 0.5)["saved"])
        self.assertFalse(place(1, 0.1)["saved"])          # sent before, arrived after: not written over it
        self.ok("POST", "/api/reader/close", headers={"X-Reading-Id": c})
        again = self.ok("POST", "/api/reader/open", json={"bookId": book, "chapterId": chapter})
        self.assertEqual(again["position"]["offset"], 0.5)
        self.ok("POST", "/api/reader/close", headers={"X-Reading-Id": self.reading})

if __name__ == "__main__":
    unittest.main()
