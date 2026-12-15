"""The editor API (Phase 2): page detail, lettering layers, every canvas edit, undo, dialogue scan."""
from __future__ import annotations

import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import numpy as np
from PySide6 import QtCore

import auto_dialogue
import home_view
from server import imaging
from server.app import AppContext, create_app
from server.prefs import Folders
from server.tests.support import PageClient

TOKEN = "editor-token-456"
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


def png(width=400, height=560, color="#FFFFFF") -> bytes:
    from PySide6.QtGui import QColor, QImage
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    return imaging.encode(image)


def square(x, y, w, h):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


class FakeFinder:
    """Stands in for the detection models: one dialogue per page, after a short pause."""

    def __init__(self, delay=0.05):
        self.delay = delay
        self.calls = 0

    def find(self, image, skip_boxes=(), artwork=False):
        self.calls += 1
        time.sleep(self.delay)
        return [auto_dialogue.FoundDialogue([(20.0, 20.0), (120.0, 20.0), (120.0, 90.0), (20.0, 90.0)],
                                            "テスト", True, 0.9, True)]


class EditorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.root = root
        cls.ctx = AppContext.create(folders=Folders(root / "projects", root / "data" / "library.sqlite3"),
                                    token=TOKEN, web_root=None)
        cls.client = PageClient(create_app(cls.ctx), cls.ctx)
        cls.api("PUT", "/api/prefs", json={"autoFind": False})

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        cls.ctx.close()
        cls.tmp.cleanup()

    def tearDown(self):
        self.ctx.scan.cancel()
        self.ctx.scan.join(10)
        self.ctx.core.run(self.ctx.host.close)

    @classmethod
    def api(cls, method, url, **kwargs):
        return cls.client.request(method, url, headers=AUTH, **kwargs)

    def ok(self, method, url, **kwargs) -> dict:
        response = self.api(method, url, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def edit(self, page_id, op, **body) -> dict:
        return self.ok("POST", f"/api/session/pages/{page_id}/edit", json={"op": op, **body})

    def chapter(self, pages=2) -> list[int]:
        folder = self.root / f"pages-{time.monotonic_ns()}"
        folder.mkdir()
        data = self.ctx.core.run(png)
        for i in range(1, pages + 1):
            (folder / f"{i:02d}.png").write_bytes(data)
        job = self.ok("POST", "/api/import/run", json={"paths": [str(folder)]})
        while job["status"] == "running":
            time.sleep(0.03)
            job = self.ok("GET", f"/api/jobs/{job['id']}")
        self.assertEqual(job["status"], "done", job.get("error"))
        return [p["id"] for p in job["result"]["pages"]]

    def bubbles(self, page_id) -> list[dict]:
        return self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"]

    # -- reading

    def test_lettering_layers_are_the_export_pixels(self):
        session = self.ok("POST", "/api/projects/practice")
        page_id = session["pages"][0]["id"]
        detail = self.ok("GET", f"/api/session/pages/{page_id}")
        self.assertEqual((detail["page"]["width"], detail["page"]["height"]), (1120, 1568))
        lettered = [b for b in detail["bubbles"] if b["ink"]]
        self.assertTrue(lettered)
        self.assertEqual({b["status"] for b in detail["bubbles"]}, {"machine"})
        self.assertTrue(all(b["fit"]["complete"] for b in lettered))

        def export_overlay():
            from PySide6.QtGui import QImage
            from canvas import render_page_layers
            project = self.ctx.host.session.project
            image = QImage.fromData(project.image_bytes(page_id))
            _composite, overlay = render_page_layers(image, project.bubbles(page_id),
                                                     project.sound_effects(page_id))
            return imaging.encode(overlay)

        def pixels(data):
            from PySide6.QtGui import QImage
            from generated_pixels import rgba
            return rgba(QImage.fromData(data))

        overlay = pixels(self.ctx.core.run(export_overlay))
        stacked = np.zeros_like(overlay)
        for bubble in lettered:
            ink = self.api("GET", f"/api/session/pages/{page_id}/bubbles/{bubble['id']}/ink.png")
            self.assertEqual(ink.headers["content-type"], "image/png")
            layer = pixels(ink.content)
            x, y, w, h = (bubble["ink"][k] for k in "xywh")
            self.assertEqual(layer.shape[:2], (h, w))
            region = stacked[y:y + h, x:x + w]
            region[layer[:, :, 3] > 0] = layer[layer[:, :, 3] > 0]
        # Each dialogue's PNG, placed at its offset, is exactly what the exporter draws.
        self.assertTrue(np.array_equal(stacked, overlay))

        image = self.client.get(f"/api/session/pages/{page_id}/image?t={TOKEN}")
        self.assertEqual(image.status_code, 200)
        self.assertEqual(image.headers["content-type"], "image/png")
        self.assertEqual(self.client.get(f"/api/session/pages/{page_id}/image").status_code, 401)

    def test_text_edits_redraw_only_their_lettering(self):
        session = self.ok("POST", "/api/projects/practice")
        page_id = session["pages"][0]["id"]
        first, second = self.bubbles(page_id)[:2]
        result = self.edit(page_id, "update", id=first["id"], fields={"translation": "改好的译文"},
                           expect={"translation": first["translation"]})
        self.assertEqual(result["message"], "已自动保存")
        after = {b["id"]: b for b in result["page"]["bubbles"]}
        self.assertNotEqual(after[first["id"]]["ink"]["key"], first["ink"]["key"])
        self.assertEqual(after[second["id"]]["ink"]["key"], second["ink"]["key"])
        self.assertEqual(after[first["id"]]["state"], "manual")
        self.assertEqual(after[first["id"]]["status"], "done")
        # Font changes are the user's own choice from now on.
        result = self.edit(page_id, "update", id=first["id"], fields={"fontSize": 40, "fontBold": True})
        font = next(b for b in result["page"]["bubbles"] if b["id"] == first["id"])["font"]
        self.assertEqual((font["size"], font["bold"], font["source"]), (40, True, "manual"))
        self.assertEqual(self.api("POST", f"/api/session/pages/{page_id}/edit",
                                  json={"op": "update", "id": first["id"], "fields": {"fontSize": 0}}).status_code, 400)
        result = self.edit(page_id, "autoFont", id=first["id"])
        self.assertEqual(next(b for b in result["page"]["bubbles"] if b["id"] == first["id"])["font"]["source"],
                         "default")
        result = self.edit(page_id, "update", id=first["id"], fields={"source": "手で直した", "speaker": " 甲 "},
                           expect={"source": first["source"], "speaker": first["speaker"]})
        changed = next(b for b in result["page"]["bubbles"] if b["id"] == first["id"])
        self.assertEqual((changed["sourceOrigin"], changed["speaker"]), ("manual", "甲"))
        self.assertIn("甲", self.ok("GET", "/api/session/names")["names"])
        # Text edits are not undo steps, exactly as in the desktop editor.
        self.assertFalse(result["undo"]["canUndo"])
        missing = self.api("POST", f"/api/session/pages/{page_id}/edit", json={"op": "update", "id": 99999, "fields": {}})
        self.assertEqual(missing.status_code, 404)

    def test_emphasis_uses_the_fields_utf16_positions(self):
        session = self.ok("POST", "/api/projects/practice")
        page_id = session["pages"][0]["id"]
        bubble = self.bubbles(page_id)[0]
        self.edit(page_id, "update", id=bubble["id"], fields={"translation": "😀好戏开场"},
                  expect={"translation": bubble["translation"]})
        # "好戏" sits after a surrogate pair: UTF-16 [2, 4), Python [1, 3).
        # Chosen in another wording, the spans would mark other words: refused.
        other = self.api("POST", f"/api/session/pages/{page_id}/edit",
                         json={"op": "emphasis", "id": bubble["id"], "spans": [[2, 4]], "text": "好戏开场"})
        self.assertEqual(other.status_code, 400)
        self.assertIn("译文已经变了", other.json()["detail"])
        result = self.edit(page_id, "emphasis", id=bubble["id"], spans=[[2, 4]], text="😀好戏开场")
        marked = next(b for b in result["page"]["bubbles"] if b["id"] == bubble["id"])
        self.assertEqual(marked["emphasis"], [[2, 4]])
        self.assertEqual(marked["emphasisSource"], "manual")
        project_bubble = self.ctx.core.run(lambda: self.ctx.host.session.project.bubbles(page_id)[0])
        self.assertEqual(project_bubble.emphasis, ((1, 3),))
        bad = self.api("POST", f"/api/session/pages/{page_id}/edit", json={"op": "emphasis", "id": bubble["id"], "spans": [[1, 2]],
                                                                                   "text": "😀好戏开场"})
        self.assertEqual(bad.status_code, 400)
        result = self.edit(page_id, "emphasis", id=bubble["id"], spans=None)
        self.assertEqual(next(b for b in result["page"]["bubbles"] if b["id"] == bubble["id"])["emphasisSource"], "default")

    # -- shapes

    def test_draw_reshape_cut_and_masks_are_single_undo_steps(self):
        page_id = self.chapter(1)[0]
        created = self.edit(page_id, "create", points=square(40, 40, 160, 120))
        bubble_id = created["selected"]
        self.assertEqual(created["message"], "区域已保存，可以填写对白。")
        self.assertEqual(created["undo"]["undoLabel"], "圈选新对白")
        self.assertEqual(self.edit(page_id, "create", points=square(5, 5, 1, 1))["changed"], False)

        cut = self.edit(page_id, "shape", id=bubble_id, target="cut", stroke=square(150, 20, 100, 160))
        self.assertIn("已切掉圈出的部分", cut["message"])
        cut_points = next(b for b in cut["page"]["bubbles"] if b["id"] == bubble_id)["points"]
        self.assertLess(max(x for x, _ in cut_points), 160)
        nothing = self.edit(page_id, "shape", id=bubble_id, target="add", stroke=square(60, 60, 20, 20))
        self.assertFalse(nothing["changed"])
        self.assertIn("轮廓没有变化", nothing["message"])
        apart = self.api("POST", f"/api/session/pages/{page_id}/edit",
                         json={"op": "shape", "id": bubble_id, "target": "cut", "stroke": square(300, 300, 20, 20)})
        self.assertEqual(apart.json()["detail"], "圈出的范围要和这个对白区域有重叠。")
        added = self.edit(page_id, "shape", id=bubble_id, target="add", stroke=square(140, 60, 120, 40))
        self.assertIn("已补上圈出的部分", added["message"])
        erase = self.edit(page_id, "shape", id=bubble_id, target="erase_points", stroke=square(50, 50, 60, 60))
        layout = self.edit(page_id, "shape", id=bubble_id, target="layout_points", stroke=square(60, 60, 50, 50))
        shaped = next(b for b in layout["page"]["bubbles"] if b["id"] == bubble_id)
        self.assertIsNotNone(shaped["erase"])
        self.assertIsNotNone(shaped["layout"])
        self.assertEqual(erase["undo"]["undoLabel"], "画原文擦除区")
        reset = self.edit(page_id, "resetMasks", id=bubble_id)
        cleared = next(b for b in reset["page"]["bubbles"] if b["id"] == bubble_id)
        self.assertIsNone(cleared["erase"])
        self.assertIsNone(cleared["layout"])
        dragged = self.edit(page_id, "reshape", id=bubble_id, points=square(30, 30, 200, 150))
        self.assertEqual(dragged["undo"]["undoLabel"], "拖动轮廓顶点")

        # Undo walks back through every shape step to the cut outline, then to the drawn square.
        for _ in range(5):
            self.ok("POST", "/api/session/undo")
        back = self.ok("POST", "/api/session/undo")
        self.assertEqual(back["message"], "已撤销：切掉多余部分")
        self.assertEqual(next(b for b in back["page"]["bubbles"] if b["id"] == bubble_id)["points"],
                         square(40, 40, 160, 120))
        gone = self.ok("POST", "/api/session/undo")
        self.assertEqual(gone["page"]["bubbles"], [])
        self.assertEqual(self.ok("POST", "/api/session/undo")["message"], "没有可撤销的修改。")
        again = self.ok("POST", "/api/session/redo")
        self.assertEqual(again["selected"], bubble_id)

    def test_cut_mode_takes_the_circled_part_off_the_region_it_eats_into_most(self):
        page_id = self.chapter(1)[0]
        a = self.edit(page_id, "create", points=square(20, 20, 100, 100))["selected"]
        b = self.edit(page_id, "create", points=square(200, 20, 100, 100))["selected"]
        result = self.edit(page_id, "cutCircled", stroke=square(250, 0, 80, 140))
        self.assertEqual(result["selected"], b)
        self.assertIn("已切掉", result["message"])
        untouched = next(x for x in result["page"]["bubbles"] if x["id"] == a)
        self.assertEqual(untouched["points"], square(20, 20, 100, 100))
        miss = self.edit(page_id, "cutCircled", stroke=square(150, 300, 20, 20))
        self.assertEqual(miss["message"], "没有切到任何区域：请圈住气泡溢出到画面上的部分。")

    def test_delete_order_split_merge_and_copies(self):
        page_id = self.chapter(1)[0]
        a = self.edit(page_id, "create", points=square(20, 20, 100, 100))["selected"]
        b = self.edit(page_id, "create", points=square(110, 20, 100, 100))["selected"]
        moved = self.edit(page_id, "move", id=b, step=-1)
        self.assertEqual([x["id"] for x in moved["page"]["bubbles"]], [b, a])
        self.assertFalse(self.edit(page_id, "move", id=b, step=-1)["changed"])
        self.ok("POST", "/api/session/undo")

        check = self.edit(page_id, "mergeCheck", id=a, other=b)
        self.assertFalse(check["changed"])
        merged = self.edit(page_id, "merge", id=a, other=b)
        self.assertEqual(len(merged["page"]["bubbles"]), 1)
        self.assertEqual(merged["message"], "已合并两处对白。Ctrl+Z 可撤回。")
        restored = self.ok("POST", "/api/session/undo")
        self.assertEqual(len(restored["page"]["bubbles"]), 2)

        bad = self.api("POST", f"/api/session/pages/{page_id}/edit",
                       json={"op": "splitCheck", "id": a, "parts": [square(400, 400, 10, 10)]})
        self.assertEqual(bad.status_code, 400)
        parts = [square(20, 20, 50, 100), square(70, 20, 50, 100)]
        self.assertFalse(self.edit(page_id, "splitCheck", id=a, parts=parts)["changed"])
        split = self.edit(page_id, "split", id=a, parts=parts)
        self.assertEqual(len(split["page"]["bubbles"]), 3)
        self.assertEqual(split["selected"], a)
        self.ok("POST", "/api/session/undo")

        copied = self.edit(page_id, "copy", id=a)
        self.assertFalse(copied["changed"])
        self.assertTrue(copied["clipboard"])
        pasted = self.edit(page_id, "paste", at=[300, 400])
        self.assertEqual(len(pasted["page"]["bubbles"]), 3)
        twin = next(x for x in pasted["page"]["bubbles"] if x["id"] == pasted["selected"])
        xs = [x for x, _ in twin["points"]]
        self.assertAlmostEqual((min(xs) + max(xs)) / 2, 300, delta=1)
        duplicate = self.edit(page_id, "duplicate", id=a)
        self.assertEqual(len(duplicate["page"]["bubbles"]), 4)
        self.assertEqual(duplicate["undo"]["undoLabel"], "创建对白副本")

        removed = self.edit(page_id, "delete", ids=[a])
        self.assertEqual(removed["message"], "已删除这处对白。Ctrl+Z 可撤回。")
        self.assertNotIn(a, [x["id"] for x in removed["page"]["bubbles"]])
        self.assertIn(a, [x["id"] for x in self.ok("POST", "/api/session/undo")["page"]["bubbles"]])

    def test_redoing_a_confirm_needs_the_source_and_translation_it_was_made_final_with(self):
        session = self.ok("POST", "/api/projects/practice")
        page_id = session["pages"][0]["id"]
        first = self.bubbles(page_id)[0]
        state = lambda: next(b for b in self.bubbles(page_id) if b["id"] == first["id"])["state"]
        self.edit(page_id, "confirm", id=first["id"], text=first["translation"], source=first["source"])
        self.ok("POST", "/api/session/undo")
        self.assertEqual(state(), "machine")
        # Unchanged since: redo makes it final again; undone again for the next part.
        self.assertEqual(self.ok("POST", "/api/session/redo")["message"], "已重做：定稿")
        self.assertEqual(state(), "confirmed")
        self.ok("POST", "/api/session/undo")
        # The source changed after the undo, the translation not: redo leaves it a draft to look over.
        self.edit(page_id, "update", id=first["id"], fields={"source": "意味の違う原文"},
                  expect={"source": first["source"]})
        refused = self.api("POST", "/api/session/redo")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("原文或译文改过，没有重新定稿", refused.json()["detail"])
        self.assertEqual(state(), "machine")

    def test_confirm_lines_and_whole_page(self):
        session = self.ok("POST", "/api/projects/practice")
        page_id = session["pages"][0]["id"]
        first, second = self.bubbles(page_id)[:2]
        self.assertEqual(self.api("POST", f"/api/session/pages/{page_id}/edit",
                                  json={"op": "confirm", "id": first["id"]}).status_code, 400, "names no wording")
        self.assertEqual(self.api("POST", f"/api/session/pages/{page_id}/edit", json={
            "op": "confirm", "id": first["id"], "text": first["translation"]}).status_code, 400, "names no source")
        # The source changed elsewhere, the translation kept: the pair reviewed is not the one there.
        moved = self.api("POST", f"/api/session/pages/{page_id}/edit", json={
            "op": "confirm", "id": first["id"], "text": first["translation"], "source": first["source"] + "（旧）"})
        self.assertEqual(moved.status_code, 400)
        self.assertIn("原文已经在别处改过", moved.json()["detail"])
        result = self.edit(page_id, "confirm", id=first["id"], text=first["translation"], source=first["source"])
        self.assertEqual(result["confirmed"], 1)
        self.assertEqual(next(b for b in result["page"]["bubbles"] if b["id"] == first["id"])["state"], "confirmed")
        self.assertIn([page_id, first["id"], True], result["lines"]["lines"])
        self.assertEqual(result["undo"]["undoLabel"], "定稿")

        def shown():
            return {str(b["id"]): b["translation"] for b in self.bubbles(page_id)
                    if b["state"] == "machine" and b["translation"].strip()}

        def sources():
            return {str(b["id"]): b["source"] for b in self.bubbles(page_id)
                    if b["state"] == "machine" and b["translation"].strip()}

        url = f"/api/session/pages/{page_id}/edit"
        self.assertEqual(self.api("POST", url, json={"op": "confirmPage", "id": second["id"]}).status_code, 400,
                         "names no drafts")
        # The page showed an older machine draft (a new one landed meanwhile): nothing is made final.
        stale = {str(second["id"]): second["translation"] + "（旧稿）"}
        refused = self.api("POST", url, json={"op": "confirmPage", "id": second["id"], "drafts": stale,
                                              "sources": sources()})
        self.assertEqual(refused.status_code, 400)
        self.assertIn("机器草稿已经变了", refused.json()["detail"])
        self.assertEqual(len(shown()), 1, "still a machine draft")
        # A draft the page never showed is not made final with the ones it did.
        self.assertEqual(self.api("POST", url, json={"op": "confirmPage", "drafts": {}, "sources": {}}).status_code, 400)
        # The drafts as shown, without their sources, or with a source changed elsewhere since: refused.
        self.assertEqual(self.api("POST", url, json={"op": "confirmPage", "drafts": shown()}).status_code, 400)
        old_source = {key: text + "（旧）" for key, text in sources().items()}
        self.assertEqual(self.api("POST", url, json={"op": "confirmPage", "drafts": shown(),
                                                     "sources": old_source}).status_code, 400)
        self.assertEqual(len(shown()), 1, "still a machine draft")
        page = self.edit(page_id, "confirmPage", id=second["id"], drafts=shown(), sources=sources())
        self.assertEqual(page["message"], "本页 1 句机器草稿已定稿。Ctrl+Z 可撤回。")
        self.assertEqual(page["lines"]["review"], [])
        undone = self.ok("POST", "/api/session/undo")
        self.assertEqual(undone["message"], "已撤销：本页全部定稿")
        self.assertEqual(self.edit(page_id, "confirmPage", drafts=shown(), sources=sources())["message"],
                         "本页 1 句机器草稿已定稿。Ctrl+Z 可撤回。")
        self.assertEqual(self.edit(page_id, "confirmPage", drafts={}, sources={})["message"], "本页没有待定稿的机器草稿。")

    # -- pages

    def test_page_rename_order_and_delete_undo(self):
        ids = self.chapter(3)
        renamed = self.ok("POST", f"/api/session/pages/{ids[0]}/rename", json={"name": "扉页"})
        self.assertEqual(renamed["session"]["pages"][0]["name"], "扉页")
        order = self.ok("POST", "/api/session/pages/order", json={"ids": [ids[2], ids[0], ids[1]], "current": ids[2]})
        self.assertEqual([p["id"] for p in order["session"]["pages"]], [ids[2], ids[0], ids[1]])
        self.assertEqual(order["message"], "已移到第 1 页。Ctrl+Z 可撤回。")
        self.assertEqual(self.api("POST", "/api/session/pages/order", json={"ids": [ids[0]]}).status_code, 400)
        deleted = self.ok("POST", f"/api/session/pages/{ids[0]}/delete")
        self.assertEqual(len(deleted["session"]["pages"]), 2)
        self.assertEqual(deleted["pageId"], ids[1])
        back = self.ok("POST", "/api/session/undo")
        self.assertTrue(back["reloadPages"])
        self.assertEqual(len(back["session"]["pages"]), 3)
        self.ok("POST", "/api/session/undo")
        self.assertEqual([p["id"] for p in self.ok("POST", "/api/session/undo")["session"]["pages"]], ids)

    def test_import_into_the_open_chapter_after_a_page(self):
        ids = self.chapter(2)
        folder = self.root / "extra"
        folder.mkdir()
        (folder / "insert.png").write_bytes(self.ctx.core.run(png))
        plan = self.ok("POST", "/api/import/plan", json={"paths": [str(folder / "insert.png")], "intoCurrent": True})
        self.assertTrue(plan["intoCurrent"])
        self.assertIn("加到", plan["title"])
        job = self.ok("POST", "/api/import/run", json={"paths": [str(folder / "insert.png")], "intoCurrent": True,
                                                        "after": ids[0]})
        while job["status"] == "running":
            time.sleep(0.03)
            job = self.ok("GET", f"/api/jobs/{job['id']}")
        result = job["result"]
        self.assertEqual(len(result["added"]), 1)
        self.assertEqual([p["id"] for p in result["pages"]], [ids[0], result["added"][0], ids[1]])
        self.assertEqual(result["notice"], "已加入 1 页。")

    # -- finding dialogue

    def test_scan_commits_each_page_pushes_progress_and_undoes_as_one_step(self):
        ids = self.chapter(3)
        events = []
        finder = FakeFinder()
        publish = self.ctx.bus.publish
        with mock.patch.object(auto_dialogue, "shared_finder", return_value=finder), \
                mock.patch.object(auto_dialogue, "missing_models", return_value=[]), \
                mock.patch.object(self.ctx.bus, "publish", side_effect=lambda k, d=None: (events.append((k, d)), publish(k, d))):
            started = self.ok("POST", "/api/session/scan", json={"pages": None, "mode": "find"})
            self.assertTrue(started["scan"]["running"])
            self.assertTrue(started["session"]["scanning"])
            # Editing stays possible while the scan runs; undo waits for it.
            self.assertEqual(self.api("POST", "/api/session/undo").status_code, 409)
            queued = self.ok("POST", "/api/session/scan", json={"pages": [ids[0]]})
            self.assertFalse(queued["queued"])  # already in this run: nothing to add
            self.assertTrue(self.ctx.scan.join(20))
            deadline = time.monotonic() + 10
            while self.ok("GET", "/api/session/scan")["running"]:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.02)
        state = self.ok("GET", "/api/session/scan")
        self.assertEqual((state["done"], state["found"], state["failed"]), (3, 3, 0))
        self.assertIn("自动找对白完成：3 页，新增 3 处对白", state["message"])
        self.assertEqual(finder.calls, 3)
        kinds = [k for k, _ in events]
        self.assertIn("scan", kinds)
        self.assertEqual(sorted(d["pageId"] for k, d in events if k == "page"), sorted(ids))
        self.assertIn("session", kinds)
        for page_id in ids:
            found = self.bubbles(page_id)
            self.assertEqual([(b["source"], b["sourceOrigin"], b["status"]) for b in found], [("テスト", "ocr", "check")])
        summary = self.ok("GET", "/api/session/state")
        self.assertFalse(summary["session"]["scanning"])
        self.assertEqual(summary["session"]["workflow"]["progress"]["scanned"], 3)
        undone = self.ok("POST", "/api/session/undo")
        self.assertTrue(undone["message"].startswith("已撤销"))
        self.assertTrue(all(not self.bubbles(p) for p in ids))

    def test_refind_keeps_human_edits_and_stop_finishes_the_page_in_hand(self):
        ids = self.chapter(3)
        finder = FakeFinder(delay=0.3)
        with mock.patch.object(auto_dialogue, "shared_finder", return_value=finder), \
                mock.patch.object(auto_dialogue, "missing_models", return_value=[]):
            self.ok("POST", "/api/session/scan", json={"pages": [ids[0]]})
            self.assertTrue(self.ctx.scan.join(20))
            first = self.bubbles(ids[0])[0]
            self.edit(ids[0], "update", id=first["id"], fields={"translation": "人工译文"},
                      expect={"translation": first["translation"]})
            plan = self.ok("POST", "/api/session/scan/plan", json={"pages": [ids[0]]})
            self.assertEqual(plan["replaceable"], 0)
            self.ok("POST", "/api/session/scan", json={"pages": [ids[0]], "mode": "refind"})
            self.assertTrue(self.ctx.scan.join(20))
            kept = self.bubbles(ids[0])
            self.assertIn("人工译文", [b["translation"] for b in kept])

            started = self.ok("POST", "/api/session/scan", json={"pages": ids})
            time.sleep(0.1)
            stopping = self.ok("POST", "/api/session/scan/stop", json={"token": started["scan"]["token"]})
            self.assertTrue(stopping["cancelled"])
            self.assertTrue(self.ctx.scan.join(20))
            deadline = time.monotonic() + 10
            while self.ok("GET", "/api/session/scan")["running"]:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.02)
        state = self.ok("GET", "/api/session/scan")
        self.assertIn("已停止自动找对白", state["message"])
        self.assertLess(state["done"], 3)

    def test_scan_without_models_explains_where_they_go(self):
        self.chapter(1)
        with mock.patch.object(auto_dialogue, "missing_models", return_value=[Path("models/ctd/x.onnx")]):
            response = self.api("POST", "/api/session/scan", json={})
        self.assertEqual(response.status_code, 400)
        self.assertIn("models/ctd", response.json()["detail"])

    # -- shared preferences

    def test_tint_and_folds_are_the_desktop_windows_settings(self):
        prefs = self.ok("GET", "/api/bootstrap")["prefs"]
        self.assertTrue(prefs["tint"])
        self.assertTrue(prefs["railOpen"])
        self.ok("PUT", "/api/prefs", json={"tint": False, "foldRoles": True})
        try:
            settings = QtCore.QSettings("ComicWorkbench", "Workbench")
            self.assertFalse(settings.value("ui/tint", True, type=bool))
            self.assertTrue(settings.value("ui/fold_roles", False, type=bool))
        finally:
            self.ok("PUT", "/api/prefs", json={"tint": True, "foldRoles": False})

    def test_font_list_has_the_bundled_menu_and_this_pcs_faces(self):
        fonts = self.ok("GET", "/api/fonts")
        groups = [g["group"] for g in fonts["menu"]]
        self.assertEqual(groups[0], "简体中文")
        self.assertIn("日语", groups)
        self.assertTrue(all(item["available"] for item in fonts["menu"][0]["items"]))
        self.assertIsInstance(fonts["system"], list)


if __name__ == "__main__":
    unittest.main()
