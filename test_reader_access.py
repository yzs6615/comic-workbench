"""Reader input through the viewport and controls, with no personal shelf or settings."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from library_store import LibraryStore
from reader_dialog import ReaderDialog
from storage import Project
from test_region_tools import png


class ReaderAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.shelf = self.enterContext(closing(LibraryStore(root / "reader.sqlite")))
        book = self.shelf.create_book("试读")
        self.edits = []
        for number in (1, 2):
            path = root / f"{number}.comicproj"
            with closing(Project.create(path)) as p:
                for n in (1, 2):
                    page = p.add_page(f"{n}.png", png())
                    b = p.add_bubble(page.id, [(75, 75), (180, 75), (180, 180), (75, 180)])
                    p.update_bubble(replace(b, source="Wait!", translation="等一下"))
            self.shelf.add_chapter(book.id, path)
        self.reader = r = ReaderDialog(self.shelf, book.id, lambda *args: self.edits.append(args) or False)
        self.addCleanup(r.deleteLater)
        self.addCleanup(r.close)
        r.show()
        r.activateWindow()
        self.area = r.area
        self.area.setFocus()
        self.app.processEvents()

    def wheel(self, delta, mods=Qt.KeyboardModifier.NoModifier):
        view = self.area.viewport()
        pos = view.rect().center()
        event = QWheelEvent(pos, view.mapToGlobal(pos), QPoint(), QPoint(0, delta), Qt.MouseButton.NoButton,
                            mods, Qt.ScrollPhase.NoScrollPhase, False)
        self.app.sendEvent(view, event)
        self.app.processEvents()

    def test_chapter_keys_and_wheel_respect_reading_position(self):
        r, area = self.reader, self.area
        self.wheel(-120)
        self.assertEqual(area.page_index, 1)
        self.assertEqual(r.next.text(), "下一章")
        QTest.keyClick(area, Qt.Key.Key_Right)
        self.assertEqual((r.chapter_box.currentIndex(), area.page_index), (1, 0))
        QTest.keyClick(area, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual((r.chapter_box.currentIndex(), area.page_index), (0, 1))
        QTest.keyClick(area, Qt.Key.Key_PageUp)
        self.assertEqual(area.page_index, 0)
        self.assertIn("第 1 页", area.accessibleName())
        r.mode_box.setCurrentIndex(1)
        r.mode_box.activated.emit(1)
        self.wheel(-120)
        self.assertGreater(area.position()[1], 0)
        self.assertEqual(area.page_index, 0)

    def test_zoom_pan_and_click_at_magnified_position(self):
        r, area = self.reader, self.area
        self.wheel(120, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(r.zoom_box.currentData(), 125)
        area.set_zoom(250)
        self.app.processEvents()
        bar = area.horizontalScrollBar()
        before = bar.value()
        QTest.keyClick(area, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        self.assertGreater(bar.value(), before)
        self.assertEqual(area.page_index, 0)
        rect = area.rects[0]
        pt = QPoint(round(rect.center().x() - bar.value()),
                    round(rect.center().y() - area.verticalScrollBar().value()))
        QTest.mouseClick(area.viewport(), Qt.MouseButton.LeftButton, pos=pt)
        self.assertEqual(self.edits[0][1:3], (area.pages[0].id, 1))
        QTest.keyClick(area, Qt.Key.Key_0, Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertEqual(r.zoom_box.currentData(), 100)
        self.assertEqual((bar.maximum(), area.verticalScrollBar().maximum()), (0, 0))

    def test_space_focus_and_keyboard_line_menu(self):
        r, area = self.reader, self.area
        QTest.keyPress(area, Qt.Key.Key_Space)
        self.assertTrue(area._space)
        r.lines.setFocus()
        self.assertFalse(area._space)
        QTest.keyRelease(area, Qt.Key.Key_Space)
        area.setFocus()
        labels = []

        def choose():
            menu = QApplication.activePopupWidget()
            if menu:
                labels.extend(item.text() for item in menu.actions())
                QTest.keyClick(menu, Qt.Key.Key_Return)
                menu.close()

        QTimer.singleShot(0, choose)
        QTest.keyClick(area, Qt.Key.Key_Return)
        self.assertIn("等一下", labels[0])
        self.assertEqual(self.edits[0][1:3], (area.pages[0].id, 1))

    def test_narrow_footer_moves_hints_below_controls(self):
        r = self.reader
        r.resize(675, 500)
        self.app.processEvents()
        self.assertGreater(r.status.y(), r.lines.y())
        self.assertGreater(r.area.height(), 280)
        r.resize(1024, 700)
        self.app.processEvents()
        self.assertGreater(r.status.x(), r.lines.x())
