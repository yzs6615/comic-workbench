"""重新找对白 replaces the regions a scan made and nobody touched since, though a real scan starts each at
the original lettering's size (not the default 24) and gives lettering drawn on the artwork a box
beside it. A size, a beside-box or a direction changed by hand still protects the region; so does
anything the older rules protected. Undoing a scan takes its untouched regions back off the page."""
from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage

from auto_dialogue import FoundDialogue
from storage import Project
from workbench_service import ChapterSession


def png(w=400, h=300) -> bytes:
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(QColor(250, 250, 250, 255))
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    assert img.save(buf, "PNG")
    return bytes(buf.data())


def box(x, y, w=40, h=60):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def balloon(x, text, glyph=31.0):
    """A line found in a balloon, its lettering glyph pixels wide (a real scan's measure)."""
    return FoundDialogue(box(x, 20), text, True, 0.9, True, glyph=glyph)


def caption(x, text):
    """Lettering drawn on the artwork: its translation goes in a box beside it, small."""
    return FoundDialogue(box(x, 150), text, False, 0.9, False, glyph=18.0, artwork=True,
                         beside=box(x + 45, 150, 30, 40), caption_size=14)


class RefindFoundTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        project = Project.create(Path(self.tmp.name) / "refind.comicproj")
        self.session = ChapterSession(project)
        self.addCleanup(self.session.close)
        self.p = project
        self.page = project.add_page("1.png", png()).id

    def scan(self, found, mode="find", replace_ids=None, label="自动找对白"):
        self.session.begin_ocr_batch(label)
        result = self.session.commit_ocr_page(self.page, 0, found, mode=mode, candidate_replace_ids=replace_ids)
        self.session.finish_ocr_batch()
        return result

    def regions(self):
        return {b.source: b for b in self.p.bubbles(self.page)}

    def test_a_scans_own_regions_stay_replaceable_at_the_size_it_gave_them(self):
        self.scan([balloon(10, "一"), caption(200, "看板")])
        found = self.regions()
        self.assertNotEqual(found["一"].font_size, 24)            # the original lettering's size
        self.assertIsNotNone(found["看板"].layout_points)         # the box beside the drawn lettering
        self.assertTrue(all(self.p.is_bubble_replaceable(b) for b in found.values()))
        plan = self.session.plan_refind()
        self.assertEqual(sorted(plan.replaceable_ids[self.page]), sorted(b.id for b in found.values()))

    def test_hand_changes_protect_a_found_region(self):
        self.scan([balloon(10, "大"), balloon(60, "横"), caption(200, "移"), balloon(110, "原")])
        r = self.regions()
        self.p.update_bubble(replace(r["大"], font_size=r["大"].font_size + 6))
        self.p.update_bubble(replace(r["横"], writing="horizontal", writing_manual=True))
        self.p.update_bubble(replace(r["移"], layout_points=box(260, 160, 30, 40)))
        r = self.regions()
        self.assertEqual({k: self.p.is_bubble_replaceable(b) for k, b in r.items()},
                         {"大": False, "横": False, "移": False, "原": True})

    def test_refind_replaces_the_untouched_and_keeps_the_edited(self):
        self.scan([balloon(10, "旧一"), balloon(120, "旧二")])
        r = self.regions()
        self.p.update_bubble(replace(r["旧二"], speaker="社长"))
        plan = self.session.plan_refind()
        self.assertEqual(plan.replaceable_ids[self.page], [r["旧一"].id])
        result = self.scan([balloon(12, "新一"), balloon(122, "新二")], mode="refind",
                           replace_ids=plan.replaceable_ids[self.page], label="重新找对白")
        self.assertEqual(result.removed_count, 1)
        self.assertEqual(sorted(self.regions()), ["新一", "旧二"])   # 新二 fell on the protected region
        # The new regions are as found too: a second re-find may replace them again.
        self.assertTrue(self.p.is_bubble_replaceable(self.regions()["新一"]))

    def test_undoing_a_scan_takes_its_regions_back_off(self):
        self.scan([balloon(10, "一"), caption(200, "看板")])
        outcome = self.session.undo()
        self.assertEqual(outcome.skipped_pages, ())
        self.assertEqual(self.p.bubbles(self.page), [])
        self.session.redo()
        self.assertEqual(sorted(self.regions()), ["一", "看板"])
        self.assertTrue(all(self.p.is_bubble_replaceable(b) for b in self.p.bubbles(self.page)))

    def test_regions_from_before_this_record_keep_the_old_rule(self):
        b = self.p.add_bubble(self.page, box(10, 20))
        self.p.update_bubble(replace(b, source="旧", source_origin="ocr"))
        self.assertTrue(self.p.is_bubble_replaceable(self.p.bubbles(self.page)[0]))
        self.p.update_bubble(replace(self.p.bubbles(self.page)[0], font_size=30))
        self.assertFalse(self.p.is_bubble_replaceable(self.p.bubbles(self.page)[0]))


if __name__ == "__main__":
    unittest.main()
