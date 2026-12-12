"""Going through the lines from the keyboard, finishing them, the page list's progress, zoom, folds, translating."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import secret_store
from app import Workbench
from page_list import NAME_ROLE, STATE_ROLE, page_caption
from storage import Project
from test_region_tools import png
from translation_dialog import TranslationDialog

BOX = [(20, 20), (120, 20), (120, 120), (20, 120)]
LOW = [(20, 150), (120, 150), (120, 250), (20, 250)]


class FakeSettings:
    """Stands in for QSettings so the tests never touch the real preferences."""
    store = {}

    def __init__(self, *args):
        pass

    def value(self, key, default=None, type=None):
        return self.store.get(key, default)

    def setValue(self, key, value):
        self.store[key] = value

    def contains(self, key):
        return key in self.store

    def remove(self, key):
        self.store.pop(key, None)


def chapter(directory):
    """Page A: a machine draft, then a confirmed line. Page B: a line not yet translated, then a draft. Page C: none."""
    project = Project.create(Path(directory) / "第二话.comicproj")
    a, b, c = (project.add_page(f"{n}.png", png()).id for n in "abc")
    lines = []
    for page, box, source, text, state in ((a, BOX, "大丈夫？", "没事吧？", "machine"),
                                           (a, LOW, "うん", "嗯", "confirmed"),
                                           (b, BOX, "行くぞ", "", "empty"),
                                           (b, LOW, "待って", "等等", "machine")):
        bubble = project.add_bubble(page, box)
        project.update_bubble(replace(bubble, source=source, translation=text, translation_state=state,
                                      translation_language="zh-Hans" if text else ""),
                              preserve_translation_state=True)
        lines.append(bubble.id)
    return project, (a, b, c), lines


class LineStoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.project, self.pages, self.lines = chapter(directory.name)
        self.addCleanup(lambda: self.project.close())

    def test_reading_order_and_page_overview(self):
        a, b, c = self.pages
        b1, b2, b3, b4 = self.lines
        self.assertEqual(self.project.line_order(), [(a, b1, False), (a, b2, True), (b, b3, False), (b, b4, False)])
        overview = self.project.page_overview()
        self.assertEqual(overview[a], {"version": 0, "scanned": False, "regions": 2, "translated": 2, "final": 1,
                                       "doubts": 0})
        self.assertEqual((overview[b]["translated"], overview[c]["regions"]), (1, 0))

    def test_captions_say_how_far_a_page_is(self):
        state = {"version": 0, "scanned": True, "regions": 4, "translated": 2, "final": 1, "doubts": 0}
        self.assertEqual(page_caption(state)[:2], ("已译 2/4", "muted"))
        self.assertEqual(page_caption({**state, "translated": 4})[:2], ("待校对 1/4", "accent"))
        self.assertEqual(page_caption({**state, "translated": 4, "final": 4})[:2], ("已定稿", "done"))
        self.assertEqual(page_caption({**state, "doubts": 2})[:2], ("2 处原文疑点", "doubt"))
        self.assertEqual(page_caption({**state, "regions": 0})[0], "无对白")
        self.assertEqual(page_caption({**state, "regions": 0, "scanned": False})[0], "未找对白")

    def test_a_confirmation_can_be_taken_back_while_the_text_is_unchanged(self):
        first = self.project.bubbles(self.pages[0])[0]
        self.project.set_translation(first, first.translation, "confirmed", "zh-Hans")
        self.project.restore_translation_states([(first.id, "machine", "zh-Hans", first.translation)])
        self.assertEqual(self.project.bubbles(self.pages[0])[0].translation_state, "machine")
        again = self.project.set_translation(self.project.bubbles(self.pages[0])[0], "没问题吧？", "confirmed", "zh-Hans")
        self.project.restore_translation_states([(again.id, "machine", "zh-Hans", "没事吧？")])
        self.assertEqual(self.project.bubbles(self.pages[0])[0].translation_state, "confirmed")


class LineWindowTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        settings = patch("app.QSettings", FakeSettings)
        settings.start()
        self.addCleanup(settings.stop)
        FakeSettings.store = {}
        project, self.pages, self.lines = chapter(directory.name)
        self.window = Workbench()
        self.addCleanup(self.window.close)
        self.errors = []
        self.window.error = self.errors.append
        self.window.use_project(project)
        self.window.resize(1300, 820)
        self.window.show()
        self.window.activateWindow()
        QTest.qWaitForWindowActive(self.window)
        self.app.processEvents()

    def state(self, bubble_id):
        return next(b.translation_state for page in self.pages for b in self.window.project.bubbles(page)
                    if b.id == bubble_id)

    def test_ctrl_enter_finishes_the_line_and_goes_to_the_next_unfinished(self):
        w = self.window
        b1, b2, b3, b4 = self.lines
        w.select_region(b1)
        w.translation.setFocus()
        QTest.keyClick(w.translation, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.state(b1), "confirmed")
        self.assertEqual((w.page_id, w.selected_id), (self.pages[1], b3), "the confirmed line is skipped")
        self.assertTrue(w.translation.hasFocus())
        self.assertIn("还有 2 句没定稿", w.statusBar().currentMessage())
        QTest.keyClick(w.translation, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(w.selected_id, b3, "a line without a translation is not finished")
        self.assertIn("还没有译文", w.statusBar().currentMessage())
        w.undo_region_edit()
        self.assertEqual(self.state(b1), "machine")
        self.assertEqual((w.page_id, w.selected_id), (self.pages[0], b1))
        self.assertEqual(self.errors, [])

    def test_the_button_and_the_whole_page(self):
        w = self.window
        b1, b2, b3, b4 = self.lines
        w.go_to_page(self.pages[1])
        w.select_region(b4)
        self.assertEqual(w.confirm_button.text(), "定稿 · 下一句")
        self.assertEqual(w.retranslate_button.text(), "重译这句")
        w.confirm_page()
        self.assertEqual((self.state(b3), self.state(b4)), ("empty", "confirmed"))
        self.assertIn("1 句", w.statusBar().currentMessage())
        w.select_region(b4)
        self.assertEqual(w.confirm_button.text(), "已定稿 · 下一句")
        self.assertFalse(w.retranslate_button.isEnabled(), "finished lines are not retranslated")
        w.undo_region_edit()
        self.assertEqual(self.state(b4), "machine")
        w.select_region(b3)
        self.assertEqual(w.retranslate_button.text(), "翻译这句")
        w.confirm_button.click()
        self.assertEqual(w.selected_id, b3)
        self.assertEqual(self.errors, [])

    def test_keys_walk_the_lines_across_pages(self):
        w = self.window
        b1, b2, b3, b4 = self.lines
        w.select_region(b2)
        w.translation.setFocus()
        QTest.keyClick(w.translation, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
        self.assertEqual((w.page_id, w.selected_id), (self.pages[1], b3))
        self.assertTrue(w.translation.hasFocus())
        QTest.keyClick(w.translation, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
        self.assertEqual((w.page_id, w.selected_id), (self.pages[0], b2))
        QTest.keyClick(w.translation, Qt.Key.Key_Escape)
        self.assertTrue(w.canvas.hasFocus())
        w.shortcut_actions["next"].trigger()
        w.shortcut_actions["next"].trigger()
        self.assertEqual(w.selected_id, b4)
        self.assertTrue(w.canvas.hasFocus(), "[ and ] leave the keyboard where it is")
        w.shortcut_actions["next"].trigger()
        self.assertEqual(w.selected_id, b4)
        self.assertIn("最后一句", w.statusBar().currentMessage())
        w.canvas.setFocus()
        QTest.keyClick(w.canvas, Qt.Key.Key_Return)
        self.assertTrue(w.translation.hasFocus())
        self.assertEqual(w.translation.textCursor().position(), len("等等"))
        w.select_region(None)
        w.canvas.setFocus()
        spot = w.canvas.mapFromScene(QPointF(70, 70))
        QTest.mouseDClick(w.canvas.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, spot)
        self.assertEqual(w.selected_id, b3)
        self.assertTrue(w.translation.hasFocus())
        self.assertEqual(self.errors, [])

    def test_page_list_shows_thumbnails_and_progress(self):
        w = self.window
        rows = [w.pages_list.item(i) for i in range(w.pages_list.count())]
        self.assertEqual([r.data(NAME_ROLE) for r in rows], ["a.png", "b.png", "c.png"])
        self.assertTrue(rows[1].text().startswith("2 "))
        self.assertEqual(page_caption(rows[0].data(STATE_ROLE))[0], "待校对 1/2")
        w.select_region(self.lines[0])
        w.confirm_and_next()
        w.update_flow()
        self.assertEqual(page_caption(rows[0].data(STATE_ROLE))[0], "已定稿")
        for _ in range(100):
            w.pages_list.viewport().repaint()
            QTest.qWait(20)
            if len(w.pages_list.thumbnails.images) == 3:
                break
        self.assertEqual(len(w.pages_list.thumbnails.images), 3)

    def test_wheel_scrolls_and_ctrl_wheel_zooms(self):
        w = self.window
        canvas = w.canvas
        canvas.zoom_to(3.0)
        self.assertEqual(w.zoom_control.text(), "300%")
        middle = QPointF(canvas.viewport().rect().center())
        def wheel(modifiers):
            canvas.wheelEvent(QWheelEvent(middle, canvas.viewport().mapToGlobal(middle), QPoint(), QPoint(0, -120),
                                          Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False))
        top = canvas.verticalScrollBar().value()
        wheel(Qt.KeyboardModifier.NoModifier)
        self.assertGreater(canvas.verticalScrollBar().value(), top)
        self.assertAlmostEqual(canvas.zoom_scale(), 3.0)
        wheel(Qt.KeyboardModifier.ControlModifier)
        self.assertAlmostEqual(canvas.zoom_scale(), 2.5)
        w.shortcut_actions["zoom_actual"].trigger()
        self.assertEqual(w.zoom_control.text(), "100%")
        w.zoom_control.in_button.click()
        self.assertEqual(w.zoom_control.text(), "125%")
        w.shortcut_actions["fit"].trigger()
        self.assertTrue(canvas._fit)
        self.assertEqual(w.zoom_control.text(), f"{round(canvas.zoom_scale() * 100)}%")

    def test_the_wheel_leafs_through_the_chapter(self):
        w = self.window
        canvas = w.canvas
        middle = QPointF(canvas.viewport().rect().center())

        def wheel(dy, settle=True):
            if settle:
                canvas._turned.invalidate()
            canvas.wheelEvent(QWheelEvent(middle, canvas.viewport().mapToGlobal(middle), QPoint(), QPoint(0, dy),
                                          Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                          Qt.ScrollPhase.NoScrollPhase, False))
        self.assertEqual(w.page_id, self.pages[0])
        self.assertTrue(canvas._fit)
        wheel(-120)
        self.assertEqual(w.page_id, self.pages[1], "a page wholly in view turns at one notch")
        self.assertIn("第 2 / 3 页", w.statusBar().currentMessage())
        wheel(-120, settle=False)
        self.assertEqual(w.page_id, self.pages[1], "a fast spin right after a turn waits a moment")
        for _ in range(3):
            wheel(-40)
        self.assertEqual(w.page_id, self.pages[2], "small touchpad steps add up to one turn")
        wheel(-120)
        self.assertEqual(w.page_id, self.pages[2])
        self.assertIn("最后一页", w.statusBar().currentMessage())
        wheel(120)
        self.assertEqual(w.page_id, self.pages[1])
        # Zoomed in, the wheel scrolls; past the bottom it takes two more notches to turn.
        canvas.zoom_to(3.0)
        bar = canvas.verticalScrollBar()
        self.assertGreater(bar.maximum(), bar.minimum())
        bar.setValue(bar.minimum())
        wheel(-120)
        self.assertEqual(w.page_id, self.pages[1])
        self.assertGreater(bar.value(), bar.minimum())
        bar.setValue(bar.maximum())
        wheel(-120)
        self.assertEqual(w.page_id, self.pages[1], "one notch past the end only scrolls into the stop")
        wheel(-120)
        self.assertEqual(w.page_id, self.pages[2])
        self.assertTrue(canvas._fit, "the next page opens whole")
        self.assertEqual(self.errors, [])

    def test_the_dialogue_list_takes_the_room_while_no_line_is_chosen(self):
        w = self.window
        split = w.inspector_split
        w.select_region(None)
        free = split.sizes()[0]
        w.select_region(self.lines[0])
        editing = split.sizes()[0]
        self.assertGreater(free, editing + 150, "with no line chosen the list is not left at its editing height")
        total = sum(split.sizes())
        split.setSizes([editing + 40, total - editing - 40])
        split.splitterMoved.emit(editing + 40, 1)
        dragged = split.sizes()[0]
        w.select_region(None)
        self.assertGreater(split.sizes()[0], dragged)
        w.select_region(self.lines[1])
        self.assertEqual(split.sizes()[0], dragged, "the height dragged while editing comes back")
        self.assertEqual(self.errors, [])

    def test_folded_sections_summarise_and_remember(self):
        w = self.window
        w.select_region(self.lines[0])
        self.assertFalse(w.roles_section.is_expanded())
        self.assertEqual(w.roles_section.summary(), "未填写")
        w.roles_section.header.clicked.emit()
        self.assertTrue(w.roles_section.is_expanded())
        self.assertIs(FakeSettings.store["ui/fold_roles"], True)
        w.speaker.setFocus()
        QTest.keyClicks(w.speaker, "Kai")
        QTest.keyClick(w.speaker, Qt.Key.Key_Return)
        self.assertEqual(w.roles_section.summary(), "Kai → ？")
        self.assertIn("px", w.lettering_section.summary())
        self.assertEqual(self.errors, [])

    def test_translate_step_takes_the_chapter_and_one_line_goes_in_one_click(self):
        w = self.window
        ini = QSettings(str(self.folder / "translation.ini"), QSettings.Format.IniFormat)
        seen = []
        def look(dialog):
            seen.append((dialog.scope.currentData(), dialog.redo.isChecked(), dialog.compact))
            return 0
        w.select_region(self.lines[0])
        with patch("translation_dialog.QSettings", return_value=ini), patch.object(TranslationDialog, "exec", look):
            w.translate_button.click()
        self.assertEqual(seen, [("chapter", False, False)], "the first time shows every setting")
        for key, value in (("channel", "api"), ("endpoint", "http://127.0.0.1:9/v1"), ("model", "test-model")):
            ini.setValue(key, value)
        jobs = []
        with patch("translation_dialog.QSettings", return_value=ini), \
             patch.object(TranslationDialog, "exec", side_effect=AssertionError("no dialog for one line")), \
             patch.object(Workbench, "run_job", lambda self, message, operation, done: jobs.append(message)):
            w.retranslate_button.click()
        self.assertEqual(jobs, ["准备翻译…"])
        with patch("translation_dialog.QSettings", return_value=ini), patch.object(TranslationDialog, "exec", look):
            w.translate_button.click()
        self.assertEqual(seen[-1], ("chapter", False, True), "known settings fold to a summary")
        self.assertEqual(self.errors, [])

    @unittest.skipUnless(secret_store.available(), "keys are sealed with the Windows account")
    def test_the_key_is_kept_sealed_on_this_computer(self):
        w = self.window
        ini = QSettings(str(self.folder / "translation.ini"), QSettings.Format.IniFormat)
        ini.setValue("channel", "api")
        w.select_region(self.lines[0])
        with patch("translation_dialog.QSettings", return_value=ini):
            dialog = TranslationDialog(w, w.project, w.page_id, w.selected_id, scope="selected")
            dialog.endpoint.setText("http://127.0.0.1:9/v1")
            dialog.model.setText("test-model")
            dialog.key.setText("sk-test-sealed")
            dialog.submit()
            self.assertTrue(dialog.result())
            stored = {key: ini.value(key) for key in ini.allKeys()}
            self.assertFalse(any("sk-test-sealed" in str(value) for value in stored.values()))
            slot = secret_store.slot("text", "http://127.0.0.1:9/v1")
            self.assertEqual(secret_store.unseal(stored[slot]), "sk-test-sealed")
            again = TranslationDialog(w, w.project, w.page_id, w.selected_id, scope="selected")
            self.assertEqual(again.key.text(), "sk-test-sealed")
            again.endpoint.setText("http://127.0.0.1:8/v1")
            self.assertEqual(again.key.text(), "", "another service has no key yet")
            again.endpoint.setText("http://127.0.0.1:9/v1")
            again.remember_key.setChecked(False)
            again.submit()
            self.assertFalse(ini.contains(slot), "unticking forgets the saved key")


if __name__ == "__main__":
    unittest.main()
