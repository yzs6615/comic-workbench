import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from zipfile import ZipFile

from PySide6.QtCore import QRect
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from exports import export_chapter
from page_edits import store_prepared_page
from preprocessing import PreparedPage
from storage import APPLICATION_ID, Project


FIXTURE = Path(__file__).parent / "tests" / "fixtures" / "ocr-dialogue.png"


class PageVersionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_old_file_migration_retains_original_edits(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "旧版.comicproj"
            db = sqlite3.connect(path)
            db.executescript(f"""
                PRAGMA application_id={APPLICATION_ID};
                PRAGMA user_version=1;
                CREATE TABLE pages(id INTEGER PRIMARY KEY, name TEXT, image BLOB);
                CREATE TABLE bubbles(id INTEGER PRIMARY KEY, page_id INTEGER, points TEXT, source TEXT,
                    translation TEXT, speaker TEXT, listener TEXT, font_family TEXT, font_size INTEGER);
                INSERT INTO pages VALUES(1,'old.png',x'0012');
                INSERT INTO bubbles VALUES(1,1,'[[0,0],[3,0],[0,3]]','Hi','嘿','甲','乙','Arial',14);
            """)
            db.close()
            project = Project.open(path)
            try:
                bubble, = project.bubbles(1)
                self.assertEqual((bubble.source, bubble.translation, bubble.speaker, bubble.listener),
                                 ("Hi", "嘿", "甲", "乙"))
                self.assertEqual((bubble.source_origin, bubble.erase_points, bubble.layout_points),
                                 ("manual", None, None))
                self.assertEqual(project.image_bytes(1), b"\x00\x12")
                self.assertEqual(project.active_version(1), 0)
            finally:
                project.close()

    def test_processed_version_keeps_coordinates_and_exports_only_one_page(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "原图与处理图.comicproj"
            project = Project.create(path)
            try:
                page = project.add_page("panel.png", FIXTURE.read_bytes()).id
                original = QImage.fromData(project.image_bytes(page))
                points = [(72, 52), (309, 52), (309, 104), (72, 104)]
                first = project.add_bubble(page, points)
                project.update_bubble(replace(first, source="Wait for me!", translation="等等我！",
                                              source_origin="ocr", erase_points=points, layout_points=points))
                second = project.add_bubble(page, [(0, 0), (70, 0), (70, 65)])
                crossing = project.add_sound_effect(page, 30, 50, 48, 25, text="咚", visible=False,
                                                    font_size=33, color="#774421")
                outside = project.add_sound_effect(page, 20, 10, 30, 25, text="沙")
                project.set_sound_effect_layer_visible(page, False)
                project.set_reading_order(page, [second.id, first.id])
                crop = QRect(50, 40, 300, 100)
                output = original.copy(crop).scaled(crop.size() * 2)
                self.assertEqual(store_prepared_page(project, page, PreparedPage(output, crop, 2)), (1, 1))
                updated, = project.bubbles(page)
                effect, = project.sound_effects(page)
                self.assertFalse(project.sound_effect_layer_visible(page))
                project.set_sound_effect_layer_visible(page, True)
                self.assertEqual((effect.x, effect.y, effect.width, effect.height), (-40, 20, 96, 50))
                self.assertEqual((effect.text, effect.color, effect.font_size, effect.visible),
                                 ("咚", "#774421", 66, False))
                self.assertEqual(updated.points[0], (44, 24))
                self.assertEqual(updated.points, updated.layout_points)
                self.assertEqual(updated.points, updated.erase_points)
                self.assertEqual((updated.source_origin, updated.font_size), ("ocr", first.font_size * 2))
                self.assertEqual(project.image_bytes(page, original=True), FIXTURE.read_bytes())
                version = project.active_version(page)
                project.close()
                project = Project.open(path)
                self.assertEqual(project.active_version(page), version)
                cbz = Path(folder) / "chapter.cbz"
                export_chapter(project, cbz)
                with ZipFile(cbz) as archive:
                    name, = archive.namelist()
                    self.assertEqual(QImage.fromData(archive.read(name)).size(), output.size())
                project.use_version(page, 0)
                self.assertFalse(project.sound_effect_layer_visible(page))
                self.assertEqual(project.sound_effects(page), [crossing, outside])
                self.assertEqual(len(project.bubbles(page)), 2)
                self.assertEqual([b.id for b in project.bubbles(page)], [second.id, first.id])
                self.assertEqual(project.bubbles(page)[1].points, points)
                project.use_version(page, version)
                self.assertTrue(project.sound_effect_layer_visible(page))
                self.assertEqual(project.sound_effects(page), [effect])
                self.assertEqual(project.bubbles(page), [updated])
            finally:
                project.close()
