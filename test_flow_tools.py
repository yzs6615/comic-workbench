import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app import Workbench
from command_palette import Command, score
from exports import export_folder, export_pages, page_file_names
from storage import Project
from test_region_tools import png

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


def chapter(directory):
    project = Project.create(Path(directory) / "第一话.comicproj")
    ids = [project.add_page(f"{n}.png", png()).id for n in (1, 2, 3)]
    first = project.add_bubble(ids[0], BOX)
    project.update_bubble(replace(first, source="大丈夫？", translation="没事吧？", translation_state="machine"),
                          preserve_translation_state=True)
    second = project.add_bubble(ids[0], LOW)
    project.update_bubble(replace(second, source="うん", translation="嗯", translation_state="confirmed"),
                          preserve_translation_state=True)
    third = project.add_bubble(ids[1], BOX)
    project.update_bubble(replace(third, source="100%だ", source_origin="ocr"))
    return project, ids, [first.id, second.id, third.id]


class ProgressStoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.project, self.pages, self.bubbles = chapter(directory.name)
        self.addCleanup(lambda: self.project.close())

    def test_progress_counts(self):
        p = self.project
        self.assertEqual(p.progress(), {"pages": 3, "scanned": 2, "regions": 3, "translated": 2, "final": 1,
                                        "doubts": 0})
        self.assertEqual(p.unscanned_pages(), [self.pages[2]])
        p.mark_scanned(self.pages[2])
        self.assertEqual(p.unscanned_pages(), [])
        self.assertEqual(p.progress()["scanned"], 3)
        self.assertEqual(p.review_places(), [(self.pages[0], self.bubbles[0])])

    def test_find_lines_takes_the_text_literally(self):
        p = self.project
        self.assertEqual([r[1] for r in p.find_lines("没事")], [self.bubbles[0]])
        self.assertEqual([r[1] for r in p.find_lines("%")], [self.bubbles[2]])
        self.assertEqual(p.find_lines("_"), [])

    def test_export_into_the_folder_beside_the_project(self):
        folder = export_folder(self.project.path)
        self.assertEqual(folder, self.project.path.parent / "第一话 导出")
        written = export_pages(self.project, folder)
        self.assertEqual([f.name for f in written], ["1.png", "2.png", "3.png"])
        self.assertTrue(all(f.stat().st_size > 0 for f in written))
        self.project.set_page_order([self.pages[1], self.pages[0], self.pages[2]])
        self.assertEqual(page_file_names([p.name for p in self.project.pages()]),
                         ["01 2.png", "02 1.png", "03 3.png"])


class PaletteMatchTests(unittest.TestCase):
    def test_letters_may_be_spread_out(self):
        command = Command("导出整章图片 · 存到导出文件夹", "导出", lambda: None)
        self.assertIsNotNone(score(command, "导整"))
        self.assertIsNone(score(command, "整导入"))
        self.assertGreater(score(command, "导出整章"), score(command, "导整"))


class FlowWindowTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        project, self.pages, self.bubbles = chapter(directory.name)
        self.window = Workbench()
        self.addCleanup(self.window.close)
        self.errors = []
        self.window.error = self.errors.append
        self.window.use_project(project)
        self.window.show()
        self.app.processEvents()
        settings = patch("command_palette.QSettings", FakeSettings)
        settings.start()
        self.addCleanup(settings.stop)
        FakeSettings.store = {}

    def wait_job(self):
        for _ in range(300):
            self.app.processEvents()
            if self.window.job is None:
                return
            QTest.qWait(20)
        self.fail("the job did not finish")

    def test_steps_show_how_far_the_chapter_is(self):
        w = self.window
        w.update_flow()
        steps = {s.title: s for s in w.flow_bar.steps}
        self.assertEqual((steps["导入"].caption, steps["导入"].state), ("3 页", "done"))
        self.assertEqual((steps["找对白"].caption, steps["找对白"].state), ("2/3 页", "next"))
        self.assertEqual((steps["翻译"].caption, steps["翻译"].state), ("2/3 处", "todo"))
        self.assertEqual(steps["校对"].caption, "1/3 定稿")
        self.assertEqual(steps["导出"].caption, "整章存为图片")
        self.assertIs(w.translate_button, steps["翻译"])

    def test_find_step_looks_only_at_pages_not_yet_searched(self):
        w = self.window
        with patch.object(w, "find_dialogue") as find:
            w.find_button.click()
        find.assert_called_once_with([self.pages[2]])
        w.project.mark_scanned(self.pages[2])
        with patch.object(w, "find_dialogue") as find, patch.object(w.find_button, "show_menu") as menu:
            w.find_button.click()
        find.assert_not_called()
        menu.assert_called_once()

    def test_review_step_goes_to_the_machine_draft(self):
        w = self.window
        w.go_to_page(self.pages[2])
        w.review_button.click()
        self.assertEqual((w.page_id, w.selected_id), (self.pages[0], self.bubbles[0]))
        self.assertIn("待校对的机器草稿 1/1", w.statusBar().currentMessage())

    def test_export_step_fills_the_folder_and_offers_to_open_it(self):
        w = self.window
        w.export_button.click()
        self.wait_job()
        folder = export_folder(w.project.path)
        self.assertEqual(sorted(f.name for f in folder.iterdir()), ["1.png", "2.png", "3.png"])
        self.assertIn("已导出 3 页", w.statusBar().currentMessage())
        self.assertTrue(w.statusBar().action_button.isVisibleTo(w.statusBar()))
        with patch("app.QDesktopServices.openUrl") as opened:
            w.statusBar().action_button.click()
        self.assertEqual(Path(opened.call_args[0][0].toLocalFile()), folder)
        w.update_flow()
        self.assertTrue(w.export_button.caption.startswith("上次 "))
        self.assertEqual(self.errors, [])

    def test_palette_finds_commands_pages_and_lines(self):
        w = self.window
        w.open_palette()
        palette = w.palette
        self.addCleanup(palette.close)
        titles = [palette.list.item(i).text() for i in range(palette.list.count())]
        self.assertIn("导出整章图片 · 存到导出文件夹", titles)
        self.assertIn("删除当前页", titles)
        palette.field.setText("导整图")
        self.assertEqual(palette.list.currentItem().text(), "导出整章图片 · 存到导出文件夹")
        palette.field.setText("3")
        self.assertEqual(palette.list.currentItem().text(), "跳到第 3 页")
        QTest.keyClick(palette.field, Qt.Key.Key_Return)
        self.assertEqual(w.page_id, self.pages[2])
        w.open_palette()
        palette.field.setText("没事")
        lines = [palette.list.item(i) for i in range(palette.list.count())
                 if palette.list.item(i).data(Qt.ItemDataRole.UserRole + 3) == "line"]
        self.assertEqual([i.text() for i in lines], ["没事吧？"])
        palette.run_item(lines[0])
        self.assertEqual((w.page_id, w.selected_id), (self.pages[0], self.bubbles[0]))
        w.open_palette()
        palette.field.setText("下一页")
        palette.run_item(palette.list.currentItem())
        self.assertEqual(w.page_id, self.pages[1])
        self.assertEqual(FakeSettings.store.get("palette/recent"), ["下一页"])
        w.open_palette()
        self.assertEqual(palette.list.item(0).text(), "最近用过")


if __name__ == "__main__":
    unittest.main()
