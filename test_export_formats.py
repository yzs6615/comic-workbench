import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from export_dialog import ExportDialog
from exports import export_pages, export_chapter
from storage import Project
from test_exports import make_png


class ExportFormatsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.images = self.folder / "images"
        self.project = p = Project.create(self.folder / "1 & 2.comicproj")
        self.addCleanup(p.close)
        self.first = p.add_page("1.png", make_png("blue", 90, 110)).id
        self.second = p.add_page("2.jpg", make_png("orange", 120, 56)).id
        bubble = p.add_bubble(self.first, [(10, 10), (80, 10), (80, 95), (10, 95)])
        bubble.source = "またね"
        bubble.translation = "下次再见"
        p.update_bubble(bubble)
        bubble = p.bubbles(self.first)[0]
        p.save_short_variant(bubble, "再见", manual=True, expected=p.translation_variants(bubble))

    def test_reorder_replaces_only_the_previous_images(self):
        export_pages(self.project, self.images)
        extra = self.images / "notes.txt"
        extra.write_bytes(b"keep")
        self.project.set_page_order([self.second, self.first])
        new = export_pages(self.project, self.images)
        self.assertEqual(set(self.images.iterdir()), {extra, *new})
        self.assertEqual([file.name for file in new], ["01 2.png", "02 1.png"])
        self.assertEqual(extra.read_bytes(), b"keep")
        self.assertEqual(QImage(str(new[0])).width(), 120)

    def test_failure_keeps_the_last_batch_and_manual_changes(self):
        files = export_pages(self.project, self.images)
        original = {p: p.read_bytes() for p in files}
        self.project.set_page_order([self.second, self.first])
        def interrupt(message):
            if "2/2" in message:
                raise OSError("simulated failure")
        with self.assertRaises(OSError):
            export_pages(self.project, self.images, interrupt)
        self.assertEqual(original, {p: p.read_bytes() for p in self.images.iterdir()})
        replace = os.replace
        def prevent_publish(source, target):
            if target.name == "02 1.png":
                raise PermissionError()
            replace(source, target)
        with patch("exports.os.replace", prevent_publish), self.assertRaises(PermissionError):
            export_pages(self.project, self.images)
        self.assertEqual(original, {p: p.read_bytes() for p in self.images.iterdir()})
        files[0].write_bytes(b"hand edited")
        new = export_pages(self.project, self.images)
        self.assertNotEqual(new[0].parent, self.images)
        self.assertEqual(files[0].read_bytes(), b"hand edited")

    def test_image_codecs_and_layered_psd(self):
        for extension in (".webp", ".jpg"):
            first, second = export_pages(self.project, self.images, extension=extension)
            self.assertEqual(QImage(str(first)).width(), 90)
            self.assertEqual(QImage(str(second)).height(), 56)
        psd = export_pages(self.project, self.images, extension=".psd")[0].read_bytes()
        self.assertEqual(psd[:6], b"8BPS\0\1")
        self.assertEqual(int.from_bytes(psd[42:44], "big", signed=True), -2)
        self.assertIn(b"Artwork", psd)
        self.assertIn(b"Lettering", psd)

    def test_text_formats_keep_page_order_and_variants(self):
        self.project.set_page_order([self.second, self.first])
        target = self.folder / "result.json"
        export_chapter(self.project, target)
        data = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual([p["id"] for p in data["pages"]], [self.second, self.first])
        bubble = data["pages"][1]["bubbles"][0]
        self.assertEqual(bubble["variants"]["short"], "再见")
        self.assertTrue(bubble["variants"]["short_manual"])
        target = target.with_suffix(".txt")
        export_chapter(self.project, target)
        text = target.read_text(encoding="utf-8-sig")
        self.assertLess(text.index("2.jpg"), text.index("1.png"))
        self.assertIn("またね\n下次再见", text)

    def test_book_formats(self):
        target = self.folder / "result.epub"
        export_chapter(self.project, target)
        with ZipFile(target) as book:
            self.assertEqual(book.namelist()[0], "mimetype")
            self.assertEqual(book.read("mimetype"), b"application/epub+zip")
            for name in book.namelist():
                if name.endswith((".opf", ".xhtml", ".xml")):
                    ElementTree.fromstring(book.read(name))
            self.assertIn(b"pre-paginated", book.read("book.opf"))
            self.assertIn(b"width=120,height=56", book.read("p0002.xhtml"))
            self.assertEqual(QImage.fromData(book.read("p0001.png")).width(), 90)
        target = target.with_suffix(".pdf")
        export_chapter(self.project, target)
        self.assertTrue(target.read_bytes().startswith(b"%PDF-"))
        self.assertIn(b"%%EOF", target.read_bytes())

    def test_dialog_format_selection(self):
        dialog = ExportDialog(self.project)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.extension, ".png")
        buttons = dialog.group.buttons()
        self.assertEqual(len(buttons), 9)
        for button in buttons:
            button.click()
            self.assertIn(button.text(), dialog.submit.text())
            self.assertEqual(dialog.extension, button.property("extension"))
