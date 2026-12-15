"""Comic page editing in original image coordinates, shared with the PNG exporter."""

from dataclasses import dataclass, replace
from math import ceil, hypot, isfinite

from PySide6.QtCore import QElapsedTimer, QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF,
    QTextOption, QTransform,
)
from PySide6.QtWidgets import QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QToolTip

from lettering_fonts import qt_family, register_fonts, size_adjust
from lettering_ink import draw_lettering
from shape_layout import fit_shape_text, lettering_paragraphs, paragraph_layout, set_line_width, word_ends
from vertical_layout import fit_vertical_text
from storage import Bubble
from generated_pixels import erase_marked_ink, extracted_ink, fit_ink, from_rgba, rgba, strict_mask
import cv2
import numpy as np


def _outline(points):
    path = QPainterPath()
    if len(points) >= 3 and all(isfinite(x) and isfinite(y) for x, y in points):
        path.addPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
        path.closeSubpath()
    return path


def _area(points):
    return abs(sum(x * points[(i + 1) % len(points)][1] - y * points[(i + 1) % len(points)][0]
                   for i, (x, y) in enumerate(points))) / 2


# How far each dialogue region has come, from the most urgent: every region is tinted by its state
# so that what still needs a look shows at a glance.
STATUS_ORDER = ("doubt", "overflow", "check", "todo", "machine", "done")
STATUS_LABELS = {"doubt": "原文疑点", "overflow": "排不下", "check": "原文待核对", "todo": "待翻译",
                 "machine": "机器草稿", "done": "已定稿"}
STATUS_HINTS = {"doubt": "翻译时模型认为原文可能认错了，请对照图片确认。",
                "overflow": "译文没能完整排进气泡，可缩短译文或扩大排版区。",
                "check": "原文由程序自动识别，尚未核对或翻译。",
                "todo": "已有原文，还没有译文。",
                "machine": "模型译出的草稿，可校对后确认。",
                "done": "人工编辑或已确认的译文。"}
STATUS_COLORS = {
    "day": {"doubt": "#E5484D", "overflow": "#C026D3", "check": "#E8930C", "todo": "#3B82F6",
            "machine": "#0E9F9A", "done": "#16A34A"},
    "night": {"doubt": "#FF6B6B", "overflow": "#E879F9", "check": "#FBBF24", "todo": "#60A5FA",
              "machine": "#2DD4BF", "done": "#4ADE80"},
}


# Fill strength: what needs attention stands out, finished lettering stays readable.
STATUS_ALPHA = {"doubt": 72, "overflow": 72, "check": 60, "todo": 50, "machine": 26, "done": 12}


def region_status(bubble: Bubble, doubt: bool = False, fit=None) -> str:
    if doubt:
        return "doubt"
    if bubble.translation.strip():
        if fit is not None and not fit.complete:
            return "overflow"
        return "done" if bubble.translation_state in ("manual", "confirmed") else "machine"
    return "check" if bubble.source_origin == "ocr" else "todo"


def reshape_points(points, stroke, mode: str):
    """The outline with the circled stroke cut away ("cut") or added ("add"); None if unchanged.

    When a cut leaves pieces apart, the largest piece is kept.
    """
    base, other = _outline(points), _outline(stroke)
    if base.isEmpty() or other.isEmpty():
        return None
    result = base.subtracted(other) if mode == "cut" else base.united(other)
    best = None
    for polygon in result.toFillPolygons():
        pts = [(p.x(), p.y()) for p in polygon]
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts.pop()
        if len(pts) >= 3 and (best is None or _area(pts) > _area(best)):
            best = pts
    if best is None:
        return None
    simple = cv2.approxPolyDP(np.array(best, np.float32).reshape(-1, 1, 2), 0.8, True)[:, 0]
    best = [(float(x), float(y)) for x, y in simple]
    before = _area(points)
    if len(best) < 3 or _area(best) < 4 or abs(_area(best) - before) < max(4.0, before * 0.002):
        return None
    return best


def caption_path(bubble, outline=None):
    """The box a translation is lettered in beside lettering drawn on the artwork; None for a balloon.

    A layout area wholly off its region, which lettering inside the region could never use, marks the
    region as lettering on the artwork (a title, sign or print) that stays as drawn: its translation
    goes in that box instead, small and with nothing whited out.
    """
    if not bubble.layout_points:
        return None
    outline = _outline(bubble.points) if outline is None else outline
    box = _outline(bubble.layout_points)
    return None if box.isEmpty() or outline.intersects(box) else box


def _mask_paths(bubble, outline):
    room = caption_room(bubble, outline)
    if room is not None:
        erase = outline.intersected(_outline(bubble.erase_points)) if bubble.erase_points else QPainterPath()
        caption = QPainterPath()
        caption.addRect(room)
        return erase, caption
    return tuple(outline.intersected(_outline(mask)) if mask else None
                 for mask in (bubble.erase_points, bubble.layout_points))


CAPTION_EDGE = 0.14     # the white edge round a caption's glyphs, as a share of its size
CAPTION_SLACK = 0.3     # room left under a caption's last line, as a share of its size


def caption_room(bubble, outline=None) -> QRectF | None:
    """The rectangle a caption is lettered in: its box, grown to hold the whole translation at the
    caption's own size (a caption is not shrunk to fit), growing away from the lettering it translates."""
    outline = _outline(bubble.points) if outline is None else outline
    caption = caption_path(bubble, outline)
    if caption is None:
        return None
    box = caption.boundingRect()
    if not bubble.translation.strip() or box.width() < 1:
        return box
    font = QFont(qt_family(bubble.font_family))
    pixels = max(1, round(bubble.font_size * size_adjust(font)))
    _layouts, needed, _widest = _layout(bubble.translation, font, pixels, box.width(), bubble.emphasis)
    grow = needed + pixels * CAPTION_SLACK - box.height()
    if grow > 0:
        if box.center().y() < outline.boundingRect().center().y():
            box.setTop(box.top() - grow)
        else:
            box.setBottom(box.bottom() + grow)
    return box


def _with_edge(layer: QImage, radius: int) -> QImage:
    """The glyphs of layer over a white edge radius pixels wide, so they read over the drawing too."""
    edged = QImage(layer.size(), QImage.Format.Format_ARGB32_Premultiplied)
    edged.fill(Qt.GlobalColor.transparent)
    steps = sorted({(round(r * np.cos(a)), round(r * np.sin(a)))
                    for r in range(1, radius + 1) for a in np.linspace(0, 2 * np.pi, 24, endpoint=False)})
    with QPainter(edged) as painter:
        for dx, dy in steps:
            painter.drawImage(QPoint(dx, dy), layer)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(edged.rect(), Qt.GlobalColor.white)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.drawImage(QPoint(0, 0), layer)
    return edged


def _lettering_rect(path, bounds):
    """Find a rectangle wholly inside even a concave hand-drawn bubble."""
    padding = min(5.0, bounds.width() * 0.04, bounds.height() * 0.04)
    inset = bounds.adjusted(padding, padding, -padding, -padding)
    if inset.isEmpty() or path.contains(inset):
        return inset

    # Largest rectangle of interior grid cells. A thin tail does not pull the
    # lettering away from the body of the bubble.
    cells = 24
    dx, dy = inset.width() / cells, inset.height() / cells
    heights = [0] * (cells + 1)
    best = QRectF()
    largest = 0
    for row in range(cells):
        for col in range(cells):
            cell = QRectF(inset.left() + col * dx, inset.top() + row * dy, dx, dy)
            heights[col] = heights[col] + 1 if path.contains(cell) else 0
        stack = []
        for col, height in enumerate(heights):
            start = col
            while stack and stack[-1][1] > height:
                start, h = stack.pop()
                area = (col - start) * h
                if area > largest:
                    largest = area
                    best = QRectF(inset.left() + start * dx, inset.top() + (row + 1 - h) * dy,
                                  (col - start) * dx, h * dy)
            if height and (not stack or stack[-1][1] < height):
                stack.append((start, height))
    return best if not best.isEmpty() else inset


def _layout(text, font, pixels, width, emphasis=()):
    font.setPixelSize(pixels)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    option.setAlignment(Qt.AlignmentFlag.AlignHCenter)
    items = []
    height = widest = 0.0
    for paragraph, formats in lettering_paragraphs(text, emphasis):
        layout = paragraph_layout(paragraph, formats, font, option)
        blocked = word_ends(paragraph)
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            set_line_width(line, width, blocked)
            line.setPosition(QPointF(0, height))
            height += line.height()
            widest = max(widest, line.naturalTextWidth())
        layout.endLayout()
        items.append(layout)
    return items, height, widest


@dataclass(frozen=True)
class LetteringFit:
    pixels: int
    lines: int                  # lines, or columns when set vertically
    complete: bool
    columns: bool = False
    lean: float = 0.0           # degrees the lines are turned (clockwise) to follow a tilted region
    pivot: tuple[float, float] = (0.0, 0.0)


def _fit_rectangle(text, font, max_size, rect, emphasis=()):
    low, high = 1, min(max_size, max(1, ceil(rect.height())))
    selected = None
    while low <= high:
        size = (low + high) // 2
        layouts, height, width = _layout(text, font, size, rect.width(), emphasis)
        if height <= rect.height() and width <= rect.width():
            selected = layouts, height, size
            low = size + 1
        else:
            high = size - 1
    return selected


# Horizontal lines follow a region that is a tilted rectangle (a phone message, a caption set at an
# angle): the region fills at least LEAN_FILL of the smallest rectangle round it, which an oval
# balloon (about 0.79) or a jagged one never does, and leans LEAN_MIN to LEAN_MAX degrees.
LEAN_FILL = 0.88
LEAN_MIN = 4.0
LEAN_MAX = 35.0


def text_lean(bubble, path) -> float:
    """Degrees (clockwise) to turn a region's horizontal lines so they run along its tilt; 0 for none."""
    if getattr(bubble, "writing", "horizontal") == "vertical" or path.isEmpty():
        return 0.0
    polygon = np.array([(p.x(), p.y()) for p in path.toFillPolygon()], np.float32)
    if len(polygon) < 4:
        return 0.0
    area = abs(cv2.contourArea(polygon))
    (_cx, _cy), (width, height), _ = rect = cv2.minAreaRect(polygon)
    if width * height <= 0 or area < LEAN_FILL * width * height:
        return 0.0
    corners = cv2.boxPoints(rect)
    leans = []
    for a, b in ((corners[0], corners[1]), (corners[1], corners[2])):
        angle = np.degrees(np.arctan2(b[1] - a[1], b[0] - a[0]))
        angle = (angle + 90.0) % 180.0 - 90.0          # a side's direction, in (-90, 90]
        leans.append(angle)
    lean = min(leans, key=abs)                         # the side nearer level carries the lines
    return float(lean) if LEAN_MIN <= abs(lean) <= LEAN_MAX else 0.0


def _turn(pivot: QPointF, degrees: float) -> QTransform:
    return QTransform().translate(pivot.x(), pivot.y()).rotate(degrees).translate(-pivot.x(), -pivot.y())


def _plan_text(bubble, path, bounds):
    lean = text_lean(bubble, path)
    if not lean:
        return _plan_level_text(bubble, path, bounds)
    pivot = path.boundingRect().center()
    level = _turn(pivot, -lean).map(path)
    layouts, origin, fit = _plan_level_text(bubble, level, level.boundingRect())
    return layouts, origin, replace(fit, lean=lean, pivot=(pivot.x(), pivot.y()))


def _draw_planned(painter, layouts, origin, fit):
    """draw_lettering, turned with the region when its lines lean."""
    if not fit.lean:
        draw_lettering(painter, layouts, origin)
        return
    painter.save()
    try:
        painter.setTransform(_turn(QPointF(*fit.pivot), fit.lean), True)
        draw_lettering(painter, layouts, origin)
    finally:
        painter.restore()


def _plan_level_text(bubble, path, bounds):
    font = QFont(qt_family(bubble.font_family))
    font.setBold(bubble.font_bold and not bubble.emphasis)
    # A size means how large the ideographs look, whatever the face: a face that fills less of its size
    # is set larger, so it matches the original lettering measured at that size. Sizes are reported
    # back in the same terms as the size asked.
    adjust = size_adjust(font)
    largest = max(1, round(bubble.font_size * adjust))

    def asked(pixels):
        return bubble.font_size if pixels >= largest else max(1, min(bubble.font_size, round(pixels / adjust)))

    if getattr(bubble, "writing", "horizontal") == "vertical" and bubble.translation.strip():
        # Columns right to left; a balloon too low for even one column falls back to lines.
        vertical = fit_vertical_text(bubble.translation, font, largest, path, bounds, emphasis=bubble.emphasis)
        if vertical is not None:
            return vertical, QPointF(), LetteringFit(asked(vertical.pixels), vertical.columns, True, True)
    rect = _lettering_rect(path, bounds)
    if rect.isEmpty():
        return [], QPointF(), LetteringFit(0, 0, False)
    selected = _fit_rectangle(bubble.translation, font, largest, rect, bubble.emphasis)
    # The grid can miss a very narrow interior. In that case the fallback rectangle
    # gives a drawing position but cannot establish that the whole text fits.
    inside = path.contains(rect)
    complete = selected is not None and inside
    if selected:
        layouts, height, size = selected
    else:
        size = 1
        layouts, height, _ = _layout(bubble.translation, font, size, rect.width(), bubble.emphasis)
    lines = sum(layout.lineCount() for layout in layouts)
    if (not complete or size < largest) and not path.contains(bounds.adjusted(0.01, 0.01, -0.01, -0.01)):
        shaped = fit_shape_text(bubble.translation, font, largest, path, bounds,
                                baseline_pixels=size + 1 if complete else 1, emphasis=bubble.emphasis)
        if shaped:
            layouts, origin, size = shaped
            return layouts, origin, LetteringFit(asked(size), sum(layout.lineCount() for layout in layouts), True)
    origin = QPointF(rect.left(), rect.top() + max(0, (rect.height() - height) / 2))
    return layouts, origin, LetteringFit(asked(size), lines, complete)


def _text_zone(bubble, image_rect):
    outline = _outline(bubble.points)
    _, layout = _mask_paths(bubble, outline)
    zone = outline if layout is None else layout
    bounds = zone.boundingRect().toAlignedRect().intersected(image_rect)
    if bounds.isEmpty() or bounds.width() * bounds.height() > 16_777_216:
        raise ValueError("排版区无效、超出页面或过大。")
    return zone, bounds


def _local_ink(bubble, zone, bounds):
    """Transparent local glyphs in page coordinates, without any background fill."""
    layer = QImage(bounds.size(), QImage.Format.Format_ARGB32_Premultiplied)
    layer.fill(Qt.GlobalColor.transparent)
    layouts, origin, fit = _plan_text(bubble, zone, zone.boundingRect().intersected(QRectF(bounds)))
    with QPainter(layer) as painter:
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.translate(-bounds.x(), -bounds.y())
        _draw_planned(painter, layouts, origin, fit)
    return rgba(layer), fit


def lettering_reference(bubble, image_rect):
    """Make a clean layout reference. Neither original art nor original lettering is included."""
    register_fonts()
    zone, bounds = _text_zone(bubble, image_rect)
    pixels, fit = _local_ink(bubble, zone, bounds)
    allowed = strict_mask(zone, bounds)
    if not fit.complete or not pixels[:, :, 3][allowed].any():
        raise ValueError("译文无法完整排入当前气泡，请检查排版区。")
    pixels[~allowed] = 0
    paper = QImage(bounds.size(), QImage.Format.Format_RGB32)
    paper.fill(Qt.GlobalColor.white)
    with QPainter(paper) as painter:
        painter.drawImage(0, 0, from_rgba(pixels))
    return paper


def normalize_generated_ink(candidate, bubble, image_rect):
    """Return only black ink, centered at the local text scale in a safe inner rectangle."""
    zone, bounds = _text_zone(bubble, image_rect)
    reference = lettering_reference(bubble, image_rect)
    ref_pixels = rgba(reference)
    x, y, w, h = cv2.boundingRect((ref_pixels[:, :, 0] < 235).astype(np.uint8))
    target = QRect(x, y, w, h)
    safe = _lettering_rect(zone, zone.boundingRect().intersected(QRectF(bounds)))
    safe = safe.translated(-bounds.x(), -bounds.y()).adjusted(1, 1, -1, -1).toRect()
    return fit_ink(extracted_ink(candidate), strict_mask(zone, bounds), target.intersected(safe))


def _protected_overlay(bubble, path, bounds, masks, source):
    erase, layout = masks
    zone = path if layout is None else layout
    result = np.zeros((bounds.height(), bounds.width(), 4), np.uint8)
    ink_bounds = zone.boundingRect().toAlignedRect().intersected(bounds)
    fit = None
    if not ink_bounds.isEmpty():
        ink = QImage()
        if bubble.gen_mode == "generated" and bubble.generated_ink:
            ink = QImage.fromData(bubble.generated_ink, "PNG")
        if not ink.isNull() and ink.size() == ink_bounds.size():
            pixels = rgba(ink)
            pixels[:, :, :3] = 0
        else:
            pixels, fit = _local_ink(bubble, zone, ink_bounds)
        pixels[~strict_mask(zone, ink_bounds)] = 0
        if pixels[:, :, 3].any():
            if erase is not None and not erase.isEmpty():
                erase_marked_ink(result, source, bounds, strict_mask(erase, bounds))
            layer = from_rgba(result)
            with QPainter(layer) as painter:
                painter.drawImage(ink_bounds.topLeft() - bounds.topLeft(), from_rgba(pixels))
            return bounds.topLeft(), layer, fit
    return bounds.topLeft(), from_rgba(result), fit or LetteringFit(0, 0, False)


def _render_overlay(bubble, path, image_rect, masks, source=None):
    """Return a transparent, page-aligned layer. Preview and export use identical pixels."""
    if not bubble.translation.strip() or path.isEmpty():
        return None
    caption = caption_path(bubble, path)
    if caption is not None:
        edge = max(2, round(bubble.font_size * CAPTION_EDGE))
        bounds = masks[1].boundingRect().toAlignedRect().adjusted(-edge, -edge, edge, edge).intersected(image_rect)
    else:
        bounds = path.boundingRect().toAlignedRect().intersected(image_rect)
    if bounds.isEmpty():
        return None
    if bubble.gen_mode in ("generated", "local") and caption is None:
        return _protected_overlay(bubble, path, bounds, masks, source)
    layer = QImage(bounds.size(), QImage.Format.Format_ARGB32_Premultiplied)
    if layer.isNull():
        raise MemoryError("可用于绘制文字区域的内存不足。")
    layer.fill(Qt.GlobalColor.transparent)
    painter = QPainter(layer)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.translate(-bounds.left(), -bounds.top())
        erase, layout_path = (mask if mask is not None else path for mask in masks)
        if not erase.isEmpty():
            painter.setClipPath(erase)
            painter.fillRect(bounds, Qt.GlobalColor.white)
        painter.setClipPath(layout_path)
        layouts, origin, fit = _plan_text(bubble, layout_path, layout_path.boundingRect().intersected(QRectF(bounds)))
        _draw_planned(painter, layouts, origin, fit)
    finally:
        painter.end()
    if caption is not None:
        layer = _with_edge(layer, edge)
    return bounds.topLeft(), layer, fit


def _sound_effect_overlay(effects, image_rect):
    """Paint only visible glyphs in page coordinates, never a background or editor guide."""
    regions = []
    bounds = QRect()
    for effect in sorted(effects, key=lambda e: e.id):
        if not effect.visible or not effect.text.strip():
            continue
        box = QRectF(effect.x, effect.y, effect.width, effect.height)
        visible = box.toAlignedRect().intersected(image_rect)
        if not visible.isEmpty():
            regions.append((effect, box))
            bounds = bounds.united(visible)
    if not regions:
        return None
    register_fonts()
    layer = QImage(bounds.size(), QImage.Format.Format_ARGB32_Premultiplied)
    if layer.isNull():
        raise MemoryError("可用于绘制拟声词的内存不足。")
    layer.fill(Qt.GlobalColor.transparent)
    with QPainter(layer) as painter:
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.translate(-bounds.left(), -bounds.top())
        for effect, box in regions:
            font = QFont(qt_family(effect.font_family))
            plan = _fit_rectangle(effect.text, font, effect.font_size, box)
            if plan is None:
                layouts, height, _ = _layout(effect.text, font, 1, box.width())
            else:
                layouts, height, _ = plan
            origin = QPointF(box.left(), box.top() + max(0.0, (box.height() - height) / 2))
            painter.setClipRect(box)
            painter.setPen(QColor(effect.color))
            for layout in layouts:
                layout.draw(painter, origin)
    return bounds.topLeft(), layer


def render_effect_layer(size, sound_effects):
    layer = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
    if layer.isNull():
        raise MemoryError("可用于导出拟声词图层的内存不足。")
    layer.fill(Qt.GlobalColor.transparent)
    overlay = _sound_effect_overlay(sound_effects, layer.rect())
    if overlay:
        with QPainter(layer) as painter:
            painter.drawImage(*overlay)
    return layer


def _paint_page_layer(result, pos, overlay, protect):
    # Qt can round-trip partially transparent destination pixels through premultiplication
    # even when the source is clear. Keep those uncovered samples byte-exact.
    def destination():
        pixels = np.frombuffer(result.bits(), np.uint32).reshape(result.height(), result.bytesPerLine() // 4)
        return pixels[pos.y():pos.y() + overlay.height(), pos.x():pos.x() + overlay.width()]

    keep = original = None
    if protect:
        target = destination()
        translucent = (target >> 24) < 255
        if translucent.any():
            keep = translucent & (rgba(overlay)[:, :, 3] == 0)
            original = target[keep]
    with QPainter(result) as painter:
        painter.drawImage(pos, overlay)
    if original is not None:
        destination()[keep] = original


def render_page_layers(image: QImage, bubbles: list[Bubble], sound_effects=()) -> tuple[QImage, QImage]:
    """Return (composite, independent_lettering_overlay) sharing identical rendered glyphs.

    The overlay is rendered on a pure transparent canvas so layered PSD export preserves
    the untouched original artwork and composites identically over opaque, semi-transparent,
    and transparent originals without double-blending alpha.
    """
    if image.isNull():
        return QImage(image), QImage()
    overlay = QImage(image.size(), QImage.Format.Format_ARGB32_Premultiplied)
    if overlay.isNull():
        raise MemoryError("可用于绘制嵌字图层的内存不足。")
    overlay.setDevicePixelRatio(1)
    overlay.fill(Qt.GlobalColor.transparent)
    effects = _sound_effect_overlay(sound_effects, image.rect())
    if effects is None and not any(b.translation.strip() for b in bubbles):
        return QImage(image), overlay
    register_fonts()
    with QPainter(overlay) as painter:
        for bubble in bubbles:
            path = _outline(bubble.points)
            layer = _render_overlay(bubble, path, image.rect(), _mask_paths(bubble, path), image)
            if layer:
                position, bubble_layer, _ = layer
                painter.drawImage(position, bubble_layer)
        if effects:
            painter.drawImage(*effects)
    result = image.convertToFormat(QImage.Format.Format_ARGB32)
    result.setDevicePixelRatio(1)
    protect = image.hasAlphaChannel() or any(b.gen_mode in ("local", "generated") for b in bubbles)
    _paint_page_layer(result, QPoint(0, 0), overlay, protect)
    return result, overlay


def render_page(image: QImage, bubbles: list[Bubble], sound_effects=()) -> QImage:
    """Composite the dialogue first and visible sound effects above it."""
    return render_page_layers(image, bubbles, sound_effects)[0]


@dataclass
class _RegionItem:
    path: QPainterPath
    points: tuple
    masks: tuple
    signature: tuple
    overlay: QGraphicsPixmapItem | None
    fit: LetteringFit | None


class ComicCanvas(QGraphicsView):
    regionCreated = Signal(object)
    regionSelected = Signal(object)
    regionReshaped = Signal(object, object)
    drawCancelled = Signal()
    contextRequested = Signal(object, object)
    modeExitRequested = Signal()
    zoomChanged = Signal(float, bool)      # scale, fitted to the window
    regionActivated = Signal(int)          # double-clicked or Enter: edit this dialogue
    pageTurnRequested = Signal(int)        # the wheel ran past the page: +1 next, -1 previous
    TURN_NOTCH = 120                       # one wheel notch turns a page that is wholly in view
    TURN_PAST_END = 240                    # two more notches past the end of a page zoomed in
    TURN_PAUSE_MS = 140                    # least time between two turns

    def __init__(self, parent=None, *, allow_reshape=False):
        super().__init__(parent)
        register_fonts()
        self.setScene(QGraphicsScene(self))
        self._theme_colors = {
            "bg": QColor("#EAE3D9"),
            "selected": QColor("#D94312"),
            "idle": QColor("#9C8574"),
            "handle": "#D94312",
            "draw_pen": QColor("#E24A16"),
            "draw_fill": QColor(226, 74, 22, 34),
        }
        self.setBackgroundBrush(self._theme_colors["bg"])
        self.setFrameShape(self.Shape.NoFrame)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(self.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(self.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(self.DragMode.ScrollHandDrag)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._image_rect = QRect()
        self._source = QImage()
        self._regions = {}
        self._effects_item = None
        self._order = []
        self._selected = None
        self._drawing = False
        self._stroke = []
        self._press_pos = None
        self._fit = True
        self._allow_reshape = allow_reshape
        self._drag_index = None
        self._draft = []
        self._bubbles = {}
        self._doubts = set()
        self._tint = True
        self._peeking = False
        self._theme = "day"
        # "normal" selects and reshapes; "cut" keeps cutting what is circled; "delete" removes what is clicked.
        self._mode = "normal"
        self._hovered = None
        self._turn_push = 0
        self._turned = QElapsedTimer()

    def set_theme(self, mode: str):
        self._theme = "night" if mode == "night" else "day"
        if mode == "night":
            self._theme_colors = {
                "bg": QColor("#0E0A0D"),
                "selected": QColor("#3BB6EC"),
                "idle": QColor("#9E6E98"),
                "handle": "#3BB6EC",
                "draw_pen": QColor("#D61FB5"),
                "draw_fill": QColor(214, 31, 181, 42),
            }
        else:
            self._theme_colors = {
                "bg": QColor("#EAE3D9"),
                "selected": QColor("#D94312"),
                "idle": QColor("#9C8574"),
                "handle": "#D94312",
                "draw_pen": QColor("#E24A16"),
                "draw_fill": QColor(226, 74, 22, 34),
            }
        self.setBackgroundBrush(self._theme_colors["bg"])
        self.viewport().update()

    def set_page(self, image: QImage, bubbles: list[Bubble]):
        self.scene().clear()
        self._effects_item = None
        self._regions.clear()
        self._order.clear()
        self._selected = None
        self._press_pos = None
        self.set_draw_mode(False)
        self._image_rect = image.rect()
        self._source = QImage(image)
        if not image.isNull():
            pixmap = QPixmap.fromImage(image)
            pixmap.setDevicePixelRatio(1)
            base = self.scene().addPixmap(pixmap)
            base.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.setSceneRect(QRectF(image.rect()))
        self.set_bubbles(bubbles)
        self.zoom_fit()

    def set_bubbles(self, bubbles: list[Bubble]):
        self._cancel_reshape()
        self._order = [b.id for b in bubbles]
        self._bubbles = {b.id: b for b in bubbles}
        for removed in self._regions.keys() - set(self._order):
            old = self._regions.pop(removed)
            if old.overlay:
                self.scene().removeItem(old.overlay)
        if self._selected not in self._order:
            self._selected = None
        for index, bubble in enumerate(bubbles):
            points = tuple(map(tuple, bubble.points))
            signature = (points, bubble.translation, bubble.font_family, bubble.font_size, bubble.font_bold, bubble.emphasis,
                         bubble.gen_mode, bubble.generated_ink,
                         tuple(map(tuple, bubble.erase_points or ())), tuple(map(tuple, bubble.layout_points or ())))
            old = self._regions.get(bubble.id)
            if old is None or signature != old.signature:
                if old and old.overlay:
                    self.scene().removeItem(old.overlay)
                path = _outline(bubble.points)
                masks = _mask_paths(bubble, path)
                layer = _render_overlay(bubble, path, self._image_rect, masks, self._source)
                item = None
                fit = None
                if layer:
                    pos, img, fit = layer
                    item = self.scene().addPixmap(QPixmap.fromImage(img))
                    item.setPos(QPointF(pos))
                    item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
                self._regions[bubble.id] = _RegionItem(path, points, masks, signature, item, fit)
            item = self._regions[bubble.id].overlay
            if item:
                item.setZValue(index + 1)
        if self._effects_item is not None:
            self._effects_item.setZValue(len(self._order) + 1)
        self.viewport().update()

    def set_doubts(self, bubble_ids):
        """Regions whose machine-read source the translation model doubted."""
        self._doubts = set(bubble_ids)
        self.viewport().update()

    def set_tint(self, enabled: bool):
        self._tint = bool(enabled)
        self.viewport().update()

    def status(self, bubble_id) -> str | None:
        bubble = self._bubbles.get(bubble_id)
        if bubble is None:
            return None
        region = self._regions.get(bubble_id)
        return region_status(bubble, bubble_id in self._doubts, region.fit if region else None)

    def status_counts(self) -> dict[str, list[int]]:
        """Region ids by state, in reading order."""
        counts = {key: [] for key in STATUS_ORDER}
        for bubble_id in self._order:
            counts[self.status(bubble_id)].append(bubble_id)
        return counts

    def refresh_states(self, bubbles):
        """Take in edited text or translation states without redrawing the lettering."""
        self._bubbles.update({b.id: b for b in bubbles if b.id in self._regions})
        self.viewport().update()

    def reveal(self, bubble_id):
        region = self._regions.get(bubble_id)
        if region is not None:
            self.ensureVisible(region.path.boundingRect(), 40, 40)

    def status_color(self, key: str) -> QColor:
        return QColor(STATUS_COLORS[self._theme][key])

    def peek(self, on: bool):
        """Hold to see the page as drawn: the lettering preview and tints are hidden meanwhile."""
        if on == self._peeking:
            return
        self._peeking = on
        for region in self._regions.values():
            if region.overlay is not None:
                region.overlay.setVisible(not on)
        if self._effects_item is not None:
            self._effects_item.setVisible(not on)
        self.viewport().update()

    def set_sound_effects(self, effects):
        overlay = _sound_effect_overlay(effects, self._image_rect)
        if self._effects_item is not None:
            self.scene().removeItem(self._effects_item)
            self._effects_item = None
        if overlay:
            pos, image = overlay
            item = self.scene().addPixmap(QPixmap.fromImage(image))
            item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
            item.setPos(QPointF(pos))
            item.setZValue(len(self._order) + 1)
            self._effects_item = item
        self.viewport().update()

    def lettering_fit(self, bubble_id):
        region = self._regions.get(bubble_id)
        return region.fit if region else None

    def select_bubble(self, bubble_id: int | None):
        if self._selected != bubble_id:
            self._cancel_reshape()
        self._selected = bubble_id if bubble_id in self._regions else None
        self.viewport().update()

    def set_mode(self, mode: str):
        self._mode = mode if mode in ("cut", "delete") else "normal"
        self._hovered = None
        self.set_draw_mode(self._mode == "cut")
        if self._mode == "delete":
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
            self.setFocus(Qt.FocusReason.OtherFocusReason)

    @property
    def mode(self) -> str:
        return self._mode

    def region_at(self, view_pos):
        point = self.mapToScene(view_pos)
        return next((i for i in reversed(self._order) if self._regions[i].path.contains(point)), None)

    def contextMenuEvent(self, event):
        if self._drawing and self._stroke:
            return
        self.contextRequested.emit(self.region_at(event.pos()), event.globalPos())
        event.accept()

    def set_draw_mode(self, enabled: bool):
        self._cancel_reshape()
        self._drawing = bool(enabled)
        self._stroke = []
        self.setDragMode(self.DragMode.NoDrag if enabled else self.DragMode.ScrollHandDrag)
        self.viewport().setCursor(Qt.CursorShape.CrossCursor if enabled else Qt.CursorShape.OpenHandCursor)
        if enabled:
            self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.viewport().update()

    def zoom_fit(self):
        self._fit = True
        if not self._image_rect.isEmpty() and self.viewport().width() > 4 and self.viewport().height() > 4:
            pad = max(self._image_rect.width(), self._image_rect.height()) * 0.03
            self.fitInView(QRectF(self._image_rect).adjusted(-pad, -pad, pad, pad), Qt.AspectRatioMode.KeepAspectRatio)
        self.zoomChanged.emit(self.zoom_scale(), True)

    def zoom_scale(self) -> float:
        return abs(self.transform().m11()) or 1.0

    def zoom_by(self, factor: float, *, under_mouse: bool = False):
        """Zoom by factor around the mouse (wheel) or the middle of the view (buttons and keys)."""
        if self._image_rect.isEmpty():
            return
        scale = self.zoom_scale()
        minimum = min(0.02, self.viewport().width() / self._image_rect.width(),
                      self.viewport().height() / self._image_rect.height())
        target = min(20.0, max(minimum, scale * factor))
        if abs(target - scale) < 1e-9:
            return
        self._fit = False
        if not under_mouse:
            self.setTransformationAnchor(self.ViewportAnchor.AnchorViewCenter)
        self.scale(target / scale, target / scale)
        self.setTransformationAnchor(self.ViewportAnchor.AnchorUnderMouse)
        self.zoomChanged.emit(self.zoom_scale(), False)

    def zoom_to(self, scale: float):
        self.zoom_by(scale / self.zoom_scale())

    def drawBackground(self, painter, rect):
        super().drawBackground(painter, rect)
        if self._image_rect.isEmpty():
            return
        # A soft paper shadow, sized in screen pixels so it reads the same at every zoom.
        scale = abs(self.transform().m11()) or 1.0
        night = self._theme_colors["bg"].lightness() < 60
        shade = QColor(0, 0, 0, 16) if night else QColor(60, 36, 18, 4)
        page = QRectF(self._image_rect)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(shade)
        for step in range(10, 0, -1):
            grow = step * 2.0 / scale
            drop = 4.0 / scale
            painter.drawRoundedRect(page.adjusted(-grow, -grow + drop, grow, grow + drop), grow, grow)
        painter.restore()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_fit", False):
            self.zoom_fit()

    def showEvent(self, event):
        super().showEvent(event)
        if self._fit:
            self.zoom_fit()

    def wheelEvent(self, event):
        # Ctrl+wheel (or a pinch) zooms under the mouse. The plain wheel scrolls a page that is larger
        # than the view and turns the page once there is nothing left to scroll: at once while the
        # whole page is in view (leafing through a chapter), after a further push past the end of a
        # page zoomed in, so scrolling to the bottom does not run on into the next page.
        delta = event.angleDelta().y()
        if self._image_rect.isEmpty() or not delta:
            return super().wheelEvent(event)
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._turn_push = 0
            self.zoom_by(1.2 ** (delta / 120), under_mouse=True)
            event.accept()
            return
        bar = self.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() if delta < 0 else bar.value() <= bar.minimum()
        if not at_end or (self._drawing and self._stroke):
            self._turn_push = 0
            return super().wheelEvent(event)
        event.accept()
        if self._turn_push * delta < 0:
            self._turn_push = 0         # the wheel changed direction
        self._turn_push += delta
        if self._turned.isValid() and self._turned.elapsed() < self.TURN_PAUSE_MS:
            self._turn_push = 0         # the page just turned: let a fast spin or a glide settle
            return
        needed = self.TURN_NOTCH if bar.maximum() <= bar.minimum() else self.TURN_PAST_END
        if abs(self._turn_push) >= needed:
            self._turn_push = 0
            self._turned.start()
            self.pageTurnRequested.emit(1 if delta < 0 else -1)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self._drawing and self._mode == "normal":
            region_id = self.region_at(event.position().toPoint())
            if region_id is not None:
                self.regionActivated.emit(region_id)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def _point(self, event):
        p = self.mapToScene(event.position().toPoint())
        return (min(max(0.0, p.x()), float(self._image_rect.width())),
                min(max(0.0, p.y()), float(self._image_rect.height())))

    def is_busy(self) -> bool:
        """True while the user is drawing a region or dragging a vertex."""
        return self._drag_index is not None or bool(self._stroke)

    def _cancel_reshape(self):
        if self._drag_index is not None:
            self._draft = []
            self._drag_index = None
            self._press_pos = None
            self.viewport().update()

    def _vertex_at(self, pos):
        if self._allow_reshape and self._selected is not None and self._mode == "normal":
            points = self._regions[self._selected].points
            closest, distance = None, 6 ** 2
            for index, point in enumerate(points):
                delta = self.mapFromScene(QPointF(*point)) - pos
                squared = delta.x() ** 2 + delta.y() ** 2
                if squared <= distance:
                    closest, distance = index, squared
            return closest
        return None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self._drawing:
                point = self.mapToScene(event.position().toPoint())
                if QRectF(self._image_rect).contains(point):
                    self._stroke = [self._point(event)]
                event.accept()
                return
            self._press_pos = event.position().toPoint()
            self._drag_index = self._vertex_at(self._press_pos)
            if self._drag_index is not None:
                self._draft = list(self._regions[self._selected].points)
                self.setFocus(Qt.FocusReason.MouseFocusReason)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.MouseButton.NoButton and not self._drawing:
            self._hover_hint(event)
        if self._drag_index is not None:
            self._draft[self._drag_index] = self._point(event)
            self.viewport().update()
            event.accept()
            return
        if self._drawing and self._stroke:
            x, y = self._point(event)
            last_x, last_y = self._stroke[-1]
            if hypot(x - last_x, y - last_y) * self.transform().m11() >= 2:
                self._stroke.append((x, y))
                self.viewport().update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag_index is not None and event.button() == Qt.MouseButton.LeftButton:
            moved = (event.position().toPoint() - self._press_pos).manhattanLength() > 3
            self._draft[self._drag_index] = self._point(event)
            points = self._draft
            self._cancel_reshape()
            if moved and len(set(points)) >= 3 and _area(points) >= 4:
                self.regionReshaped.emit(self._selected, points)
            event.accept()
            return
        if self._drawing and event.button() == Qt.MouseButton.LeftButton:
            if self._stroke:
                points = self._stroke + [self._point(event)]
                if points[-1] == points[-2]:
                    points.pop()
                if len(points) > 1 and points[-1] == points[0]:
                    points.pop()
                area = _area(points)
                if self._mode == "cut":
                    self._stroke = []
                    self.viewport().update()
                else:
                    self.set_draw_mode(False)
                if len(points) >= 3 and area >= 4:
                    self.regionCreated.emit(points)
                else:
                    self.drawCancelled.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and self._press_pos is not None:
            pos = event.position().toPoint()
            if (pos - self._press_pos).manhattanLength() <= 4:
                point = self.mapToScene(pos)
                selected = next((i for i in reversed(self._order) if self._regions[i].path.contains(point)), None)
                self.select_bubble(selected)
                self.regionSelected.emit(selected)
            self._press_pos = None

    def _hover_hint(self, event):
        point = self.mapToScene(event.position().toPoint())
        hovered = next((i for i in reversed(self._order) if self._regions[i].path.contains(point)), None)
        if hovered != self._hovered:
            self._hovered = hovered
            if self._mode == "delete":
                self.viewport().update()
        if hovered is None or hovered not in self._bubbles:
            QToolTip.hideText()
            return
        bubble = self._bubbles[hovered]
        lines = [f"对白 {self._order.index(hovered) + 1} · {STATUS_LABELS[self.status(hovered)]}"]
        if bubble.source.strip():
            lines.append("原文：" + (bubble.source[:40] + "…" if len(bubble.source) > 40 else bubble.source))
        if bubble.translation.strip():
            text = bubble.translation
            lines.append("译文：" + (text[:40] + "…" if len(text) > 40 else text))
        QToolTip.showText(event.globalPosition().toPoint(), "\n".join(lines), self.viewport())

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.peek(False)
            event.accept()
            return
        super().keyReleaseEvent(event)

    def leaveEvent(self, event):
        if self._hovered is not None:
            self._hovered = None
            self.viewport().update()
        super().leaveEvent(event)

    def focusOutEvent(self, event):
        self.peek(False)
        super().focusOutEvent(event)

    def keyPressEvent(self, event):
        if (event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right)
                and event.modifiers() == Qt.KeyboardModifier.NoModifier):
            if not self.is_busy() and not self._image_rect.isEmpty():
                self.pageTurnRequested.emit(1 if event.key() == Qt.Key.Key_Right else -1)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Space and not self._drawing:
            if not event.isAutoRepeat():
                self.peek(True)
            event.accept()
            return
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier == Qt.KeyboardModifier.NoModifier
                and not self._drawing and self._selected is not None):
            self.regionActivated.emit(self._selected)
            event.accept()
        elif event.key() == Qt.Key.Key_Escape and self._drag_index is not None:
            self._cancel_reshape()
            event.accept()
        elif event.key() == Qt.Key.Key_Escape and self._mode != "normal":
            self._stroke = []
            self.modeExitRequested.emit()
            event.accept()
        elif event.key() == Qt.Key.Key_Escape and self._drawing:
            self.set_draw_mode(False)
            self.drawCancelled.emit()
            event.accept()
        else:
            super().keyPressEvent(event)

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self._peeking:
            painter.restore()
            return
        for bubble_id in self._order:
            region = self._regions[bubble_id]
            selected = bubble_id == self._selected
            path = _outline(self._draft) if selected and self._draft else region.path
            if not path.boundingRect().intersects(rect):
                continue
            if self._mode == "delete" and bubble_id == self._hovered:
                doomed = QColor("#E5484D")
                doomed.setAlpha(110)
                painter.fillPath(path, doomed)
                pen = QPen(QColor("#E5484D"), 3)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.drawPath(path)
                continue
            tint = self.status_color(self.status(bubble_id)) if self._tint and bubble_id in self._bubbles else None
            if tint is not None:
                fill = QColor(tint)
                fill.setAlpha(STATUS_ALPHA[self.status(bubble_id)] // (2 if selected else 1))
                painter.fillPath(path, fill)
            pen = QPen(self._theme_colors["selected"] if selected else (tint or self._theme_colors["idle"]))
            pen.setWidthF(2.5 if selected else (1.5 if tint is not None else 1))
            pen.setCosmetic(True)
            if not selected and tint is None:
                pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawPath(path)
            if selected:
                styles = (("#b45010", Qt.PenStyle.DashLine), ("#3358a1", Qt.PenStyle.DotLine))
                for mask, (color, style) in zip(region.masks, styles):
                    if mask is not None:
                        mask_pen = QPen(QColor(color), 2, style)
                        mask_pen.setCosmetic(True)
                        painter.setPen(mask_pen)
                        painter.drawPath(mask)
                if self._allow_reshape and not self._drawing:
                    points = QPolygonF([QPointF(*p) for p in self._draft or region.points])
                    for color, width in ((self._theme_colors["handle"], 6), ("#ffffff", 3)):
                        handle_pen = QPen(QColor(color), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                        handle_pen.setCosmetic(True)
                        painter.setPen(handle_pen)
                        painter.drawPoints(points)
        if self._stroke:
            pen = QPen(self._theme_colors["draw_pen"])
            pen.setCosmetic(True)
            pen.setWidth(2)
            painter.setPen(pen)
            painter.setBrush(self._theme_colors["draw_fill"])
            painter.drawPolygon(QPolygonF([QPointF(x, y) for x, y in self._stroke]))
        painter.restore()


class BubblePreviewCanvas(ComicCanvas):
    def __init__(self, bubble):
        self.focus_area = _outline(bubble.points).boundingRect()
        super().__init__()

    def zoom_fit(self):
        if self.sceneRect().isEmpty() or self.focus_area.isEmpty():
            return
        x = max(18, self.focus_area.width() * .2)
        y = max(24, self.focus_area.height() * .65)
        area = self.focus_area.adjusted(-x, -y, x, y).intersected(self.sceneRect())
        self.fitInView(area, Qt.AspectRatioMode.KeepAspectRatio)
        self.centerOn(area.center())

    def drawForeground(self, painter, rect):
        # This view shows the pixels that will be exported, without edit handles.
        pass
