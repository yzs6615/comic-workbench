import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog

from app import Workbench
from storage import Project, SCHEMA_VERSION
from test_region_tools import png

BOX = [(20, 20), (120, 20), (120, 120), (20, 120)]


def everything(project):
    db = project._connection
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    return {t: sorted(map(tuple, db.execute(f"SELECT * FROM {t}")), key=repr) for t in tables}


class PageStoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "章.comicproj"
        self.project = Project.create(self.path)
        self.addCleanup(lambda: self.project.close())
        self.ids = [self.project.add_page(f"{n}.png", png()).id for n in (1, 2, 3)]

    def test_order_and_names(self):
        p = self.project
        p.set_page_order([self.ids[2], self.ids[0], self.ids[1]])
        self.assertEqual([x.name for x in p.pages()], ["3.png", "1.png", "2.png"])
        added = p.add_page("4.png", png()).id
        self.assertEqual(p.pages()[-1].id, added, "a new page goes at the end of the chosen order")
        p.rename_page(self.ids[0], "  封面.png ")
        self.assertEqual(p.pages()[1].name, "封面.png")
        with self.assertRaises(ValueError):
            p.set_page_order(self.ids)
        with self.assertRaises(ValueError):
            p.rename_page(self.ids[0], "  ")

    def test_delete_takes_everything_and_restore_puts_it_all_back(self):
        p = self.project
        page = self.ids[1]
        bubble = p.add_bubble(page, BOX)
        p.update_bubble(replace(bubble, source="はい", translation="好"))
        p.add_version(page, png(200, 200))
        p.add_sound_effect(page, 10, 10, 40, 40, text="咚")
        before = everything(p)
        snapshot = p.delete_page(page)
        self.assertEqual([x.id for x in p.pages()], [self.ids[0], self.ids[2]])
        self.assertEqual(p._connection.execute("SELECT count(*) FROM bubbles").fetchone()[0], 0)
        p.restore_page(snapshot)
        self.assertEqual(everything(p), before)

    def test_an_older_project_keeps_its_page_order(self):
        self.project.close()
        db = sqlite3.connect(self.path)
        db.execute("ALTER TABLE pages DROP COLUMN position")
        db.execute("PRAGMA user_version = 12")
        db.commit()
        db.close()
        self.project = Project.open(self.path)
        self.assertEqual([x.id for x in self.project.pages()], self.ids)
        self.assertEqual(self.project._connection.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)


class PageWindowTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        project = Project.create(Path(directory.name) / "章.comicproj")
        self.ids = [project.add_page(f"{n}.png", png()).id for n in (1, 2, 3)]
        bubble = project.add_bubble(self.ids[1], BOX)
        project.update_bubble(replace(bubble, source="大丈夫？", translation="没事吧？"))
        self.bubble = bubble.id
        self.window = Workbench()
        self.addCleanup(self.window.close)
        self.errors = []
        self.window.error = self.errors.append
        self.window.use_project(project)
        self.window.show()
        self.app.processEvents()

    def names(self):
        return [p.name for p in self.window.project.pages()]

    def test_page_keys_turn_pages_but_scroll_inside_a_text_box(self):
        w = self.window
        self.assertEqual(w.page_id, self.ids[0])
        w.shortcut_actions["page_next"].trigger()
        w.shortcut_actions["page_next"].trigger()
        self.assertEqual(w.page_id, self.ids[2])
        w.shortcut_actions["page_next"].trigger()
        self.assertEqual(w.page_id, self.ids[2], "the last page stays")
        w.shortcut_actions["page_previous"].trigger()
        self.assertEqual(w.page_id, self.ids[1])
        w.select_region(self.bubble)
        w.translation.setFocus()
        self.app.processEvents()
        if QApplication.focusWidget() is w.translation:
            w.shortcut_actions["page_next"].trigger()
            self.assertEqual(w.page_id, self.ids[1], "PgDn in the translation box scrolls the box")
        self.assertEqual(w.shortcut_actions["page_next"].shortcut(), QKeySequence("PgDown"))

    def test_delete_a_page_and_take_it_back(self):
        w = self.window
        w.go_to_page(self.ids[1])
        w.pages_list.setFocus()
        self.app.processEvents()
        w.delete_page()
        self.assertEqual(self.names(), ["1.png", "3.png"])
        self.assertEqual(w.page_id, self.ids[2], "the next page is shown")
        self.assertIn("Ctrl+Z", w.statusBar().currentMessage())
        w.undo_action.trigger()
        self.assertEqual(self.names(), ["1.png", "2.png", "3.png"])
        self.assertEqual(w.page_id, self.ids[1])
        self.assertEqual([b.translation for b in w.project.bubbles(self.ids[1])], ["没事吧？"])
        self.assertEqual(self.errors, [])

    def test_delete_key_in_the_page_list_removes_the_page(self):
        w = self.window
        w.pages_list.setFocus()
        self.app.processEvents()
        if QApplication.focusWidget() is not w.pages_list:
            self.skipTest("the window cannot take focus here")
        QTest.keyClick(w.pages_list, Qt.Key.Key_Delete)
        self.assertEqual(self.names(), ["2.png", "3.png"])

    def test_move_drag_and_rename_can_all_be_undone(self):
        w = self.window
        w.move_page(self.ids[2], -1)
        self.assertEqual(self.names(), ["1.png", "3.png", "2.png"])
        self.assertTrue(w.pages_list.item(1).text().startswith("2 "), "the numbers follow the new order")
        w.undo_action.trigger()
        self.assertEqual(self.names(), ["1.png", "2.png", "3.png"])
        # a drag in the list moves the rows; the window stores what it sees
        w.pages_list.model().moveRow(w.pages_list.rootIndex(), 0, w.pages_list.rootIndex(), 3)
        self.app.processEvents()
        self.assertEqual(self.names(), ["2.png", "3.png", "1.png"])
        w.undo_action.trigger()
        self.assertEqual(self.names(), ["1.png", "2.png", "3.png"])
        with patch.object(QInputDialog, "getText", return_value=("封面", True)):
            w.rename_page(self.ids[0])
        self.assertEqual(self.names()[0], "封面")
        w.undo_action.trigger()
        self.assertEqual(self.names()[0], "1.png")
        self.assertEqual(self.errors, [])

    def test_page_menu(self):
        w = self.window
        menu = w.page_menu(self.ids[0])
        texts = [a.text() for a in menu.actions()]
        self.assertEqual(texts[0], "第 1 页 · 1.png")
        self.assertFalse(next(a for a in menu.actions() if a.text() == "上移一页").isEnabled())
        self.assertTrue(next(a for a in menu.actions() if a.text() == "下移一页").isEnabled())
        self.assertIn("在此页后插入图片…", texts)
        self.assertTrue(any(t.startswith("删除这一页") for t in texts))
        menu.deleteLater()

    def test_insert_after_a_page(self):
        w = self.window
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [f.unlink() for f in folder.iterdir()] and folder.rmdir())
        for name in ("a.png", "b.png"):
            (folder / name).write_bytes(png())
        names = [str(folder / "a.png"), str(folder / "b.png")]
        with patch("app.QFileDialog.getOpenFileNames", return_value=(names, "")), \
                patch.object(w, "auto_import_action") as auto:
            auto.isChecked.return_value = False
            w.insert_images_after(self.ids[0])
            for _ in range(200):
                self.app.processEvents()
                if len(self.names()) == 5 and w.job is None:
                    break
                QTest.qWait(20)
        self.assertEqual(self.names(), ["1.png", "a.png", "b.png", "2.png", "3.png"])

    def test_dialogue_list_shows_text_and_follows_typing(self):
        w = self.window
        w.go_to_page(self.ids[1])
        self.assertEqual(w.regions_heading.text(), "本页对白 · 1")
        row = w.region_list.findData(self.bubble)
        self.assertEqual(row, 1)
        w.region_list.setCurrentRow(row)
        self.assertEqual(w.selected_id, self.bubble)
        w.translation.setPlainText("真的没事？")
        w.save_region()
        from region_list import TRANSLATION_ROLE
        self.assertEqual(w.region_list.item(row).data(TRANSLATION_ROLE), "真的没事？")
        rect = w.region_list.visualItemRect(w.region_list.item(row))
        self.assertGreaterEqual(rect.height(), 60, "each row has room for source and translation")
        w.canvas.select_bubble(None)
        w.select_region(None)
        self.assertEqual(w.region_list.currentRow(), 0)


if __name__ == "__main__":
    unittest.main()
