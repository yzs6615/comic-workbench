import tempfile
import time
import unittest
from pathlib import Path

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDragLeaveEvent, QDropEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from page_import import folder_images, free_project_path, project_name, read_drop
from storage import Project


def picture(path: Path, color="#dbdbdb"):
    path.parent.mkdir(parents=True, exist_ok=True)
    image = QImage(120, 90, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    assert image.save(str(path))
    return path


class ReadDropTests(unittest.TestCase):
    def setUp(self):
        QApplication.instance() or QApplication([])
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def test_loose_files_become_pages_in_page_order(self):
        files = [picture(self.root / "第3话" / name) for name in ("p10.png", "p2.jpg", "p1.webp")]
        notes = self.root / "第3话" / "notes.txt"
        notes.write_text("x", encoding="utf-8")
        drop = read_drop([*files, files[0], notes])
        self.assertEqual(sorted(p.name for p in drop.images), ["p1.webp", "p10.png", "p2.jpg"])
        self.assertEqual(len(drop.images), 3)
        self.assertEqual((drop.name, drop.skipped, drop.project), ("第3话", 1, None))

    def test_a_chapter_folder_gives_its_raw_scans(self):
        chapter = self.root / "chapter_038"
        for sub in ("_before_retranslation", "masks", "original", "translated"):
            for n in (2, 10):
                picture(chapter / sub / f"{n:03d}.png")
        (chapter / "translation.json").write_text("{}", encoding="utf-8")
        images, source = folder_images(chapter)
        self.assertEqual(source, chapter / "original")
        self.assertEqual([p.name for p in images], ["002.png", "010.png"])
        drop = read_drop([chapter])
        self.assertEqual(drop.name, "chapter_038")

    def test_one_picture_folder_inside_is_taken_and_several_are_left_to_the_user(self):
        single = self.root / "单个"
        picture(single / "扫描" / "1.png")
        self.assertEqual([p.name for p in folder_images(single)[0]], ["1.png"])
        several = self.root / "多个"
        picture(several / "上" / "1.png")
        picture(several / "下" / "1.png")
        self.assertEqual(folder_images(several)[0], [])
        self.assertFalse(read_drop([several]).usable)

    def test_a_project_file_is_opened_not_imported(self):
        project = self.root / "已有.comicproj"
        Project.create(project).close()
        drop = read_drop([project, picture(self.root / "1.png")])
        self.assertEqual(drop.project, project)

    def test_names_for_new_projects(self):
        self.assertEqual(project_name(self.root / "社长" / "原图"), "社长")
        self.assertEqual(project_name(self.root / '第1话 <完>|'), "第1话 完")
        Project.create(self.root / "社长.comicproj").close()
        self.assertEqual(free_project_path(self.root, "社长").name, "社长 (2).comicproj")
        self.assertEqual(free_project_path(self.root, "  ").name, "未命名漫画.comicproj")


class DropWindowTests(unittest.TestCase):
    def setUp(self):
        from app import Workbench

        self.app = QApplication.instance() or QApplication([])
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.window = Workbench()
        self.addCleanup(self.window.close)
        self.window.projects_dir = self.root / "projects"
        self.errors = []
        self.window.error = self.errors.append
        self.window.auto_import_action.blockSignals(True)     # leave the saved setting alone
        self.window.auto_import_action.setChecked(False)
        self.window.auto_import_action.blockSignals(False)
        self.window.resize(1200, 800)
        self.window.show()
        QTest.qWait(50)

    def wait_for_files(self, seconds=30):
        end = time.monotonic() + seconds
        while self.window.job is not None and time.monotonic() < end:
            QTest.qWait(20)
        self.assertIsNone(self.window.job)
        self.assertEqual(self.errors, [])

    def drag(self, target, paths, drop=True):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        enter = QDragEnterEvent(QPoint(20, 20), Qt.DropAction.CopyAction, mime,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(target, enter)
        accepted = enter.isAccepted()
        message = self.window.drop_overlay.title if self.window.drop_overlay.isVisible() else None
        if drop and accepted:
            event = QDropEvent(QPointF(20, 20), Qt.DropAction.CopyAction, mime,
                               Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(target, event)
            QTest.qWait(30)
            self.wait_for_files()
        return accepted, message

    def test_pictures_dropped_on_the_start_page_begin_a_project(self):
        w = self.window
        self.assertIs(w.stack.currentWidget(), w.home)
        files = [picture(self.root / "第七话" / f"{n}.png") for n in (10, 2, 1)]
        accepted, message = self.drag(w.home, files)
        self.assertTrue(accepted)
        self.assertIn("新建「第七话」", message)
        self.assertFalse(w.drop_overlay.isVisible())
        self.assertIs(w.stack.currentWidget(), w.editor)
        self.assertEqual(w.project.path, self.root / "projects" / "第七话.comicproj")
        self.assertEqual([p.name for p in w.project.pages()], ["1.png", "2.png", "10.png"])

    def test_a_folder_dropped_in_the_editor_adds_pages_even_over_a_text_box(self):
        w = self.window
        w.use_project(Project.create(self.root / "现有.comicproj"))
        self.assertIs(w.canvas_area.currentWidget(), w.empty_canvas)
        self.assertFalse(w.mode_buttons["cut"].isEnabled())
        chapter = self.root / "第八话"
        for n in (1, 2):
            picture(chapter / "original" / f"{n}.png")
            picture(chapter / "translated" / f"{n}.png")
        accepted, message = self.drag(w.source, [chapter])
        self.assertTrue(accepted)
        self.assertIn("加到「现有」", message)
        self.assertEqual([p.name for p in w.project.pages()], ["1.png", "2.png"])
        self.assertEqual(w.source.toPlainText(), "")
        self.assertIs(w.canvas_area.currentWidget(), w.canvas)
        self.assertTrue(w.mode_buttons["cut"].isEnabled())

    def test_other_files_are_refused_and_a_project_file_opens(self):
        w = self.window
        text = self.root / "说明.txt"
        text.write_text("x", encoding="utf-8")
        self.assertEqual(self.drag(w.home, [text]), (False, None))
        other = self.root / "另一个.comicproj"
        Project.create(other).close()
        accepted, message = self.drag(w.home, [other])
        self.assertTrue(accepted)
        self.assertIn("打开「另一个」", message)
        self.assertEqual(w.project.path, other)

    def test_leaving_the_window_takes_the_veil_away(self):
        w = self.window
        self.drag(w.home, [picture(self.root / "1.png")], drop=False)
        self.assertTrue(w.drop_overlay.isVisible())
        QApplication.sendEvent(w.home, QDragLeaveEvent())
        QTest.qWait(150)
        self.assertFalse(w.drop_overlay.isVisible())
        self.assertIsNone(w.project)

    def test_ctrl_v_pastes_a_screenshot_or_copied_files(self):
        w = self.window
        w.use_project(Project.create(self.root / "粘贴.comicproj"))
        shot = QImage(200, 150, QImage.Format.Format_RGB32)
        shot.fill(QColor("#336699"))
        QApplication.clipboard().setImage(shot)
        w.paste_action.trigger()
        self.wait_for_files()
        pages = w.project.pages()
        self.assertEqual(len(pages), 1)
        self.assertTrue(pages[0].name.startswith("粘贴 ") and pages[0].name.endswith(".png"))
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(picture(self.root / "复制的.png")))])
        QApplication.clipboard().setMimeData(mime)
        w.paste_action.trigger()
        self.wait_for_files()
        self.assertEqual([p.name for p in w.project.pages()][-1], "复制的.png")
        QApplication.clipboard().clear()


if __name__ == "__main__":
    unittest.main()
