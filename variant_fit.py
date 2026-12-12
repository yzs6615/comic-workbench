"""Measure horizontal lettering with the same geometry and fonts as the page exporter."""

from dataclasses import dataclass, replace

from PySide6.QtCore import QBuffer, QIODevice, QRect, QRectF
from PySide6.QtGui import QImageReader

from canvas import LetteringFit, _mask_paths, _outline, _plan_text
from lettering_fonts import register_fonts
from storage import _retain_emphasis


def preview_bubble(bubble, text, emphasis=None):
    ranges = _retain_emphasis(bubble.translation, text, bubble.emphasis) if emphasis is None else emphasis
    return replace(bubble, translation=text, emphasis=ranges, generated_ink=None,
                   gen_mode="local" if bubble.gen_mode else "")


def measure(bubble, image_rect):
    if not bubble.translation.strip() or (bubble.gen_mode == "generated" and bubble.generated_ink):
        return None
    register_fonts()
    outline = _outline(bubble.points)
    bounds = outline.boundingRect().toAlignedRect().intersected(image_rect)
    if outline.isEmpty() or bounds.isEmpty():
        return LetteringFit(0, 0, False)
    _, layout = _mask_paths(bubble, outline)
    path = outline if layout is None else layout
    return _plan_text(bubble, path, path.boundingRect().intersected(QRectF(bounds)))[2]


@dataclass(frozen=True)
class SizeCheck:
    page_id: int
    version_id: int
    bubble_id: int
    page_number: int
    order: int
    speaker: str
    text: str
    requested: int
    fit: LetteringFit | None

    def needs_review(self, min_px, min_percent):
        return self.fit is not None and (
            not self.fit.complete or self.fit.pixels < min_px or self.fit.pixels * 100 < self.requested * min_percent)


def scan_page(project, page_id, page_number):
    buf = QBuffer()
    buf.setData(project.image_bytes(page_id))
    buf.open(QIODevice.OpenModeFlag.ReadOnly)
    size = QImageReader(buf).size()
    if not size.isValid():
        raise ValueError(f"无法读取第 {page_number} 页尺寸。")
    rect = QRect(0, 0, size.width(), size.height())
    return [SizeCheck(page_id, b.version_id, b.id, page_number, order, b.speaker, b.translation,
                      b.font_size, measure(b, rect))
            for order, b in enumerate(project.bubbles(page_id), 1) if b.translation.strip()]


def scan_chapter(project, progress):
    rows = []
    with project.transaction():
        pages = project.pages()
        for number, page in enumerate(pages, 1):
            progress(f"检查第 {number}/{len(pages)} 页字号…")
            rows.extend(scan_page(project, page.id, number))
    return rows
