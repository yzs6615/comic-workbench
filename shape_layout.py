"""Fit horizontal Qt-shaped dialogue to the interior of a drawn balloon."""

from functools import lru_cache
from math import ceil, floor

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QTextCharFormat, QTextLayout, QTextOption

from emphasis import qt_offset


def lettering_paragraphs(text, emphasis):
    """Split the global code-point ranges into each paragraph's Qt format ranges."""
    paragraphs = []
    start = 0
    for paragraph in text.split("\n"):
        end = start + len(paragraph)
        formats = []
        for first, last in emphasis:
            left, right = max(first, start), min(last, end)
            if left < right:
                span = QTextLayout.FormatRange()
                span.start = qt_offset(paragraph, left - start)
                span.length = qt_offset(paragraph, right - start) - span.start
                style = QTextCharFormat()
                style.setFontWeight(QFont.Weight.Bold)
                span.format = style
                formats.append(span)
        paragraphs.append((paragraph, formats))
        start = end + 1
    return paragraphs


def paragraph_layout(paragraph, formats, font, option):
    layout = QTextLayout(paragraph or " ", font)
    layout.setTextOption(option)
    if formats:
        layout.setFormats(formats)
    return layout


# A line pulls its end back at most this many characters to keep a word whole; further, it breaks as Qt does.
WORD_PULL = 4


@lru_cache(maxsize=1024)
def word_ends(paragraph: str):
    """Where a line of this paragraph must not end: inside a word (jieba), before closing punctuation or
    after an opening mark. None when every break Qt picks is acceptable.

    Returns (blocked code-point positions, the code-point position of each UTF-16 offset).
    """
    from vertical_layout import OPENING, PAUSE, inside_words     # vertical_layout imports this module
    inside = inside_words(paragraph)
    if not inside:
        return None
    blocked = inside | {i for i in range(1, len(paragraph)) if paragraph[i] in PAUSE or paragraph[i - 1] in OPENING}
    points = []
    for index, c in enumerate(paragraph):
        points.extend([index] * (2 if ord(c) > 0xFFFF else 1))
    points.append(len(paragraph))
    return frozenset(blocked), tuple(points)


def set_line_width(line, width, ends):
    """line.setLineWidth, then, where Qt ended the line inside a word, end it at the last break before."""
    line.setLineWidth(width)
    if not ends:
        return
    blocked, points = ends
    start = points[line.textStart()]
    end = points[min(len(points) - 1, line.textStart() + line.textLength())]
    if end not in blocked:
        return
    for cut in range(end - 1, max(start, end - WORD_PULL - 1), -1):
        if cut not in blocked:
            line.setNumColumns(cut - start, width)        # counted in characters
            return


class _Interior:
    """Rows of entire enclosed cells. Intersecting rows gives safe line bands."""

    def __init__(self, path, bounds):
        self.bounds = bounds
        self.cols = min(64, max(1, ceil(bounds.width())))
        self.rows = min(64, max(1, ceil(bounds.height())))
        self.dx = bounds.width() / self.cols
        self.dy = bounds.height() / self.rows
        self.padding = min(5.0, bounds.width() * .04, bounds.height() * .04)
        self.masks = []
        self.bands = {}
        area = moment_x = moment_y = 0
        for row in range(self.rows):
            y = bounds.top() + row * self.dy
            mask = self._enclosed_cells(path, y, 0, self.cols)
            self.masks.append(mask)
            count = mask.bit_count()
            area += count
            moment_y += count * (y + self.dy / 2)
            for first, last in self._runs(mask):
                moment_x += (last - first) * (bounds.left() + (first + last) * self.dx / 2)
        self.center = QPointF(moment_x / area, moment_y / area) if area else bounds.center()
        self.mean_width = area * self.dx / max(1, sum(bool(mask) for mask in self.masks))

    def _enclosed_cells(self, path, y, start, end):
        box = QRectF(self.bounds.left() + start * self.dx, y, (end - start) * self.dx, self.dy)
        if path.contains(box):
            return ((1 << (end - start)) - 1) << start
        if end - start == 1 or not path.intersects(box):
            return 0
        mid = (start + end) // 2
        return self._enclosed_cells(path, y, start, mid) | self._enclosed_cells(path, y, mid, end)

    @staticmethod
    def _runs(mask):
        while mask:
            first = (mask & -mask).bit_length() - 1
            right = mask >> first
            length = (right ^ (right + 1)).bit_length() - 1
            yield first, first + length
            mask = (right >> length) << (first + length)

    def intervals(self, y, height):
        first = floor((y - self.padding - self.bounds.top()) / self.dy)
        end = ceil((y + height + self.padding - self.bounds.top()) / self.dy)
        if first < 0 or end > self.rows or end <= first:
            return ()
        key = first, end
        if key not in self.bands:
            mask = self.masks[first]
            for row in range(first + 1, end):
                mask &= self.masks[row]
                if not mask:
                    break
            runs = []
            for start, stop in self._runs(mask):
                left = self.bounds.left() + start * self.dx + self.padding
                right = self.bounds.left() + stop * self.dx - self.padding
                if right > left:
                    runs.append((left, right))
            self.bands[key] = runs
        return self.bands[key]

    def line_slot(self, y, height, previous):
        intervals = self.intervals(y, height)
        anchor = self.center.x()
        if previous is not None:
            # Overlap keeps successive lines on a continuous route across the band.
            left, right = previous
            intervals = [v for v in intervals if min(right, v[1]) > max(left, v[0])]
            anchor = (left + right) / 2
        return max(intervals, default=None,
                   key=lambda v: v[1] - v[0] - .35 * abs((v[0] + v[1]) / 2 - anchor))


def _at_top(paragraphs, font, option, interior, top, nominal_height):
    layouts = []
    y = top
    previous = None
    for paragraph, formats in paragraphs:
        layout = paragraph_layout(paragraph, formats, font, option)
        blocked = word_ends(paragraph)
        layout.beginLayout()
        try:
            while (line := layout.createLine()).isValid():
                height = nominal_height
                while True:
                    slot = interior.line_slot(y, height, previous)
                    if slot is None:
                        return None
                    left, right = slot
                    # Leave a long, skinny pointer empty even if one letter
                    # could technically fit there. Scale to narrow balloons.
                    if right - left < min(2 * height, .30 * interior.mean_width):
                        return None
                    set_line_width(line, right - left, blocked)
                    if line.naturalTextWidth() > right - left:
                        return None
                    # A mixed-script line can use a taller fallback face.
                    if line.height() <= height:
                        break
                    height = line.height()
                line.setPosition(QPointF(left, y))
                previous = slot
                y += line.height()
        finally:
            layout.endLayout()
        layouts.append(layout)
    return layouts, y


def fit_shape_text(text, font, max_pixels, path, bounds, baseline_pixels=1, *, emphasis=()):
    """Return (layouts, drawing origin, pixel size), or None for the rectangular fallback."""
    bounds = path.boundingRect().intersected(QRectF(bounds))
    low = max(1, baseline_pixels)
    high = min(max_pixels, ceil(bounds.height()))
    if not text.strip() or bounds.isEmpty() or low > high:
        return None
    interior = _Interior(path, bounds)
    if interior.mean_width <= 0:
        return None
    paragraphs = lettering_paragraphs(text, emphasis)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    option.setAlignment(Qt.AlignmentFlag.AlignHCenter)
    font = QFont(font)

    def fit(pixels):
        font.setPixelSize(pixels)
        metrics = QFontMetricsF(font)
        height = max(1, ceil(metrics.height()))
        top = bounds.top() + interior.padding
        bottom = bounds.bottom() - interior.padding - len(paragraphs) * height
        if bottom < top:
            return None
        # Seed with an estimated centered block, then sample alternate starts
        # for abrupt shelves, tapered sides and tall tails.
        line_count = sum(max(1, ceil(metrics.horizontalAdvance(p) / interior.mean_width))
                         for p, _ in paragraphs)
        desired = interior.center.y() - line_count * height / 2
        starts = {min(bottom, max(top, desired + off * height / 2)) for off in range(-2, 3)}
        starts.update(top + (bottom - top) * i / 12 for i in range(13))
        best = None
        best_distance = float("inf")
        for start in sorted(starts, key=lambda s: (abs(s - desired), s)):
            trial = _at_top(paragraphs, font, option, interior, start, height)
            if trial:
                layouts, end = trial
                distance = abs((start + end) / 2 - interior.center.y())
                if distance < best_distance:
                    best, best_distance = layouts, distance
                if distance < 0.5:
                    break
        return best

    result = None
    while low <= high:
        size = (low + high) // 2
        layouts = fit(size)
        if layouts is None:
            high = size - 1
        else:
            result = layouts, QPointF(), size
            low = size + 1
    return result
