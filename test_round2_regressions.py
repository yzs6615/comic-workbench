"""Round-2 regression tests covering all 13 known issues, extra audit fixes, and decoupled services."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from struct import unpack
from unittest.mock import Mock, patch
from xml.etree import ElementTree
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QBuffer, QIODevice, QRect
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from app import Workbench
from auto_dialogue import DialogueFinder, FoundDialogue, read_region
from chapter_review import ReviewDialog
from dialogue_service import commit_found_dialogue, plan_refind, record_scan_failure
from export_formats import write_psd
from exports import export_chapter, export_page
from gen_provider import ImageConfig, ImageConfigurationError
from generated_pixels import rgba
from generative_jobs import plan_ink, run_ink
from import_service import import_series
from library_store import LibraryStore
from page_edits import store_prepared_page
from page_import import discover_chapters, folder_images, inspect_folder, read_drop
from preprocessing import PreparedPage
from reader_edit import ReaderEditDialog
from review_data import Rule, prior_suggestions, save_review, scan_review, settings
from storage import Project, SCHEMA_VERSION
from test_generated_storage import sample_png
from translation_jobs import plan_translation
from undo_store import StaleUndoError, UndoManager
from workbench_service import ChapterSession


def make_rgba_png(w=240, h=160, color=(200, 210, 220, 255)) -> bytes:
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(QColor(*color))
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    assert img.save(buf, "PNG")
    return bytes(buf.data())


def parse_and_recomposite_psd(psd_bytes: bytes) -> tuple[list[tuple[str, np.ndarray]], np.ndarray]:
    """Spec-compliant PSD v1 8-bit RGB parser + Porter-Duff straight-alpha layer recompositor."""
    sig, ver = unpack(">4sH", psd_bytes[:6])
    assert sig == b"8BPS" and ver == 1
    channels, h, w, depth, mode = unpack(">HIIHH", psd_bytes[12:26])
    assert channels == 4 and depth == 8 and mode == 3
    pos = 26
    cm_len = unpack(">I", psd_bytes[pos:pos + 4])[0]
    pos += 4 + cm_len
    ir_len = unpack(">I", psd_bytes[pos:pos + 4])[0]
    pos += 4 + ir_len
    _lm_len = unpack(">I", psd_bytes[pos:pos + 4])[0]
    pos += 4
    _li_len = unpack(">I", psd_bytes[pos:pos + 4])[0]
    pos += 4
    layer_count = unpack(">h", psd_bytes[pos:pos + 2])[0]
    pos += 2
    n_layers = abs(layer_count)
    records = []
    for _ in range(n_layers):
        top, left, bottom, right, nch = unpack(">4iH", psd_bytes[pos:pos + 18])
        pos += 18
        ch_info = []
        for _ in range(nch):
            cid, clen = unpack(">hI", psd_bytes[pos:pos + 6])
            pos += 6
            ch_info.append((cid, clen))
        blend_sig, blend_key, opacity, _clip, _flags, _filler = unpack(">4s4sBBBB", psd_bytes[pos:pos + 12])
        assert blend_sig == b"8BIM" and blend_key == b"norm"
        pos += 12
        extra_len = unpack(">I", psd_bytes[pos:pos + 4])[0]
        extra = psd_bytes[pos + 4:pos + 4 + extra_len]
        pos += 4 + extra_len
        name_len = extra[8]
        name = extra[9:9 + name_len].decode("ascii", errors="replace")
        records.append((name, top, left, bottom, right, ch_info, opacity))
    layers = []
    for name, top, left, bottom, right, ch_info, opacity in records:
        lh, lw = bottom - top, right - left
        arr = np.zeros((lh, lw, 4), dtype=np.uint8)
        for cid, clen in ch_info:
            comp = unpack(">H", psd_bytes[pos:pos + 2])[0]
            assert comp == 0
            plane = np.frombuffer(psd_bytes[pos + 2:pos + clen], dtype=np.uint8).reshape(lh, lw)
            pos += clen
            idx = 3 if cid == -1 else cid
            arr[:, :, idx] = plane
        layers.append((name, arr))
    comp = layers[0][1].astype(np.float64) / 255.0
    for _, layer in layers[1:]:
        src = layer.astype(np.float64) / 255.0
        sa = src[:, :, 3:4]
        da = comp[:, :, 3:4]
        out_a = sa + da * (1.0 - sa)
        out_rgb = np.where(
            out_a > 0,
            (src[:, :, :3] * sa + comp[:, :, :3] * da * (1.0 - sa)) / np.maximum(out_a, 1e-12),
            0.0,
        )
        comp = np.concatenate([out_rgb, out_a], axis=2)
    return layers, np.clip(np.round(comp * 255.0), 0, 255).astype(np.uint8)


class Round2P0Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        from test_flow_tools import FakeSettings
        self.enterContext(patch.object(FakeSettings, "store", {}))
        self.enterContext(patch("app.QSettings", FakeSettings))
        self.enterContext(patch("app.remember_recent_project"))
        self.enterContext(patch("app.load_recent_projects", return_value=[]))

    def test_01_merge_and_split_atomic_undo_redo_with_full_metadata(self):
        project = Project.create(self.root / "p1.comicproj")
        page = project.add_page("1.png", make_rgba_png()).id
        other_page = project.add_page("2.png", make_rgba_png()).id
        reveal = project.add_bubble(other_page, [(10, 10), (80, 10), (80, 60), (10, 60)])
        project.update_bubble(replace(reveal, source="真相", translation="真相"))
        reveal = project.bubbles(other_page)[0]

        w = Workbench()
        self.addCleanup(w.close)
        w.use_project(project)
        w.create_region([(10, 10), (80, 10), (80, 60), (10, 60)])
        b1_id = w.selected_id
        w.source.setPlainText("你好")
        w.translation.setPlainText("你好世界")
        w.speaker.setText("甲")
        w.speaker.setModified(True)
        w.listener.setText("乙")
        w.listener.setModified(True)
        w.finish_role_input()

        w.create_region([(80, 10), (150, 10), (150, 60), (80, 60)])
        b2_id = w.selected_id
        w.source.setPlainText("再见")
        w.translation.setPlainText("回头见")

        # Attach full rich metadata to b1 and b2 before merging
        b1, b2 = project.bubbles(page)
        project.save_short_variant(b1, "你好", manual=True, expected=project.translation_variants(b1))
        b1 = project.set_manual_emphasis(b1, ((0, 2),))
        ink = sample_png(QImage.Format.Format_ARGB32)
        b1 = project.set_generated_lettering(b1, ink, model="m1")
        project.set_source_check(b2, {"quote": "再见", "fix": "再会", "reason": "形近"})
        save_review(project, b1, b1.translation, Rule("你好", "你好", True),
                    partner=reveal, other_text=reveal.translation, secret="秘密")
        before_b1, before_b2 = project.bubbles(page)
        before_pairs, before_rules = settings(project)
        before_variants = project.translation_variants(before_b1)
        before_check = project.source_check(before_b2)

        w.show_page(w.pages_list.currentItem())
        w.select_region(b2_id)
        with patch("region_groups.merge_dialog", return_value=b1_id):
            w.edit_group(True)
        self.assertEqual(len(project.bubbles(page)), 1)

        # Switch to a processed version then undo: must switch back to v0 and restore BOTH bubbles!
        v1 = project.add_version(page, make_rgba_png())
        self.assertEqual(project.active_version(page), v1)
        w.undo_region_edit()
        self.assertEqual(project.active_version(page), 0)
        restored = project.bubbles(page)
        self.assertEqual([b.id for b in restored], [b1_id, b2_id])
        self.assertEqual(restored, [before_b1, before_b2])
        self.assertEqual(project.translation_variants(restored[0]), before_variants)
        self.assertEqual(project.source_check(restored[1]), before_check)
        self.assertEqual(settings(project), (before_pairs, before_rules))

        # Redo merge cleanly
        w.redo_region_edit()
        self.assertEqual(len(project.bubbles(page)), 1)
        # Undo merge again to restore 2 bubbles, then test split + undo + redo
        w.undo_region_edit()
        self.assertEqual(len(project.bubbles(page)), 2)

        w.select_region(b1_id)
        parts = [[(10, 10), (45, 10), (45, 60), (10, 60)], [(46, 10), (80, 10), (80, 60), (46, 60)]]
        with patch("region_groups.split_dialog", return_value=parts):
            w.edit_group(False)
        self.assertEqual(len(project.bubbles(page)), 3)
        w.undo_region_edit()
        self.assertEqual([b.id for b in project.bubbles(page)], [b1_id, b2_id])
        self.assertEqual(project.bubbles(page)[0], before_b1)
        w.redo_region_edit()
        self.assertEqual(len(project.bubbles(page)), 3)

    def test_02_refind_protects_all_human_edits_and_never_predeletes(self):
        project = Project.create(self.root / "p2.comicproj")
        self.addCleanup(project.close)
        pg = project.add_page("1.png", make_rgba_png()).id

        def add_ocr(x, text):
            b = project.add_bubble(pg, [(x, 10), (x + 30, 10), (x + 30, 50), (x, 50)])
            project.update_bubble(replace(b, source=text, source_origin="ocr"))
            return project.bubbles(pg)[-1]

        untouched = add_ocr(10, "untouched")
        with_speaker = add_ocr(50, "speaker")
        project.update_bubble(replace(with_speaker, speaker="社长"))
        with_font = add_ocr(90, "font")
        project.update_bubble(replace(with_font, font_size=36))
        reshaped = add_ocr(130, "reshaped")
        project.update_bubble(replace(reshaped, points=[(130, 10), (165, 10), (165, 50), (130, 50)]))
        with_check = add_ocr(170, "doubt")
        project.set_source_check(with_check, {"quote": "doubt", "fix": "fixed", "reason": "typo"})

        plan = plan_refind(project, [pg])
        self.assertEqual(plan.replaceable_ids[pg], [untouched.id])

        # Empty-result anomaly protects existing untouched OCR region instead of wiping it.
        empty_res = commit_found_dialogue(
            project, pg, 0, [], mode="refind", candidate_replace_ids=plan.replaceable_ids[pg],
        )
        self.assertTrue(empty_res.preserved_on_empty)
        self.assertIn(untouched.id, [b.id for b in project.bubbles(pg)])

        # Live edit while OCR runs in background spares the bubble at commit time!
        live = project.bubbles(pg)[0]
        project.update_bubble(replace(live, listener="秘书"))
        new_item = FoundDialogue([(10, 10), (40, 10), (40, 50), (10, 50)], "replaced", True, 0.9, True)
        res = commit_found_dialogue(
            project, pg, 0, [new_item], mode="refind", candidate_replace_ids=[untouched.id],
        )
        self.assertEqual(res.removed_count, 0)
        self.assertIn(untouched.id, [b.id for b in project.bubbles(pg)])

        # Version change while OCR ran in background skips stale write safely.
        project.add_version(pg, make_rgba_png())
        stale = commit_found_dialogue(project, pg, 0, [new_item], mode="refind", candidate_replace_ids=[])
        self.assertTrue(stale.skipped_stale)
        self.assertEqual(project.bubbles(pg), [])

    def test_03_large_batch_undo_scales_1_26_51_100_pages_and_partial_cancel(self):
        for page_count in (1, 26, 51, 100):
            with self.subTest(pages=page_count):
                p = Project.create(self.root / f"scale_{page_count}.comicproj")
                session = ChapterSession(p)
                self.addCleanup(session.close)
                page_ids = []
                for i in range(page_count):
                    pid = p.add_page(f"{i + 1:03d}.png", make_rgba_png(60, 60)).id
                    b = p.add_bubble(pid, [(5, 5), (45, 5), (45, 45), (5, 45)])
                    p.update_bubble(replace(b, source=f"old_{i}", source_origin="ocr"))
                    page_ids.append(pid)

                plan = session.plan_refind()
                session.begin_ocr_batch(f"重新找对白（{page_count} 页）")
                # Simulate partial cancel on 51-page run (only first 20 pages complete)
                completed = 20 if page_count == 51 else page_count
                for i, pid in enumerate(page_ids[:completed]):
                    item = FoundDialogue([(5, 5), (45, 5), (45, 45), (5, 45)], f"new_{i}", True, 0.9, True)
                    session.commit_ocr_page(pid, 0, [item], mode="refind", candidate_replace_ids=plan.replaceable_ids[pid])
                if completed < page_count:
                    session.record_ocr_cancelled(page_ids[completed:], plan.expected_versions)
                session.finish_ocr_batch()

                self.assertEqual(session.undo_manager.undo_count, 1)
                self.assertEqual(p.bubbles(page_ids[0])[0].source, "new_0")
                self.assertEqual(p.bubbles(page_ids[completed - 1])[0].source, f"new_{completed - 1}")
                if completed < page_count:
                    self.assertEqual(p.bubbles(page_ids[completed])[0].source, f"old_{completed}")

                # Single undo restores EVERY page including page 0!
                outcome = session.undo()
                self.assertIsNotNone(outcome)
                self.assertEqual(p.bubbles(page_ids[0])[0].source, "old_0")
                self.assertEqual(p.bubbles(page_ids[completed - 1])[0].source, f"old_{completed - 1}")
                # Redo restores all committed pages again!
                session.redo()
                self.assertEqual(p.bubbles(page_ids[0])[0].source, "new_0")
                self.assertEqual(p.bubbles(page_ids[completed - 1])[0].source, f"new_{completed - 1}")

    def test_04_05_multi_window_review_conflict_protects_text_rules_and_pairs(self):
        path = self.root / "concurrent.comicproj"
        p_a = Project.create(path)
        self.addCleanup(p_a.close)
        pg1 = p_a.add_page("1.png", make_rgba_png()).id
        pg2 = p_a.add_page("2.png", make_rgba_png()).id
        ba = p_a.add_bubble(pg1, [(10, 10), (100, 10), (100, 80), (10, 80)])
        p_a.update_bubble(replace(ba, source="先生", translation="先生", speaker="甲", listener="乙"))
        bb = p_a.add_bubble(pg2, [(10, 10), (100, 10), (100, 80), (10, 80)])
        p_a.update_bubble(replace(bb, source="秘密", translation="真相", speaker="甲", listener="乙"))
        ba, bb = p_a.bubbles(pg1)[0], p_a.bubbles(pg2)[0]

        p_b = Project.open(path)
        self.addCleanup(p_b.close)

        # Case A (#4): Window A opens ba, Window B edits text, Window A switches partner then saves
        dlg = ReviewDialog(p_a, *scan_review(p_a, lambda _: None, self.root / "s.db"))
        self.addCleanup(dlg.deleteLater)
        dlg.load(ba.id)
        save_review(p_b, ba, "外部校对修订", None)
        dlg.partner.setCurrentIndex(dlg.partner.findData(bb.id))
        dlg.save()
        self.assertFalse(dlg.saved)
        self.assertEqual(p_b.bubbles(pg1)[0].translation, "外部校对修订")
        # User can reload latest OR keep draft
        dlg.reload_current(keep_draft=False)
        self.assertEqual(dlg.main.editor.toPlainText(), "外部校对修订")

        # Case B (#5): Two connections open updated ba; B adds rule+pair WITHOUT editing text; A saves directly
        ba_a = p_a.bubbles(pg1)[0]
        ba_b = p_b.bubbles(pg1)[0]
        bb_b = p_b.bubbles(pg2)[0]
        save_review(p_b, ba_b, ba_b.translation, Rule("先生", "修订", True),
                    partner=bb_b, other_text=bb_b.translation, secret="真相")
        with self.assertRaisesRegex(ValueError, "其他窗口变更"):
            save_review(p_a, ba_a, ba_a.translation, None)
        pairs, rules = settings(p_b)
        self.assertEqual(pairs, {ba.id: (bb.id, "真相")})
        self.assertEqual(rules, {ba.id: Rule("先生", "修订", True)})

    def test_06_prepared_page_preserves_review_metadata_without_polluting_original(self):
        shelf = self.root / "shelf.sqlite3"
        ch1 = self.root / "ch1.comicproj"
        ch2 = self.root / "ch2.comicproj"
        p = Project.create(ch1)
        self.addCleanup(p.close)
        Project.create(ch2).close()
        with closing(LibraryStore(shelf)) as lib:
            lib.add_chapters(lib.create_book("作品").id, [ch1, ch2])

        pg1 = p.add_page("1.png", make_rgba_png(240, 160)).id
        pg2 = p.add_page("2.png", make_rgba_png(240, 160)).id
        kept = p.add_bubble(pg1, [(20, 20), (100, 20), (100, 80), (20, 80)])
        p.update_bubble(replace(kept, source="大丈天", source_origin="ocr", translation="没事", speaker="甲", listener="乙"))
        cropped_out = p.add_bubble(pg1, [(210, 120), (239, 120), (239, 159), (210, 159)])
        p.update_bubble(replace(cropped_out, source="边角", translation="角落"))
        rev = p.add_bubble(pg2, [(20, 20), (100, 20), (100, 80), (20, 80)])
        p.update_bubble(replace(rev, source="はい", translation="揭晓", speaker="甲", listener="乙"))
        kept, cropped_out = p.bubbles(pg1)
        rev = p.bubbles(pg2)[0]

        p.set_source_check(kept, {"quote": "大丈天", "fix": "大丈夫", "reason": "形近"})
        save_review(p, kept, "没事", Rule("大丈天", "没事", True), partner=rev, other_text="揭晓", secret="秘密")

        # Crop 5px off right & bottom of page 1: `kept` stays, `cropped_out` excluded
        crop = QRect(0, 0, 235, 155)
        img1 = QImage.fromData(p.image_bytes(pg1)).copy(crop)
        self.assertEqual(store_prepared_page(p, pg1, PreparedPage(img1, crop, 1)), (1, 1))
        kept_v1, = p.bubbles(pg1)
        self.assertEqual(p.source_check_places(), [(pg1, kept_v1.id)])
        pairs_v1, rules_v1 = settings(p)
        self.assertEqual(pairs_v1, {kept_v1.id: (rev.id, "秘密")})
        self.assertEqual(rules_v1, {kept_v1.id: Rule("大丈天", "没事", True)})
        hints, _ = prior_suggestions(ch2, shelf)
        self.assertEqual(len(hints), 1)

        # Also prepare page 2: cross-page pair resolves automatically to rev_v1 via logical_id!
        img2 = QImage.fromData(p.image_bytes(pg2)).copy(crop)
        store_prepared_page(p, pg2, PreparedPage(img2, crop, 1))
        rev_v1, = p.bubbles(pg2)
        self.assertEqual(settings(p)[0], {kept_v1.id: (rev_v1.id, "秘密")})

        # Modifying v1 rule does NOT pollute v0 when switching back to original!
        save_review(p, kept_v1, "没事了", None, partner=None)
        p.use_version(pg1, 0)
        p.use_version(pg2, 0)
        self.assertEqual(p.source_check_places(), [(pg1, kept.id)])
        self.assertEqual(settings(p), ({kept.id: (rev.id, "秘密")}, {kept.id: Rule("大丈天", "没事", True)}))


class Round2P1P2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        from test_flow_tools import FakeSettings
        self.enterContext(patch.object(FakeSettings, "store", {}))
        self.enterContext(patch("app.QSettings", FakeSettings))
        self.enterContext(patch("app.remember_recent_project"))
        self.enterContext(patch("app.load_recent_projects", return_value=[]))

    def test_07_folder_and_series_import_filters_noise_and_separates_chapters(self):
        series = self.root / "测试作品" / "manga"
        # Root temp dirs and contact sheets
        for noise in ("_contact_new.jpg", "_c058_right_raw.png"):
            (series / noise).parent.mkdir(parents=True, exist_ok=True)
            (series / noise).write_bytes(make_rgba_png(40, 40))
        (series / "_tmp57").mkdir(parents=True, exist_ok=True)
        (series / "_tmp57" / "001.png").write_bytes(make_rgba_png(40, 40))
        # Two chapters with contact sheets and original/ subfolders
        for ch_name, pages in (("chapter_041", 3), ("chapter_042", 4)):
            ch = series / ch_name
            (ch / "original").mkdir(parents=True)
            (ch / "translated").mkdir()
            (ch / "masks").mkdir()
            (ch / "original_contact.jpg").write_bytes(make_rgba_png(40, 40))
            (ch / "_debug_p1.png").write_bytes(make_rgba_png(40, 40))
            for i in range(1, pages + 1):
                (ch / "original" / f"{i:03d}.png").write_bytes(make_rgba_png(40, 40))
                (ch / "translated" / f"{i:03d}.png").write_bytes(make_rgba_png(40, 40))

        imgs42, src42 = folder_images(series / "chapter_042")
        self.assertEqual(src42, series / "chapter_042" / "original")
        self.assertEqual([p.name for p in imgs42], ["001.png", "002.png", "003.png", "004.png"])

        drop = read_drop([series])
        self.assertTrue(drop.usable)
        self.assertEqual(drop.images, [])
        self.assertEqual(drop.series_name, "测试作品")
        self.assertEqual([(c.name, len(c.images)) for c in drop.chapters], [("chapter_041", 3), ("chapter_042", 4)])

        lib_path = self.root / "shelf.sqlite3"
        result = import_series(drop.chapters, drop.series_name, self.root / "projects", lib_path)
        self.assertEqual(len(result.project_paths), 2)
        self.assertEqual(result.total_pages, 7)
        with closing(LibraryStore(lib_path)) as shelf:
            book, = shelf.books()
            self.assertEqual(book.title, "测试作品")
            self.assertEqual([c.title for c in shelf.chapters(book.id)], ["chapter_041", "chapter_042"])

        # Ambiguous dual raw folders produce candidates instead of guessing silently
        ambig = self.root / "ambig"
        (ambig / "original").mkdir(parents=True)
        (ambig / "raw").mkdir(parents=True)
        (ambig / "original" / "1.png").write_bytes(make_rgba_png(40, 40))
        (ambig / "raw" / "1.png").write_bytes(make_rgba_png(40, 40))
        info = inspect_folder(ambig)
        self.assertEqual(info.images, [])
        self.assertEqual(len(info.candidates), 2)

    def test_07b_all_26_chapters_538_pages(self):
        # Same scale and directory shapes without requiring an author's local archive.
        root = self.root / "合成测试作品" / "manga"
        counts = [20,22,20,20,21] + [21] * 15 + [20] * 6
        for chapter, count in zip([*range(38,61),63,64,66], counts, strict=True):
            folder = root / f"chapter_{chapter:03d}"
            raw = folder / "original"
            raw.mkdir(parents=True)
            (folder / "original_contact.jpg").touch()
            for i in range(count):
                (raw / f"{i+1:03d}.png").touch()
        series_name, chapters = discover_chapters(root)
        self.assertEqual(series_name, "合成测试作品")
        self.assertEqual(len(chapters), 26)
        self.assertEqual(sum(len(c.images) for c in chapters), 538)
        for ch in ("chapter_041", "chapter_042", "chapter_043", "chapter_059", "chapter_060"):
            imgs, src = folder_images(root / ch)
            self.assertEqual(src.name, "original")
            self.assertEqual(len(imgs), len(list((root / ch / "original").glob("*.png"))))

    def test_08_per_version_scan_states_and_failed_page_never_complete(self):
        p = Project.create(self.root / "p8.comicproj")
        self.addCleanup(p.close)
        pg = p.add_page("1.png", make_rgba_png(100, 100)).id
        p.mark_scanned(pg)
        self.assertEqual(p.scan_state(pg), ("no_dialogue", ""))
        self.assertEqual(p.unscanned_pages(), [])

        img = QImage(200, 200, QImage.Format.Format_RGB32)
        img.fill(0xFFFFFFFF)
        store_prepared_page(p, pg, PreparedPage(img, QRect(0, 0, 100, 100), 2))
        self.assertEqual(p.scan_state(pg), ("needs_rescan", ""))
        self.assertEqual(p.unscanned_pages(), [pg])
        self.assertEqual(p.progress()["scanned"], 0)

        record_scan_failure(p, pg, p.active_version(pg), "解码失败")
        self.assertEqual(p.scan_state(pg), ("failed", "解码失败"))
        self.assertEqual(p.progress()["scanned"], 0)
        self.assertEqual(p.scan_summary()["failed"], 1)

        p.use_version(pg, 0)
        self.assertEqual(p.scan_state(pg), ("no_dialogue", ""))
        self.assertEqual(p.progress()["scanned"], 1)

    def test_09_workflow_sync_on_source_fill_and_post_export_edit(self):
        p = Project.create(self.root / "p9.comicproj")
        pg = p.add_page("1.png", make_rgba_png()).id
        p.mark_scanned(pg)
        b = p.add_bubble(pg, [(10, 10), (80, 10), (80, 60), (10, 60)])
        w = Workbench()
        self.addCleanup(w.close)
        w.use_project(p)
        w.select_region(b.id)
        w.update_flow()
        QTest.qWait(150)
        self.assertEqual(w.guide.action, "source")
        w.source.setPlainText("こんにちは")
        QTest.qWait(200)
        self.assertEqual(w.guide.action, "translate")
        w.translation.setPlainText("你好")
        w.last_output = self.root
        w.output_revision = p.edit_revision()
        w.update_flow()
        QTest.qWait(150)
        self.assertEqual(w.guide.action, "open")
        w.translation.setPlainText("你好修改")
        QTest.qWait(200)
        self.assertEqual(w.guide.action, "export")

    def test_10_auto_continue_waits_for_modal_and_runs_once(self):
        p = Project.create(self.root / "p10.comicproj")
        pg = p.add_page("1.png", make_rgba_png()).id
        b = p.add_bubble(pg, [(10, 10), (80, 10), (80, 60), (10, 60)])
        p.update_bubble(replace(b, source="テスト"))
        w = Workbench()
        self.addCleanup(w.close)
        w.use_project(p)
        w.show()
        w.guide.chain.setChecked(True)
        calls = []
        with patch.object(w, "translate_dialog", side_effect=lambda: calls.append(1)):
            modal = QDialog(w)
            modal.setModal(True)
            modal.show()
            self.app.processEvents()
            w.continue_workflow("translate")
            self.app.processEvents()
            self.assertEqual(calls, [])
            modal.close()
            QTest.qWait(80)
            self.assertEqual(calls, [1])
            # Opening & closing another modal must NOT trigger a duplicate call
            modal2 = QDialog(w)
            modal2.setModal(True)
            modal2.show()
            self.app.processEvents()
            modal2.close()
            QTest.qWait(80)
            self.assertEqual(calls, [1])

    def test_11_chained_links_and_cycles_blocked_across_review_and_reader(self):
        p = Project.create(self.root / "p11.comicproj")
        self.addCleanup(p.close)
        pg = p.add_page("1.png", make_rgba_png()).id
        b1 = p.add_bubble(pg, [(10, 10), (60, 10), (60, 40), (10, 40)])
        b2 = p.add_bubble(pg, [(70, 10), (120, 10), (120, 40), (70, 40)])
        b3 = p.add_bubble(pg, [(130, 10), (180, 10), (180, 40), (130, 40)])
        for b, s, t in ((b1, "s1", "t1"), (b2, "s2", "t2"), (b3, "s3", "t3")):
            p.update_bubble(replace(b, source=s, translation=t))
        b1, b2, b3 = p.bubbles(pg)

        save_review(p, b2, "t2", None, partner=b3, other_text="t3", secret="SECRET")
        b1, b2, b3 = p.bubbles(pg)
        # Right pane (b2) violating its own b2->b3 secret must reject BOTH a and b2 atomically
        with self.assertRaisesRegex(ValueError, "谜底"):
            save_review(p, b1, "edited_t1", None, partner=b2, other_text="leaked SECRET", secret="")
        self.assertEqual(p.bubbles(pg)[0].translation, "t1")
        self.assertEqual(p.bubbles(pg)[1].translation, "t2")

        # Cycle b1 -> b2 -> b3 -> b1 blocked
        save_review(p, b1, "t1", None, partner=b2, other_text="t2", secret="X")
        b1, b2, b3 = p.bubbles(pg)
        with self.assertRaisesRegex(ValueError, "循环"):
            save_review(p, b3, "t3", None, partner=b1, other_text="t1", secret="")

        # ReaderEditDialog also blocks exposing secret
        dlg = ReaderEditDialog(p, pg, b2.id)
        self.addCleanup(dlg.deleteLater)
        dlg.translation.setPlainText("oops SECRET")
        dlg.save()
        self.assertIn("谜底", dlg.status.text())
        self.assertEqual(p.bubbles(pg)[1].translation, "t2")

    def test_12_psd_translucent_and_transparent_recomposite_matches_png(self):
        for label, bg in (("translucent", (120, 160, 200, 128)),
                          ("transparent", (0, 0, 0, 0)),
                          ("opaque", (230, 225, 215, 255))):
            with self.subTest(bg=label):
                p = Project.create(self.root / f"psd_{label}.comicproj")
                self.addCleanup(p.close)
                pg = p.add_page("1.png", make_rgba_png(240, 160, bg)).id
                b = p.add_bubble(pg, [(15, 15), (120, 15), (120, 75), (15, 75)])
                p.update_bubble(replace(b, source="あ", translation="测试文本"))
                p.add_sound_effect(pg, 20, 80, 190, 65, text="BOOM", font_size=48, color="#ff2211")
                png_out = self.root / f"{label}.png"
                psd_out = self.root / f"{label}.psd"
                export_page(p, pg, png_out)
                export_page(p, pg, psd_out)

                expected = rgba(QImage(str(png_out)))
                layers, recomposited = parse_and_recomposite_psd(psd_out.read_bytes())
                self.assertEqual([name for name, _ in layers], ["Artwork", "Lettering"])
                # Pure artwork layer matches original byte-for-byte
                np.testing.assert_array_equal(layers[0][1], rgba(QImage.fromData(p.image_bytes(pg))))
                alpha_err = np.abs(expected[:, :, 3].astype(int) - recomposited[:, :, 3].astype(int))
                rgb_err = np.abs(expected[:, :, :3].astype(int) - recomposited[:, :, :3].astype(int))
                self.assertEqual(int((alpha_err > 1).sum()), 0)
                self.assertLessEqual(int(rgb_err.max()), 2)

                # Also verify fallback write_psd without explicit overlay argument
                psd_fb = self.root / f"{label}_fb.psd"
                write_psd(psd_fb, QImage.fromData(p.image_bytes(pg)), QImage(str(png_out)))
                _, fb_recomp = parse_and_recomposite_psd(psd_fb.read_bytes())
                fb_alpha_err = np.abs(expected[:, :, 3].astype(int) - fb_recomp[:, :, 3].astype(int))
                self.assertEqual(int((fb_alpha_err > 1).sum()), 0)

    def test_13_epub_dynamic_bcp47_language_and_rtl_preservation(self):
        # English translation of Japanese manga -> en-US + RTL!
        p = Project.create(self.root / "en_manga.comicproj")
        self.addCleanup(p.close)
        pg = p.add_page("1.png", make_rgba_png(120, 160)).id
        b = p.add_bubble(pg, [(10, 10), (100, 10), (100, 70), (10, 70)])
        p.update_bubble(replace(b, source="こんにちは"))
        p.set_translation(p.bubbles(pg)[0], "Hello", "confirmed", "en-US")
        out = self.root / "en_manga.epub"
        export_chapter(p, out)
        with ZipFile(out) as z:
            opf = ElementTree.fromstring(z.read("book.opf"))
            ns = {"opf": "http://www.idpf.org/2007/opf", "dc": "http://purl.org/dc/elements/1.1/"}
            langs = [el.text for el in opf.findall(".//dc:language", ns)]
            self.assertEqual(langs, ["en-US"])
            spine = opf.find("opf:spine", ns)
            self.assertEqual(spine.attrib.get("page-progression-direction"), "rtl")
            self.assertIn(b'xml:lang="en-US"', z.read("p0001.xhtml"))

        # Mixed languages -> dominant first + secondary included
        b2 = p.add_bubble(pg, [(10, 80), (100, 80), (100, 140), (10, 140)])
        p.update_bubble(replace(b2, source="ありがとう"))
        p.set_translation(p.bubbles(pg)[1], "谢谢", "machine", "zh-Hans")
        out_mix = self.root / "mixed.epub"
        export_chapter(p, out_mix)
        with ZipFile(out_mix) as z:
            opf = ElementTree.fromstring(z.read("book.opf"))
            langs = [el.text for el in opf.findall(".//dc:language", ns)]
            self.assertEqual(langs, ["en-US", "zh-Hans"])

        # Untranslated Japanese raw -> ja + rtl
        p_ja = Project.create(self.root / "raw_ja.comicproj")
        self.addCleanup(p_ja.close)
        pg_ja = p_ja.add_page("1.png", make_rgba_png(120, 160)).id
        bj = p_ja.add_bubble(pg_ja, [(10, 10), (100, 10), (100, 70), (10, 70)])
        p_ja.update_bubble(replace(bj, source="おはよう"))
        out_ja = self.root / "raw_ja.epub"
        export_chapter(p_ja, out_ja)
        with ZipFile(out_ja) as z:
            opf = ElementTree.fromstring(z.read("book.opf"))
            self.assertEqual([el.text for el in opf.findall(".//dc:language", ns)], ["ja"])
            self.assertEqual(opf.find("opf:spine", ns).attrib.get("page-progression-direction"), "rtl")

    def test_extra_audit_fixes_savepoint_variant_clear_read_region_and_ink_protection(self):
        # 1. Clear-and-retranslate on adopted short variant resets variants cleanly
        p = Project.create(self.root / "audit.comicproj")
        self.addCleanup(p.close)
        pg = p.add_page("1.png", make_rgba_png(240, 160)).id
        b = p.add_bubble(pg, [(10, 10), (200, 10), (200, 80), (10, 80)])
        p.update_bubble(replace(b, source="おはよう"))
        b = p.set_translation(p.bubbles(pg)[0], "早上好啊朋友", "confirmed", "zh-Hans")
        pair = p.save_short_variant(b, "早安", manual=True, expected=p.translation_variants(b))
        short = p.adopt_variant(b, "short", expected=pair)
        p.update_bubble(replace(short, translation=""))
        cleared = p.bubbles(pg)[0]
        retranslated = p.set_translation(cleared, "Good morning", "machine", "en")
        vp = p.translation_variants(retranslated)
        self.assertEqual((vp.active, vp.full, vp.short), ("full", "Good morning", ""))

        # 2. Outer SAVEPOINT failure does NOT leak open transaction
        with self.assertRaises(RuntimeError):
            with p.transaction():
                p.add_page("temp.png", make_rgba_png(20, 20))
                raise RuntimeError("boom")
        self.assertFalse(p._connection.in_transaction)

        # 3. read_region passes reader="manga" as keyword argument
        fake_finder = Mock()
        fake_finder.detect.return_value = ([], [(np.array([[10, 10], [30, 10], [30, 30], [10, 30]], np.float32), 0.9)], None)
        fake_finder.read_group.side_effect = [("かな", True, 0.8), ("かな修正", True, 0.95)]
        fake_finder.manga_reader.return_value = object()
        res = read_region(fake_finder, np.zeros((60, 60, 3), np.uint8), [(0, 0), (50, 0), (50, 50), (0, 50)])
        self.assertEqual(res, "かな修正")
        _, kwargs = fake_finder.read_group.call_args_list[1]
        self.assertEqual(kwargs.get("reader"), "manga")
        self.assertEqual(kwargs.get("checked"), ("かな", 0.8))

        # 4. run_ink preserves existing verified generated_ink on API config error
        ink = sample_png(QImage.Format.Format_ARGB32)
        b_gen = p.set_generated_lettering(retranslated, ink, model="old-model")
        plan = plan_translation(p, "page", pg, None, "fine", "en", redo=False)
        targets = plan_ink(p, "page", pg, None, plan, redo=True)
        with patch("generative_jobs.available_languages", return_value={"en": "English"}):
            report = run_ink(
                p, targets, plan, ImageConfig("http://localhost", "m"), lambda _: None,
                generate=Mock(side_effect=ImageConfigurationError("HTTP 429")),
            )
        self.assertEqual(report["skipped"], 1)
        self.assertTrue(report["errors"])
        after = p.bubbles(pg)[0]
        self.assertEqual(after.gen_mode, "generated")
        self.assertEqual(after.generated_ink, ink)

        # 5. store_prepared_page rejects stale expected_version
        img = QImage(240, 160, QImage.Format.Format_RGB32)
        img.fill(0xFFFFFFFF)
        p.add_version(pg, make_rgba_png(240, 160))
        with self.assertRaisesRegex(ValueError, "版本"):
            store_prepared_page(p, pg, PreparedPage(img, QRect(0, 0, 240, 160), 1), expected_version=0)


if __name__ == "__main__":
    unittest.main()
