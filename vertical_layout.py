"""Vertical dialogue: columns read top to bottom, right to left, fitted to the balloon's interior.

Columns break where the text pauses, so punctuation closes a column as in lettered manga: after ，。！？…」
and the like, or before an opening bracket. Failing that they break between words (found by jieba's word
segmentation, at function words first; without jieba, guessed from particles and function words), never
before a particle that clings to its word (的 了 吗 …), and only last inside a word. The size gives up to 20 % of itself rather than break inside
a word, but only a little to move a break from between words to a pause. A column never starts with closing punctuation and never ends with an opening bracket, and a lone
character is not left in a column of its own. Columns share a flat top and the block sits at the balloon's
centre. A low, wide balloon whose columns would hold fewer than three characters is set in lines instead.

Punctuation takes its vertical form (the font's 'vert' feature, else its own mark moved or turned), dashes and
longer Latin runs lie on their side, and one or two Latin letters or digits sit across the column (縦中横).

Columns are spaced by the face's own ideograph ink, as in the originals, so a slim face is not set
farther apart than a full one.

The balloon is worked on turned a quarter: (x, y) → (y, -x). There, columns are lines read left to right,
the first one at the top, and the horizontal fitter's interior gives each column its free run.
"""

import logging
import warnings
from dataclasses import dataclass, field
from math import ceil, floor, hypot
import re

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QFont, QPainterPath, QRawFont, QTextLayout, QTextOption, QTransform

from lettering_fonts import face_fill

try:                                    # word segmentation, for breaking columns between words
    with warnings.catch_warnings():     # jieba 0.42 still writes regexes with bare backslashes
        warnings.simplefilter("ignore", SyntaxWarning)
        import jieba
    jieba.setLogLevel(logging.WARNING)
except ImportError:                     # without it, words are guessed from the tables below
    jieba = None
# Set phrases jieba's dictionary splits (晚上 / 好); added on first use, which loads the dictionary.
PHRASES = ("早上好", "中午好", "下午好", "晚上好", "大家好", "晚安啦")
_phrases_added = False


def _cut(text: str) -> list[str]:
    global _phrases_added
    if not _phrases_added:
        for phrase in PHRASES:
            jieba.add_word(phrase)
        _phrases_added = True
    return list(jieba.cut(text))
from shape_layout import _Interior

PITCH = 1.55                 # column spacing, in widths of the face's ideograph ink (the originals measure
                             # 1.47; Chinese, all ideographs, reads denser than kana)
LEAST_PITCH = 1.15           # but never closer than this, in em, for faces with small ideographs
SHRINK_FOR_PAUSES = 0.8      # the smallest share of the largest size tried for better breaks
MID_BREAK = 20.0             # a column ending inside a word: never, while 20% of the size would avoid it
SOFT_BREAK = 3.0             # a column ending at a function word (了 吧 … 就 也 在 …), but not at a pause
WORD_BREAK = 5.0             # a column ending between two other words
LONE = 4.0                   # a single character left in a column of its own
SHORTEST_COLUMNS = 3.0       # columns shorter than this on average (in characters): set lines instead
SHRINKING = 80.0             # what giving up the whole size would cost: a break inside a word outweighs
                             # 20% of the size, one between words (not at a pause) under 4%

CLOSING = set("，。、．,.：；:;！？!?）)」』》〉】〕］｝”’…‥ー〜～・·％%")
OPENING = set("（(「『《〈【〔［｛“‘")
PAUSE = set("，。、．,.：；:;！？!?）)」』》〉】〕］｝”’…‥～〜—―")
SPACES = set(" 　\t")
DASHES = set("—―─–")
# Vertical typesetting writes quotation marks as corner brackets.
QUOTES = {"“": "「", "”": "」", "‘": "『", "’": "』"}
# Faces without vertical forms ('vert'): their own marks are moved instead of borrowing another face's.
# Commas and stops go to the top right of their square; brackets, ellipses and colons turn a quarter.
SHIFTED = set("，、。．,.")
TURNED = set("：；（）「」『』《》〈〉【】〔〕［］｛｝…‥～〜－:;()[]{}")
LATIN = re.compile(r"[!-~]+")
# Without a dictionary, the seams between words are guessed from the words that end or begin phrases:
# a column may end after a particle (的了吗呢…) or before an adverb, conjunction or preposition (就也都还在跟把被…),
# unless the two characters make a common word together (现在, 于是, 然而…).
SOFT_AFTER = set("的了着吗呢吧啊呀嘛哦啦么是")
CLINGING = set("的了着过吗呢吧啊呀嘛哦啦么们地得")   # cling to the word before: never start a column
LEANING = set("在跟把被让给从向往对和与很太更最又不没就也都还才再只将比于")  # as words of their own, lean on
                                                    # the word after: never end a column
TRAILING = set("时后前里上中下内外间") | {"先生", "小姐", "女士", "君", "酱", "桑", "大人"}
                                                    # close the phrase or name before: never start a column
SOFT_BEFORE = set("就也都还才却但而和与跟把被让给在从向往再很太更最又并是不没只一说做")
JOINED = {"是": "于总老倒像算或若凡真正", "在": "现正存实自所好内外", "和": "温暖缓附柔平谐总",
          "与": "参给", "从": "服自听顺打", "向": "方意倾外内动", "往": "以来交前向", "再": "一", "更": "变",
          "并": "合吞", "给": "交供献送带递", "让": "转谦退", "把": "一", "被": "棉", "跟": "脚高",
          "还": "归偿", "都": "首京国", "才": "人天刚方", "却": "冷退忘", "但": "不", "而": "然从因进反",
          "没": "淹埋出", "只": "一两几", "太": "太", "就": "成造迁", "一": "第统唯万同单专之其另逐划初十",
          "不": "说对差恨巴", "说": "小听据传解演虽游劝胡瞎", "做": "看当叫称换装"}
_TURN = QTransform(0, -1, 1, 0, 0, 0)          # (x, y) → (y, -x)


@dataclass
class _Unit:
    text: str
    kind: str                # upright · across (縦中横) · side (lying on its side) · space
    bold: bool
    em: float = 1.0          # length along the column
    end: bool = False        # the paragraph ends here

    @property
    def closing(self):
        return self.text[0] in CLOSING

    @property
    def opening(self):
        return self.text[-1] in OPENING

    @property
    def pause(self):
        return self.kind == "space" or self.text[-1] in PAUSE


def _seam(before: _Unit, after: _Unit, between_words: bool | None = None) -> float:
    """What ending a column between these two units costs; between_words says whether word segmentation
    puts a word boundary there (None: not known, guess from the tables)."""
    if before.end or before.pause or after.opening or after.kind == "space":
        return 0.0
    if before.kind != "upright" or after.kind != "upright":
        return SOFT_BREAK                                    # beside a Latin run or a dash
    a, b = before.text[-1], after.text[0]
    if between_words is False or b in CLINGING:
        return MID_BREAK
    if a in SOFT_AFTER or (b in SOFT_BEFORE and a not in SOFT_BEFORE and a not in JOINED.get(b, "")):
        return SOFT_BREAK
    return WORD_BREAK if between_words else MID_BREAK


def _word_seams(units) -> set[int] | None:
    """The unit boundaries (j: between units j - 1 and j) that fall between words; None without jieba."""
    if jieba is None:
        return None
    starts, text = [], ""
    for unit in units:
        starts.append(len(text))
        text += unit.text
    words = _cut(text)
    seams, at = set(), 0
    for word, following in zip(words, words[1:]):
        at += len(word)
        # 在 / 认真, 在公司 / 时 or 石墨 / 先生 split a phrase as surely as a word: leave them out.
        if word not in LEANING and following not in TRAILING:
            seams.add(at)
    return {j for j in range(1, len(units)) if starts[j] in seams}


def _written(c: str) -> bool:
    return "\u3040" <= c <= "\u30ff" or "\u3400" <= c <= "\u9fff" or "\uf900" <= c <= "\ufaff"


def inside_words(text: str) -> set[int]:
    """Positions i (a break before text[i]) that would split a word, or part one from what clings to it.

    The same rules as for columns: 在 / 认真, 在公司 / 时, 石墨 / 先生 and 说 / 的 stay together. Only
    between two ideographs or kana (Qt already keeps Latin words whole), and inside one word between a
    Latin letter or digit and an ideograph (T恤, X光); empty without jieba.
    """
    if jieba is None or not text:
        return set()
    words = _cut(text)
    keep, mixed, at = set(), set(), 0
    for word, following in zip(words, [*words[1:], ""]):
        inner = range(at + 1, at + len(word))
        keep.update(inner)
        mixed.update(i for i in inner if (text[i - 1].isascii() and text[i - 1].isalnum() and _written(text[i]))
                     or (_written(text[i - 1]) and text[i].isascii() and text[i].isalnum()))
        at += len(word)
        if following and (word in LEANING or following in TRAILING or following[0] in CLINGING):
            keep.add(at)
    return mixed | {i for i in keep if 0 < i < len(text) and _written(text[i - 1]) and _written(text[i])}


@dataclass
class VerticalText:
    """Glyph outlines in page coordinates, each with the face it came from (for an even ink weight)."""
    pieces: list = field(default_factory=list)
    pixels: int = 0
    columns: int = 0
    text: list = field(default_factory=list)     # each column's text, right to left


def _units(text, emphasis):
    bold = set()
    for first, last in emphasis:
        bold.update(range(first, last))
    units, i = [], 0
    while i < len(text):
        c = text[i]
        if c == "\n":
            if units:
                units[-1].end = True
            i += 1
            continue
        if c in SPACES:
            j = i
            while j < len(text) and text[j] in SPACES:
                j += 1
            if units and not units[-1].end:
                units.append(_Unit(" ", "space", False, .5))
            i = j
            continue
        latin = LATIN.match(text, i)
        if latin:
            j = latin.end()
            kind = "across" if j - i <= 2 else "side"
        else:
            j = i + 1
            if c in "…‥" or c in DASHES:
                while j < len(text) and text[j] == c:
                    j += 1
            kind = "side" if c in DASHES else "upright"
        piece = "".join(QUOTES.get(ch, ch) for ch in text[i:j])
        units.append(_Unit(piece, kind, any(k in bold for k in range(i, j)), float(j - i) if kind != "across" else 1.0))
        i = j
    while units and units[-1].kind == "space":
        units.pop()
    if units:
        units[-1].end = True
    return units


def _side_lengths(units, font):
    """Lengths, in em, of the runs that lie on their side: their own advance."""
    probe = QFont(font)
    probe.setPixelSize(100)
    for unit in units:
        if unit.kind == "side" and unit.text[0] not in DASHES:
            probe.setBold(unit.bold or font.bold())
            unit.em = max(.5, _shape(probe, unit.text)[1] / 100)


class _Breaker:
    """Where the units may break into columns and what each break costs, worked out once per text."""

    def __init__(self, units):
        self.units = units
        n = self.n = len(units)
        self.prefix = [0.0]
        for unit in units:
            self.prefix.append(self.prefix[-1] + unit.em)
        space = [u.kind == "space" for u in units]
        self.first = [0] * (n + 1)                  # the first unit at or after i that is not a space
        k = n
        for i in range(n, -1, -1):
            if i < n and not space[i]:
                k = i
            self.first[i] = k
        self.last = [0] * (n + 1)                   # j with trailing spaces taken off
        k = 0
        for j in range(n + 1):
            if j and not space[j - 1]:
                k = j
            self.last[j] = k
        end = [u.end for u in units]
        self.starts = [i == 0 or not (units[i].closing and not end[i - 1]) for i in range(n)]
        self.ends = [True] + [j == n or not units[j - 1].opening for j in range(1, n + 1)]
        words = _word_seams(units)
        self.seam = [0.0] + [_seam(units[j - 1], units[j], None if words is None else j in words) if j < n else 0.0
                             for j in range(1, n + 1)]
        self.stop = [n] * n                         # a paragraph always ends its column
        k = n
        for i in range(n - 1, -1, -1):
            if end[i]:
                k = i + 1
            self.stop[i] = k
        self.end = end
        self._solved = {}

    def solve(self, caps, feasible=False):
        """Columns of these lengths (em): (cost, [(first, end) per column]) or None."""
        key = (tuple(round(c, 2) for c in caps), feasible)
        if key not in self._solved:
            self._solved[key] = self._solve(caps, feasible)
        return self._solved[key]

    def _solve(self, caps, feasible):
        n, units, prefix, first, last = self.n, self.units, self.prefix, self.first, self.last
        best = {0: 0.0}
        layers = []
        for cap in caps:
            reached = {}
            limit = cap + 1e-6
            for i, cost in best.items():
                if i == n or not self.starts[i]:
                    continue
                head = first[i]
                whole_start = i == 0 or self.end[i - 1]
                for j in range(i + 1, self.stop[i] + 1):
                    tail = last[j]
                    if tail > head and prefix[tail] - prefix[head] > limit:
                        break
                    if not self.ends[j]:
                        continue                            # no opening bracket at the foot
                    step = cost + self.seam[j] + .01        # fewer columns, all else equal
                    if tail - head == 1 and units[head].em <= 1 and n > 3 and not (whole_start and self.end[j - 1]):
                        step += LONE                        # a lone character in a column of its own
                    if j not in reached or step < reached[j][0]:
                        reached[j] = (step, i)
            if not reached:
                break
            layers.append(reached)
            if n in reached and (feasible or len(reached) == 1):
                break
            best = {j: c for j, (c, _i) in reached.items()}
        finish = [(layer[n][0], k) for k, layer in enumerate(layers) if n in layer]
        if not finish:
            return None
        cost, k = min(finish)
        spans, j = [], n
        for k in range(k, -1, -1):
            i = layers[k][j][1]
            spans.append((i, j))
            j = i
        return cost, spans[::-1]


_shapes: dict = {}


def _shape(font, text):
    """(runs, advance, baseline) of text set on one line in font: runs are (raw font, glyphs, positions)."""
    key = (font.key(), font.pixelSize(), font.bold(), font.featureValue(QFont.Tag("vert")), text)
    if key not in _shapes:
        layout = QTextLayout(text, font)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.NoWrap)
        layout.setTextOption(option)
        layout.beginLayout()
        line = layout.createLine()
        line.setPosition(QPointF(0, 0))
        layout.endLayout()
        runs = [(run.rawFont(), run.glyphIndexes(), run.positions()) for run in layout.glyphRuns()]
        _shapes[key] = runs, line.naturalTextWidth(), line.ascent()
        if len(_shapes) > 20000:
            _shapes.clear()
    return _shapes[key]


_centres: dict = {}


def _em_centre(raw: QRawFont) -> float:
    """How far the middle of the face's em box sits above the baseline, in pixels."""
    key = (raw.familyName(), raw.styleName(), raw.pixelSize())
    if key not in _centres:
        glyphs = raw.glyphIndexesForString("国") if raw.supportsCharacter("国") else []
        if glyphs and glyphs[0]:
            box = raw.boundingRect(glyphs[0])
            _centres[key] = -(box.top() + box.bottom()) / 2
        else:
            _centres[key] = (raw.ascent() - raw.descent()) / 2
    return _centres[key]


def _outline(runs, dx, dy):
    for raw, glyphs, positions in runs:
        path = QPainterPath()
        for glyph, position in zip(glyphs, positions):
            path.addPath(raw.pathForGlyph(glyph).translated(position))
        yield raw, path.translated(dx, dy)


def _set_unit(unit, font, size, centre_x, top, pieces):
    face = QFont(font)
    face.setPixelSize(size)
    face.setBold(unit.bold or font.bold())
    if unit.kind == "upright":
        upright = QFont(face)
        upright.setFeature(QFont.Tag("vert"), 1)
        for n, char in enumerate(unit.text):
            runs, width, ascent = _shape(upright, char)
            if not runs:
                continue
            middle = top + n * size + size / 2
            centre = _em_centre(runs[0][0])
            unchanged = char in SHIFTED | TURNED and \
                [g for _, gs, _ in runs for g in gs] == [g for _, gs, _ in _shape(face, char)[0] for g in gs]
            if unchanged and char in TURNED:
                turn = QTransform().translate(centre_x, middle).rotate(90).translate(-width / 2, centre - ascent)
                pieces.extend((raw, turn.map(path)) for raw, path in _outline(runs, 0, 0))
                continue
            placed = list(_outline(runs, centre_x - width / 2, middle + centre - ascent))
            if unchanged:                       # a comma or stop: into the top right quarter of its square
                box = QRectF()
                for _raw, path in placed:
                    box = box.united(path.boundingRect())
                dx, dy = centre_x + size / 4 - box.center().x(), middle - size / 4 - box.center().y()
                placed = [(raw, path.translated(dx, dy)) for raw, path in placed]
            pieces.extend(placed)
        return
    runs, width, ascent = _shape(face, unit.text)
    if not runs:
        return
    centre = _em_centre(runs[0][0])
    if unit.kind == "across":
        squeeze = min(1.0, .95 * size / max(1e-6, width))
        turn = QTransform().translate(centre_x - width * squeeze / 2, top + size / 2 + centre).scale(squeeze, 1)
        for raw, path in _outline(runs, 0, -ascent):
            pieces.append((raw, turn.map(path)))
    elif unit.kind == "side":
        length = unit.em * size
        turn = QTransform().translate(centre_x - centre, top + (length - width) / 2).rotate(90)
        for raw, path in _outline(runs, 0, -ascent):
            pieces.append((raw, turn.map(path)))


def fit_vertical_text(text, font, max_pixels, path, bounds, *, emphasis=()) -> VerticalText | None:
    """Set text in columns inside the balloon, as large as it fits up to max_pixels; None if it never fits."""
    bounds = path.boundingRect().intersected(QRectF(bounds))
    turned = _TURN.map(path)
    area = _TURN.mapRect(bounds)
    if not text.strip() or bounds.isEmpty():
        return None
    interior = _Interior(turned, area)
    if interior.mean_width <= 0:
        return None
    units = _units(text, emphasis)
    if not units:
        return None
    _side_lengths(units, font)
    total = sum(u.em for u in units if u.kind != "space")
    breaker = _Breaker(units)
    spacing = max(LEAST_PITCH, PITCH * face_fill(font))
    centre = interior.center
    top, bottom = area.top() + interior.padding, area.bottom() - interior.padding

    def attempt(size, feasible=False):
        pitch = size * spacing
        count = max(1, ceil(total * size / interior.mean_width))
        desired = centre.y() - count * pitch / 2
        starts = {round(min(bottom, max(top, desired + off * pitch / 2)), 2) for off in range(-2, 3)}
        starts.update(round(top + (bottom - top - pitch) * i / 6, 2) for i in range(7))
        best = None
        for first in sorted(starts, key=lambda s: abs(s - desired)):
            slots, previous = [], None
            while True:
                band = first + len(slots) * pitch + (pitch - size) / 2
                if band + size > bottom + 1e-6:
                    break
                slot = interior.line_slot(band, size, previous)
                if slot is None or slot[1] - slot[0] < min(2 * size, .3 * interior.mean_width):
                    break
                slots.append(slot)
                previous = slot
            if not slots:
                continue
            highest = min(a for a, _ in slots)
            tops = {highest + (centre.x() - highest) * i / 6 for i in range(6)}
            tops.update(a for a, _ in slots[:4])
            for flat in tops:
                caps = [max(0.0, (b - max(flat, a)) / size) for a, b in slots]
                found = breaker.solve(caps, feasible)
                if found is None:
                    continue
                if feasible:
                    return found
                cost, spans = found
                heads = [max(flat, slots[k][0]) for k in range(len(spans))]
                feet = [heads[k] + sum(u.em for u in units[i:j] if u.kind != "space") * size
                        for k, (i, j) in enumerate(spans)]
                distance = hypot((min(heads) + max(feet)) / 2 - centre.x(),
                                 first + len(spans) * pitch / 2 - centre.y())
                score = (round(cost, 2), distance)
                if best is None or score < best[0]:
                    best = score, first, heads, spans
        return best

    low, high = 1, min(max_pixels, ceil(area.height()))
    largest = None
    while low <= high:
        size = (low + high) // 2
        if attempt(size, feasible=True):
            largest = size
            low = size + 1
        else:
            high = size - 1
    if largest is None:
        return None
    # A little size may go so that columns end between words rather than inside one (up to 20%), and a
    # very little so that they end at the text's own pauses rather than between words.
    chosen = None
    for size in range(largest, max(1, floor(largest * SHRINK_FOR_PAUSES)) - 1, -1):
        found = attempt(size)
        if found is None:
            continue
        penalty = floor(found[0][0]) + SHRINKING * (1 - size / largest)
        if chosen is None or penalty < chosen[0] - 1e-6:
            chosen = penalty, size, found
        if floor(found[0][0]) == 0:
            break                                           # every column ends at a pause
    _cost, size, (_score, first, heads, spans) = chosen
    if len(spans) > 1 and total / len(spans) < SHORTEST_COLUMNS:
        return None                         # a low, wide balloon: stubby columns read worse than lines
    pitch = size * spacing
    pieces = []
    texts = ["".join(u.text for u in units[i:j] if u.kind != "space") for i, j in spans]
    for k, (i, j) in enumerate(spans):
        centre_x = -(first + k * pitch + pitch / 2)
        y = heads[k]
        while i < j and units[i].kind == "space":
            i += 1
        for unit in units[i:j]:
            if unit.kind != "space":
                _set_unit(unit, font, size, centre_x, y, pieces)
            y += unit.em * size
    return VerticalText(pieces, size, len(spans), texts)
