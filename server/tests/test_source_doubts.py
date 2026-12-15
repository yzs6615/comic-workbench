"""Doubts about machine-read source: 忽略 sticks for that text, and each reading says what it means."""
from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from PySide6 import QtCore

import home_view
from server.app import AppContext, create_app
from server.prefs import Folders
from server.tests.support import PageClient
from storage import Project
from translation_provider import decode_model_reply

ADVICE = {"speaker": "", "listener": "",
          "lettering": {"tone": "平静", "style": "dialogue", "weight": "normal", "size_percent": 100,
                        "family": "Noto Sans CJK SC", "font_reason": "普通对白。"}}
CHECK = {"quote": "大丈天", "fix": "大丈夫", "reason": "「天」与「夫」形近。"}
MEANINGS = {"quote_meaning": "读不通，不是一个词", "fix_meaning": "没关系、没事"}


class DoubtStorageTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Project.create(Path(temp.name) / "chapter.comicproj")
        self.addCleanup(self.project.close)
        self.page = self.project.add_page("1.png", b"fixture").id
        bubble = self.project.add_bubble(self.page, [(0, 0), (10, 0), (0, 10)])
        self.project.update_bubble(replace(bubble, source="大丈天です", source_origin="ocr"))

    def bubble(self):
        return self.project.bubbles(self.page)[0]

    def test_a_doubt_without_meanings_reads_back_as_before(self):
        self.assertTrue(self.project.set_source_check(self.bubble(), CHECK))
        self.assertEqual(self.project.source_check(self.bubble()), CHECK)

    def test_each_reading_keeps_its_meaning(self):
        self.project.set_source_check(self.bubble(), CHECK)              # an older doubt, then one with meanings
        self.assertTrue(self.project.set_source_check(self.bubble(), {**CHECK, **MEANINGS}))
        self.assertEqual(self.project.source_check(self.bubble()), {**CHECK, **MEANINGS})

    def test_a_dismissed_doubt_is_not_raised_again_until_the_source_changes(self):
        self.project.set_source_check(self.bubble(), CHECK)
        self.project.dismiss_source_check(self.bubble())
        self.assertIsNone(self.project.source_check(self.bubble()))
        self.assertFalse(self.project.set_source_check(self.bubble(), CHECK), "a retranslation raises it again")
        self.assertFalse(self.project.set_source_check(self.bubble(), {**CHECK, "fix": "大丈犬"}))
        self.assertIsNone(self.project.source_check(self.bubble()))
        self.project.update_bubble(replace(self.bubble(), source="大丈天だよ"))
        self.assertTrue(self.project.set_source_check(self.bubble(), CHECK), "new text: doubts may come again")


class DoubtDecodeTest(unittest.TestCase):
    def reply(self, check):
        row = {"id": 1, "text": "没事的", **ADVICE, "source_check": check}
        return decode_model_reply(json.dumps({"translations": [row]}, ensure_ascii=False), [1]).details[1]

    def test_the_meanings_come_back_with_the_doubt(self):
        self.assertEqual(self.reply({**CHECK, **MEANINGS})["source_check"], {**CHECK, **MEANINGS})
        self.assertEqual(self.reply({**CHECK, "quote_meaning": " ", "fix_meaning": 3})["source_check"], CHECK)


TOKEN = "doubt-token-789"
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


class DoubtEditorTest(unittest.TestCase):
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

    def ok(self, method, url, **kwargs) -> dict:
        response = self.client.request(method, url, headers=AUTH, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_the_inspector_gets_both_meanings_and_dismissing_keeps_the_line_clear(self):
        page_id = self.ok("POST", "/api/projects/practice")["pages"][0]["id"]

        def doubt():
            project = self.ctx.host.session.project
            project.update_bubble(replace(project.bubbles(page_id)[0], source="大丈天です", source_origin="ocr"))
            project.set_source_check(project.bubbles(page_id)[0], {**CHECK, **MEANINGS})
        self.ctx.core.run(doubt)
        first = self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]
        self.assertEqual(first["status"], "doubt")
        self.assertEqual(first["check"]["quoteMeaning"], MEANINGS["quote_meaning"])
        self.assertEqual(first["check"]["fixMeaning"], MEANINGS["fix_meaning"])

        shown = {"source": first["source"], "quote": first["check"]["quote"], "fix": first["check"]["fix"]}
        url = f"/api/session/pages/{page_id}/edit"
        # It names the doubt it dismisses: nothing named, or another one than the line's now, is refused.
        for body, words in (({}, "没有说明忽略的是哪一条"),
                            ({**shown, "fix": "別の読み"}, "没有忽略")):
            response = self.client.request("POST", url, headers=AUTH, json={"op": "dismissCheck", "id": first["id"], **body})
            self.assertEqual(response.status_code, 400, response.text)
            self.assertIn(words, response.json()["detail"])
        self.assertEqual(self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]["status"], "doubt")
        self.ok("POST", url, json={"op": "dismissCheck", "id": first["id"], **shown})
        again = self.ctx.core.run(lambda: self.ctx.host.session.project.set_source_check(
            self.ctx.host.session.project.bubbles(page_id)[0], CHECK))
        self.assertFalse(again, "the next translation's doubt about the same text is not recorded")
        after = self.ok("GET", f"/api/session/pages/{page_id}")["bubbles"][0]
        self.assertIsNone(after["check"])
        self.assertNotEqual(after["status"], "doubt")


if __name__ == "__main__":
    unittest.main()
