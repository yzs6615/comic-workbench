"""校对方式: only 原文疑点 wait for the person (只看异常), nothing waits (全按建议), or every line (逐句定稿)."""
from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from PySide6 import QtCore

import home_view
from server.app import AppContext, create_app
from server.editor import adopt_source_checks
from server.prefs import Folders, Preferences
from server.tests.support import PageClient
from storage import Project
from workflow_service import compute_workflow_state, next_task

CHECK = {"quote": "大丈天", "fix": "大丈夫", "reason": "「天」与「夫」形近。"}
TOKEN = "review-mode-token-246"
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


def counts(**n):
    return {"pages": 2, "scanned": 2, "regions": 4, "translated": 4, "final": 0, "doubts": 0, **n}


class NextTaskTest(unittest.TestCase):
    def test_every_line_waits_only_when_asked_for(self):
        self.assertEqual(next_task(counts()).action, "review", "the desktop window's flow is unchanged")
        self.assertEqual(next_task(counts(), review_mode="every").button, "定位待校对句")
        for mode in ("anomalies", "accept"):
            task = next_task(counts(), review_mode=mode)
            self.assertEqual((task.action, task.button), ("export", "选择导出格式"), mode)
            self.assertIn("不必逐句定稿", task.detail)

    def test_doubts_still_come_first(self):
        for mode in ("anomalies", "accept", "every"):
            self.assertEqual(next_task(counts(doubts=1), review_mode=mode).action, "doubt", mode)

    def test_untranslated_lines_still_wait_for_the_translation(self):
        self.assertEqual(next_task(counts(translated=3), review_mode="anomalies").action, "translate")


class WorkflowStepTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Project.create(Path(temp.name) / "chapter.comicproj")
        self.addCleanup(self.project.close)
        page = self.project.add_page("1.png", b"fixture").id
        self.project.mark_scanned(page)
        for n, source in enumerate(("大丈天です", "おはよう")):
            bubble = self.project.add_bubble(page, [(0, n * 20), (10, n * 20), (0, n * 20 + 10)])
            self.project.update_bubble(replace(bubble, source=source, source_origin="ocr"))
            self.project.set_translation(self.project.bubbles(page)[n], f"译文 {n}", "machine", "zh-Hans")
        self.page = page

    def test_the_review_step_is_done_once_no_doubt_is_left(self):
        every = compute_workflow_state(self.project)
        self.assertFalse(every.steps_done[3], "逐句定稿: machine drafts keep 校对 open")
        anomalies = compute_workflow_state(self.project, review_mode="anomalies")
        self.assertTrue(anomalies.steps_done[3])
        self.project.set_source_check(self.project.bubbles(self.page)[0], CHECK)
        doubted = compute_workflow_state(self.project, review_mode="anomalies")
        self.assertFalse(doubted.steps_done[3])
        self.assertEqual(doubted.task.action, "doubt")

    def test_adopting_every_doubt_corrects_the_source_and_keeps_the_translation(self):
        first = self.project.bubbles(self.page)[0]
        self.project.set_source_check(first, CHECK)
        self.assertEqual(adopt_source_checks(self.project), 1)
        after = self.project.bubbles(self.page)[0]
        self.assertEqual((after.source, after.source_origin), ("大丈夫です", "manual"))
        self.assertEqual(after.translation, "译文 0")
        self.assertEqual(self.project.source_check_places(), [])
        self.assertEqual(adopt_source_checks(self.project), 0)


class ReviewModeApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.ctx = AppContext.create(folders=Folders(root / "projects", root / "data" / "library.sqlite3"),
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
        Preferences().update({"reviewMode": "anomalies"})

    def ok(self, method, url, **kwargs) -> dict:
        response = self.client.request(method, url, headers=AUTH, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_the_mode_is_a_preference_and_steers_the_chapters_task(self):
        self.assertEqual(self.ok("PUT", "/api/prefs", json={})["reviewMode"], "anomalies")
        bad = self.client.request("PUT", "/api/prefs", headers=AUTH, json={"reviewMode": "maybe"})
        self.assertNotEqual(bad.status_code, 200)
        session = self.ok("POST", "/api/projects/practice")
        page_id = session["pages"][0]["id"]
        self.assertEqual(self.ok("GET", "/api/session/state")["session"]["workflow"]["task"]["action"], "export")
        self.assertEqual(self.ok("PUT", "/api/prefs", json={"reviewMode": "every"})["reviewMode"], "every")
        self.assertEqual(self.ok("GET", "/api/session/state")["session"]["workflow"]["task"]["action"], "review")

        def doubt():
            project = self.ctx.host.session.project
            project.update_bubble(replace(project.bubbles(page_id)[0], source="大丈天です", source_origin="ocr"))
            project.set_source_check(project.bubbles(page_id)[0], CHECK)
        self.ctx.core.run(doubt)
        self.ok("PUT", "/api/prefs", json={"reviewMode": "accept"})
        self.assertEqual(self.ok("GET", "/api/session/state")["session"]["workflow"]["task"]["action"], "doubt")
        adopted = self.ok("POST", f"/api/session/pages/{page_id}/edit", json={"op": "adoptAllChecks"})
        self.assertIn("已按建议改正 1 处原文", adopted["message"])
        line = self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]
        self.assertEqual(line["source"], "大丈夫です")
        self.assertIsNone(line["check"])
        self.assertEqual(self.ok("GET", "/api/session/state")["session"]["workflow"]["task"]["action"], "export")
        again = self.ok("POST", f"/api/session/pages/{page_id}/edit", json={"op": "adoptAllChecks"})
        self.assertFalse(again["changed"])

    def test_adopting_one_doubt_takes_only_the_suggestion_that_was_shown(self):
        session = self.ok("POST", "/api/projects/practice")
        page_id = session["pages"][0]["id"]
        url = f"/api/session/pages/{page_id}/edit"

        def doubt(source, check):
            def run():
                project = self.ctx.host.session.project
                project.update_bubble(replace(project.bubbles(page_id)[0], source=source, source_origin="ocr"))
                project.set_source_check(project.bubbles(page_id)[0], check)
            self.ctx.core.run(run)

        doubt("大丈天です", CHECK)
        line = self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]
        seen = {"source": line["source"], "quote": line["check"]["quote"], "fix": line["check"]["fix"]}
        self.assertEqual(self.client.request("POST", url, headers=AUTH, json={"op": "adoptCheck", "id": line["id"]})
                         .status_code, 400, "names no suggestion")
        # Meanwhile a newer check replaced the one on screen: the old click does not take the new one.
        doubt("大丈天です", {**CHECK, "fix": "大丈犬"})
        refused = self.client.request("POST", url, headers=AUTH, json={"op": "adoptCheck", "id": line["id"], **seen})
        self.assertEqual(refused.status_code, 400)
        self.assertIn("原文疑点已经变了", refused.json()["detail"])
        self.assertEqual(self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]["source"], "大丈天です")
        # The source changed elsewhere and the shown doubt went with it: nothing is written.
        doubt("大丈天だ", {**CHECK})
        refused = self.client.request("POST", url, headers=AUTH, json={"op": "adoptCheck", "id": line["id"], **seen})
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]["source"], "大丈天だ")
        # The suggestion as shown now is taken.
        line = self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]
        adopted = self.ok("POST", url, json={"op": "adoptCheck", "id": line["id"], "source": line["source"],
                                             "quote": line["check"]["quote"], "fix": line["check"]["fix"]})
        self.assertIn("大丈夫", adopted["message"])
        self.assertEqual(self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]["source"], "大丈夫だ")

    def test_dismissing_an_old_doubt_leaves_the_new_one_raised_since(self):
        # Window A shows a doubt about source A; window B then changes the source and a new doubt
        # about it comes up. A's 忽略 must not dismiss B's doubt (dismissing mutes that source for good).
        session = self.ok("POST", "/api/projects/practice")
        page_id = session["pages"][0]["id"]
        url = f"/api/session/pages/{page_id}/edit"

        def doubt(source, check):
            def run():
                project = self.ctx.host.session.project
                project.update_bubble(replace(project.bubbles(page_id)[0], source=source, source_origin="ocr"))
                project.set_source_check(project.bubbles(page_id)[0], check)
            self.ctx.core.run(run)

        doubt("大丈天です", CHECK)
        line = self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]
        seen = {"source": line["source"], "quote": line["check"]["quote"], "fix": line["check"]["fix"]}
        doubt("大丈天だ", {**CHECK})
        refused = self.client.request("POST", url, headers=AUTH, json={"op": "dismissCheck", "id": line["id"], **seen})
        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertIn("没有忽略", refused.json()["detail"])
        now = self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]
        self.assertEqual((now["source"], now["status"]), ("大丈天だ", "doubt"))
        # As shown now, it is dismissed.
        self.ok("POST", url, json={"op": "dismissCheck", "id": now["id"], "source": now["source"],
                                   "quote": now["check"]["quote"], "fix": now["check"]["fix"]})
        self.assertIsNone(self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]["check"])


if __name__ == "__main__":
    unittest.main()
