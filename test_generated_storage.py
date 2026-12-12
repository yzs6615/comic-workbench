import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QRect
from PySide6.QtGui import QImage

from page_edits import store_prepared_page
from preprocessing import PreparedPage
from region_groups import merge_regions, split_region
from storage import Project, SCHEMA_VERSION
from test_storage import remove_v9_fields


def sample_png(fmt):
    img = QImage(24, 16, fmt)
    img.fill(0)
    img.setPixel(8, 8, 0xff101010)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert img.save(buffer, "PNG")
    return bytes(buffer.data())


class GeneratedStorageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "page.comicproj"
        self.p = Project.create(self.path)
        self.addCleanup(self.p.close)
        self.page = self.p.add_page("一", b"original").id
        self.points = [(2, 2), (26, 2), (26, 18), (2, 18)]
        self.b = self.p.add_bubble(self.page, self.points)
        self.b = self.p.set_translation(self.b, "等等。", "machine", "zh")
        self.ink = sample_png(QImage.Format.Format_ARGB32)

    def test_reopen_stale_version_and_clear(self):
        p = self.p
        approved = p.set_translation(self.b, self.b.translation, "confirmed", "zh")
        b = p.set_generated_lettering(approved, self.ink, model="demo")
        other = Project.open(self.path)
        self.addCleanup(other.close)
        self.assertEqual(other.bubbles(self.page), [b])
        with self.assertRaises(ValueError):
            other.set_generated_lettering(approved, self.ink, model="late")
        other.add_version(self.page, b"new")
        with self.assertRaises(ValueError):
            p.clear_generated_lettering(b)
        other.use_version(self.page, 0)
        fallback = p.set_generated_lettering(b, None, model="demo", note="refused")
        self.assertEqual((fallback.generated_ink, fallback.gen_mode, fallback.gen_note), (None, "local", "refused"))
        self.assertEqual(p.clear_generated_lettering(fallback), approved)
        self.assertEqual(p.image_bytes(self.page), b"original")

    def test_manual_and_automatic_edits_invalidate_ink_immediately(self):
        p = self.p
        def generated():
            return p.set_generated_lettering(p.bubbles(self.page)[0], self.ink, model="demo")
        operations = [
            lambda b: p.set_manual_emphasis(b, ((0, 1),)),
            lambda b: p.apply_model_lettering(b, "Other", True, 32),
            lambda b: p.set_translation(b, "暂缓。", "machine", "zh"),
        ]
        for edit in operations:
            local = edit(generated())
            self.assertEqual((local.gen_mode, local.generated_ink, local.gen_model), ("local", None, "demo"))
            self.assertEqual(local, p.bubbles(self.page)[0])
        b = generated()
        p.update_bubble(b)
        self.assertEqual(b.gen_mode, "generated")
        changed = replace(b, layout_points=[(3, 3), (20, 3), (20, 14)])
        p.update_bubble(changed)
        self.assertEqual((changed.gen_mode, changed.generated_ink), ("local", None))
        with self.assertRaises(ValueError):
            p.set_generated_lettering(b, self.ink, model="stale")

    def test_split_merge_preserve_protection_even_with_secondary_protected_only(self):
        b = self.p.set_generated_lettering(self.b, self.ink, model="demo")
        parts = [[(2, 2), (14, 2), (14, 18), (2, 18)], [(14, 2), (26, 2), (26, 18), (14, 18)]]
        split_region(self.p, b, parts)
        first, second = self.p.bubbles(self.page)
        self.assertEqual((first.gen_mode, second.gen_mode), ("local", "local"))
        first = self.p.clear_generated_lettering(first)
        merge_regions(self.p, first, second.id)
        merged, = self.p.bubbles(self.page)
        self.assertEqual((merged.gen_mode, merged.generated_ink), ("local", None))

    def test_crop_keeps_ink_upscale_falls_back_and_original_stays_intact(self):
        b = self.p.set_generated_lettering(self.b, self.ink, model="demo")
        for scale, expected in ((1, "generated"), (2, "local")):
            self.p.use_version(self.page, 0)
            image = QImage(28 * scale, 20 * scale, QImage.Format.Format_RGB32)
            image.fill(0xffffffff)
            store_prepared_page(self.p, self.page, PreparedPage(image, QRect(1, 1, 28, 20), scale))
            copied, = self.p.bubbles(self.page)
            self.assertEqual(copied.gen_mode, expected)
            self.assertEqual(copied.generated_ink, self.ink if scale == 1 else None)
        self.p.use_version(self.page, 0)
        self.assertEqual(self.p.bubbles(self.page), [b])

    def test_png_validation_and_version_eight_migration(self):
        for invalid in (b"bad", sample_png(QImage.Format.Format_RGB32),
                        self.ink[:16] + bytes.fromhex("00002001") + self.ink[20:]):
            with self.assertRaises(ValueError):
                self.p.set_generated_lettering(self.b, invalid, model="demo")
        self.p.close()
        with sqlite3.connect(self.path) as db:
            remove_v9_fields(db)
            db.execute("PRAGMA user_version=8")
        db.close()
        reopened = Project.open(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened._connection.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
        self.assertEqual(reopened.bubbles(self.page), [self.b])
