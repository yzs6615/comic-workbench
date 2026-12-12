import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from canvas import ComicCanvas, render_page
from exports import export_chapter, export_effect_layer, export_page
from storage import Project


def make_png(color: str, width: int, height: int) -> bytes:
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(color))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise RuntimeError("Test fixture PNG could not be encoded")
    return bytes(buffer.data())


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.project = Project.create(self.folder / "comic.cwproj")
        self.addCleanup(self.project.close)

    def test_single_page_png_and_jpeg(self):
        page = self.project.add_page("source.png", make_png("transparent", 96, 64))
        for extension in ("png", "jpeg"):
            with self.subTest(extension=extension):
                target = self.folder / f"out.{extension}"
                export_page(self.project, page.id, target)
                image = QImage(str(target))
                self.assertEqual((image.width(), image.height()), (96, 64))
                pixel = image.pixelColor(0, 0)
                if extension == "jpeg":
                    self.assertEqual(pixel, QColor("white"))
                else:
                    self.assertEqual(pixel.alpha(), 0)

    def test_archive_retains_reading_order_and_sizes(self):
        self.project.add_page("z.png", make_png("red", 97, 65))
        self.project.add_page("a.png", make_png("blue", 75, 81))
        target = self.folder / "chapter.cbz"
        export_chapter(self.project, target)
        with ZipFile(target) as archive:
            self.assertEqual(archive.namelist(), ["0001.png", "0002.png"])
            for name, color, width, height in (
                ("0001.png", "red", 97, 65), ("0002.png", "blue", 75, 81)
            ):
                image = QImage.fromData(archive.read(name))
                self.assertEqual((image.width(), image.height()), (width, height))
                self.assertEqual(image.pixelColor(10, 10), QColor(color))

    def test_exported_translation_matches_preview(self):
        original = make_png("red", 120, 100)
        page = self.project.add_page("source.png", original)
        bubble = self.project.add_bubble(page.id, [(15, 15), (105, 15), (105, 85), (15, 85)])
        bubble.translation = "OK"
        self.project.update_bubble(bubble)
        preview = render_page(QImage.fromData(original), [bubble])
        target = self.folder / "translated.png"
        export_page(self.project, page.id, target)
        output = QImage(str(target)).convertToFormat(QImage.Format.Format_ARGB32)
        self.assertEqual(output, preview.convertToFormat(QImage.Format.Format_ARGB32))
        self.assertNotEqual(output, QImage.fromData(original).convertToFormat(QImage.Format.Format_ARGB32))
        self.assertEqual(output.pixelColor(0, 0), QColor("red"))

    def test_failed_export_preserves_previous_file(self):
        self.project.add_page("good.png", make_png("red", 12, 16))
        self.project.add_page("bad.png", b"invalid image")
        target = self.folder / "chapter.cbz"
        target.write_bytes(b"existing archive")
        with self.assertRaisesRegex(OSError, "bad.png"):
            export_chapter(self.project, target)
        self.assertEqual(target.read_bytes(), b"existing archive")
        self.assertFalse(list(self.folder.glob(".comic-export-*")))

    def test_effect_preview_png_cbz_and_separate_layer_share_pixels(self):
        original = make_png("#ccc4ad", 170, 100)
        page = self.project.add_page("source.png", original)
        bubble = self.project.add_bubble(page.id, [(10, 10), (130, 10), (130, 87), (10, 87)])
        bubble.translation = "对白"
        self.project.update_bubble(bubble)
        blue = self.project.add_sound_effect(page.id, 50, 12, 110, 74, text="哐！", color="#0000ff")
        red = self.project.add_sound_effect(page.id, 50, 12, 110, 74, text="哐！", color="#ff0000")
        self.project.add_sound_effect(page.id, 1, 1, 40, 60, text="隐藏", visible=False)
        view = ComicCanvas()
        self.addCleanup(view.close)
        source = QImage.fromData(original)
        view.set_page(source, [])
        view.set_sound_effects([red, blue])
        view.set_bubbles([bubble])
        image_format = QImage.Format.Format_ARGB32

        def scene_image():
            image = QImage(source.size(), image_format)
            image.fill(QColor("transparent"))
            with QPainter(image) as painter:
                view.scene().render(painter)
            return image

        target = self.folder / "layer.png"
        export_effect_layer(self.project, page.id, target)
        layer = QImage(str(target))
        self.assertEqual(layer.size(), source.size())
        self.assertEqual(layer.pixelColor(29, 30).alpha(), 0)
        self.assertEqual(layer.pixelColor(50, 12).alpha(), 0)
        self.assertTrue(any(layer.pixelColor(x, y) == QColor("red")
                            for x in range(50, 160) for y in range(12, 86)))
        composed = render_page(source, [bubble])
        with QPainter(composed) as painter:
            painter.drawImage(0, 0, layer.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied))
        self.assertEqual(scene_image(), composed)
        merged = self.folder / "merged.png"
        export_page(self.project, page.id, merged)
        self.assertEqual(QImage(str(merged)).convertToFormat(image_format), composed)
        chapter = self.folder / "chapter.cbz"
        export_chapter(self.project, chapter)
        with ZipFile(chapter) as archive:
            self.assertEqual(QImage.fromData(archive.read("0001.png")).convertToFormat(image_format), composed)
        view.set_page(source, [bubble])
        self.assertEqual(scene_image(), render_page(source, [bubble]))

    def test_hiding_the_only_effect_exports_transparent_and_restores_source(self):
        original = make_png("black", 30, 30)
        page = self.project.add_page("source.png", original)
        fx = self.project.add_sound_effect(page.id, 0, 0, 30, 30, text="砰")
        self.project.update_sound_effect(fx, replace(fx, visible=False))
        layer = self.folder / "empty.png"
        export_effect_layer(self.project, page.id, layer)
        image = QImage(str(layer))
        self.assertEqual(image.size(), QImage.fromData(original).size())
        self.assertTrue(all(image.pixelColor(x, y).alpha() == 0
                            for x in range(image.width()) for y in range(image.height())))
        self.assertEqual(render_page(QImage.fromData(original), [], self.project.sound_effects(page.id)),
                         QImage.fromData(original))
        with self.assertRaises(ValueError):
            export_effect_layer(self.project, page.id, self.folder / "invalid.jpg")

    def test_layer_switch_affects_page_layer_and_chapter_and_keeps_item_visibility(self):
        original = make_png("#637456", 80, 64)
        page = self.project.add_page("one.png", original)
        second = self.project.add_page("two.png", original)
        fx = self.project.add_sound_effect(page.id, 2, 2, 54, 58, text="砰")
        self.project.add_sound_effect(page.id, 36, 10, 40, 48, text="咔", visible=False)
        self.project.add_sound_effect(second.id, 0, 0, 76, 62, text="嘭")
        base = QImage.fromData(original).convertToFormat(QImage.Format.Format_ARGB32)
        self.project.set_sound_effect_layer_visible(page.id, False)
        merged = self.folder / "page.png"
        export_page(self.project, page.id, merged)
        self.assertEqual(QImage(str(merged)).convertToFormat(base.format()), base)
        isolated = self.folder / "layer.png"
        export_effect_layer(self.project, page.id, isolated)
        layer = QImage(str(isolated)).convertToFormat(base.format())
        blank = QImage(base.size(), base.format())
        blank.fill(QColor("transparent"))
        self.assertEqual(layer, blank)
        book = self.folder / "book.cbz"
        export_chapter(self.project, book)
        with ZipFile(book) as archive:
            self.assertEqual(QImage.fromData(archive.read("0001.png")).convertToFormat(base.format()), base)
            self.assertNotEqual(QImage.fromData(archive.read("0002.png")).convertToFormat(base.format()), base)
        self.project.set_sound_effect_layer_visible(page.id, True)
        export_page(self.project, page.id, merged)
        self.assertEqual(QImage(str(merged)).convertToFormat(base.format()), render_page(base, [], [fx]))
        self.assertEqual([s.visible for s in self.project.sound_effects(page.id)], [True, False])

    def test_empty_and_project_targets_are_rejected(self):
        target = self.folder / "chapter.cbz"
        with self.assertRaises(ValueError):
            export_chapter(self.project, target)
        self.assertFalse(target.exists())
        with self.assertRaises(ValueError):
            export_page(self.project, 1, self.project.path)
        self.assertEqual(self.project.pages(), [])


if __name__ == "__main__":
    unittest.main()
