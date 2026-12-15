"""Find dialogue on a manga page offline: comic-text-detector, PaddleOCR PP-OCRv6 and manga-ocr (ONNX).

The detector finds text blocks and text lines (vertical Japanese included). Lines are grouped by
the white balloon they sit in (joined balloons are cut apart at their neck), each balloon's
outline is traced, and its lines are read with PP-OCRv6. Vertical columns are re-set as rows of
upright characters first, with furigana dropped and sideways marks (ー 〜 … 「」（）) turned back.
What the recogniser reads is then checked cell by cell: brackets are known from their shape, and
small kana (ゃ っ ぁ) from their size and place, which the recogniser itself often gets wrong.
Japanese pages are then read again block by block with manga-ocr (see manga_reader.py) when it is
installed, PP-OCRv6 standing in where manga-ocr is unsure. Everything runs on the CPU and never
touches the network.

Accuracy on 62 real pages of a vertical Japanese manga, against a hand-checked script with 21
slips and 3 misplaced boxes in it corrected against the images: 97% of dialogue found; 96% of
dialogue and 95% of narration read exactly; 1.5% of characters wrong (PP-OCRv6 alone: 87% exact,
4%). See tests/eval_auto_dialogue.py.
"""

from __future__ import annotations

import difflib
import heapq
import math
import re
import threading
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

import manga_reader


MODEL_DIR = Path(__file__).resolve().with_name("models")
DETECTOR_PATH = MODEL_DIR / "ctd" / "comictextdetector.pt.onnx"
RECOGNIZER_PATH = MODEL_DIR / "ppocr" / "PP-OCRv6_medium_rec.onnx"
CHARSET_PATH = MODEL_DIR / "ppocr" / "PP-OCRv6_medium_rec_dict.txt"

DETECT_SIZE = 1024
BLOCK_CONFIDENCE = 0.4
LINE_THRESHOLD = 0.3
LINE_SCORE = 0.55
# Joined balloons are cut where the joint is narrower than this share of the balloons' own width.
# Measured on real pages: joints 0.53–0.81, one balloon with a blank line between sentences 0.84+.
NECK_RATIO = 0.83
# Text of two joined balloons sitting 1.7 columns or more apart allows a broader joint.
NECK_RATIO_WIDE_GAP = 0.97
# Lettering this much larger on one side (a shout beside a normal line) also marks two balloons.
SIZE_APART = 1.6
# A white area leaking out of a gap in a balloon's border runs on into clothes, sky or the panel
# background. On 62 real pages, balloons with tails, spikes or a character drawn over them measured
# a solidity (area / convex hull) of 0.79 or more; leaks measured 0.36–0.75, or up to 0.81 with
# more than 5% of their area over 2 glyphs away from the text.
LEAK_SOLIDITY = 0.76
LEAK_LOOSE = 0.9
LEAK_FAR = 0.05
# Lettering written on the artwork beside a figure can sit in a white area that is almost convex
# and has no neck: the open background of the panel, running on round the figure. Over 254 balloons
# in 3 chapters, at most 9% of a balloon's area lay over 3 glyphs from its text (a caption on a
# plain panel background); such a background held 32%.
OPEN_FAR = 0.2
# A balloon cut free of a leak keeps its own inked border almost all the way round; a shape carved
# out of an open panel background would be cut everywhere.
SEAL_CUT = 0.4
# A part cut free must still hold its text; one beside the text is white artwork, not a balloon.
TEXT_COVERED = 0.85
# A balloon whose border breaks for a few pixels where it meets the plain white background of its
# panel can join that background into one white area that is still almost convex, so its shape
# shows no leak. The background then lies mostly away from the text, beyond a neck far narrower
# than any balloon: one this many glyphs wide at most (as a radius), holding at least SPILL_PART of
# the area, cut off where at least SPILL_AWAY of it lies over a glyph from the text.
SPILL_NECK = 0.3
SPILL_PART = 0.15
SPILL_AWAY = 0.5
# Hand lettering on the artwork is widely spaced, and the line head often stops a character short.
# Such a line is followed along its own column through the text mask, over gaps up to this many glyphs.
LINE_GAP = 0.7
LINE_REACH = 2.0
# A white area that leaves no more room than this (glyphs, as the radius of the widest white circle
# beyond the text) is the white rim drawn round lettering on dark artwork, not a balloon. Over 421
# balloons on 85 pages the tightest left 0.14 (a caption box at a panel edge); rims left 0.03 and 0.07.
HALO_ROOM = 0.1
# Lettering drawn at a slant gets boxes turned with it once it leans this many degrees.
SLANT_MIN = 3.0
# Leaning lettering (a phone message drawn at an angle) can come out of the line head as one box
# over several lines, overlapping the boxes of single lines. Leaning boxes this close in angle that
# overlap are one block; when one of them is too square to be a line, or two share this much of the
# smaller one, the block's lines are found again from the text mask, stood upright.
RESTACK_ANGLE = 6.0
RESTACK_SHARED = 0.25
# Plain boxes that still cover this share of the smaller one are pieces of one line of speech.
PLAIN_MERGE = 0.25
# Horizontal lettering this much larger than the dialogue, lying on the artwork of a vertical page,
# is a title, author credit or sign rather than speech, unless it ends as speech ends: on a mark
# ("誰かたおれてるぞー！") or on a drawn-out vowel in hiragana ("うままー"; a katakana word such as
# パーティー on a sign ends in ー too).
DISPLAY_SIZE = 1.4
ARTWORK_CONFIDENCE = 0.5   # lettering on the artwork read less surely than this is likely texture
SPEECH_END = re.compile(r"[！？!?…‥]$")
DRAWL_END = re.compile(r"[ー〜～]$")
HIRAGANA = re.compile(r"[\u3041-\u309f]")
# Horizontal lettering on the artwork of a vertical page without a single kana or ideograph is print:
# a T-shirt, a label, a shop sign.
WRITTEN = re.compile(r"[\u3041-\u30ff\u3400-\u9fff\uf900-\ufaff\uff66-\uff9f]")
CJK = ("　", "鿿")
SMALL_KANA = dict(zip("ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮ", "あいうえおつやゆよわアイウエオツヤユヨワ"))
BIG_KANA = {big: small for small, big in SMALL_KANA.items()}
# The recogniser often reads small kana as full size and back. A kana's size against the other kana
# of its balloon decides instead, with how far right it sits (vertical text sets small kana top
# right). Measured on real pages: small forms 0.73–0.92 of the others, full size 0.95 and up;
# small ぁ っ ゃ sit 0.04 column widths or more right of the middle, full-size kana centred.
SMALL_KANA_MAX = 0.9
FULL_KANA_MIN = 0.95
SMALL_KANA_SHIFT = 0.04
# ゃ ゅ ょ only ever follow an i-row kana (きゃ じゅ ちょ); there size alone decides.
# manga-ocr reads Japanese best, but where it is unsure of a character (probability under
# MANGA_UNSURE: a third of its slips, under 1% of what it gets right) PP-OCR's reading of the
# same spot is taken instead. Where it is lost on a whole block (mean under MANGA_LOST, or a
# quarter of a longer block unsure: two texts read as one, tilted lettering), PP-OCR's reading
# of the block.
MANGA_UNSURE = 0.6
MANGA_LOST = 0.5
MANGA_LOST_SHARE = 0.25
I_ROW = set("きしちにひみりぎじぢびぴキシチニヒミリギジヂビピテデフヴ")
SMALL_YA_MAX = 0.94
FULL_YA_MIN = 0.97


@dataclass(frozen=True)
class Cell:
    """One character of a vertical column after stack_vertical_cells has re-set it as a row."""
    x0: int                  # where the cell starts and ends in the row
    x1: int
    size: int = 0            # the glyph's larger side in page pixels; 0 when unknown (cut, or a mark)
    mark: str | None = None  # the bracket the cell holds, known from its shape
    shift: float = 0.0       # how far right of the column's middle the glyph sits, in column widths


@dataclass(frozen=True)
class FoundDialogue:
    points: list[tuple[float, float]]
    text: str
    vertical: bool
    confidence: float
    in_balloon: bool
    glyph: float = 0.0       # the original lettering's line width across the writing (page pixels); 0 unknown
    artwork: bool = False    # lettering drawn on the artwork (a title, sign or print), kept only when asked
    beside: list | None = None   # where its translation is lettered instead, beside it (see margin_notes)
    caption_size: int | None = None


# A detected line is wider than its ink (measured on real chapters: 1.37 times the widest glyph's ink across
# the column), and a CJK glyph's ink fills about 0.92 of its em. So the em of the original lettering is
# about 0.8 of the detected line width; translations are set at that size, then fitted to the balloon.
GLYPH_TO_PIXELS = 0.8


def lettering_pixels(glyph: float) -> int | None:
    """The font size, in page pixels, that matches original lettering of this detected line width."""
    if not glyph or glyph <= 0:
        return None
    return max(10, min(400, round(glyph * GLYPH_TO_PIXELS)))


def missing_models() -> list[Path]:
    return [path for path in (DETECTOR_PATH, RECOGNIZER_PATH, CHARSET_PATH) if not path.is_file()]


# ---------------------------------------------------------------- geometry helpers

def quad_slant(quad) -> float:
    """Degrees a line box leans off the page axes; rotating by it (cv2's sense) squares the box up."""
    q = np.asarray(quad, np.float32).reshape(-1, 2)
    sides = [q[1] - q[0], q[2] - q[1]]
    v = max(sides, key=lambda d: float(np.hypot(*d)))
    angle = math.degrees(math.atan2(float(v[1]), float(v[0])))
    return angle - round(angle / 90) * 90


def quad_glyph(quad) -> float:
    """The lettering size of one line box: its short side, measured along the box even when it leans."""
    q = np.asarray(quad, np.float32).reshape(-1, 2)
    a = (np.hypot(*(q[1] - q[0])) + np.hypot(*(q[3] - q[2]))) / 2
    b = (np.hypot(*(q[2] - q[1])) + np.hypot(*(q[0] - q[3]))) / 2
    return float(max(1.0, min(a, b)))


def turned(points, matrix) -> np.ndarray:
    return cv2.transform(np.asarray(points, np.float32).reshape(1, -1, 2), matrix)[0]


def upright_crop(image: np.ndarray, points, slant: float, pad: int) -> np.ndarray:
    """The part of the page round some leaning lettering, turned so the lettering stands upright."""
    points = np.asarray(points, np.float32).reshape(-1, 2)
    matrix = cv2.getRotationMatrix2D(tuple(float(v) for v in points.mean(axis=0)), slant, 1.0)
    upright = turned(points, matrix)
    x0, y0 = np.floor(upright.min(axis=0)).astype(int) - pad
    x1, y1 = np.ceil(upright.max(axis=0)).astype(int) + pad
    matrix[:, 2] -= (x0, y0)
    return cv2.warpAffine(image, matrix, (int(x1 - x0 + 1), int(y1 - y0 + 1)),
                          flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def plain_outline(quads, pad: float, size) -> list[tuple[float, float]]:
    """A box round lettering that has no balloon: square to the page, or leaning with slanted lettering."""
    points = np.concatenate([np.asarray(q, np.float32).reshape(-1, 2) for q in quads])
    slant = float(np.median([quad_slant(q) for q in quads]))
    if abs(slant) < SLANT_MIN:
        slant = 0.0
    center = tuple(float(v) for v in points.mean(axis=0))
    matrix = cv2.getRotationMatrix2D(center, slant, 1.0)
    upright = turned(points, matrix)
    x0, y0 = upright.min(axis=0) - pad
    x1, y1 = upright.max(axis=0) + pad
    corners = turned([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], cv2.invertAffineTransform(matrix))
    width, height = size
    return [(min(max(float(x), 0.0), width - 1.0), min(max(float(y), 0.0), height - 1.0)) for x, y in corners]


PAPER_LEAST = 170       # paper is at least this light
PAPER_TRIM_LEAST = 0.03 # a trim that takes less than this share of the box is not worth a new outline
PAPER_KEEP = 0.55       # nor one that leaves less than this share: the lettering is not on paper


def on_paper(gray: np.ndarray, outline, quads, glyph: float) -> list[tuple[float, float]] | None:
    """The box round lettering on paper, cut back to the paper round its lines: drawing that reaches into
    a corner of the box (a head over the edge of the balloon, the balloon's own border) left out. None
    when that changes little, or the lettering is not on paper after all."""
    pts = np.asarray(outline, np.float32)
    height, width = gray.shape
    x0, y0 = np.maximum(np.floor(pts.min(axis=0)).astype(int) - 2, 0)
    x1, y1 = np.minimum(np.ceil(pts.max(axis=0)).astype(int) + 3, (width, height))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    local = gray[y0:y1, x0:x1]
    box = np.zeros(local.shape, np.uint8)
    cv2.fillPoly(box, [np.round(pts - (x0, y0)).astype(np.int32)], 1)
    paper = float(np.percentile(local[box > 0], 90))
    if paper < PAPER_LEAST:
        return None
    # Ink, thickened so the hatching and tone of a drawing read as one dark patch.
    reach = max(1, round(glyph * 0.04))
    ink = cv2.dilate((local < paper - 60).astype(np.uint8), np.ones((2 * reach + 1, 2 * reach + 1), np.uint8))
    lines = np.zeros_like(box)
    for quad in quads:
        cv2.fillPoly(lines, [np.round(np.asarray(quad, np.float32) - (x0, y0)).astype(np.int32)], 1)
    open_paper = ((1 - ink) | lines) & box
    count, labels = cv2.connectedComponents(open_paper, connectivity=4)
    touching = np.unique(labels[(lines > 0) & (open_paper > 0)])
    kept = np.isin(labels, touching[touching > 0]).astype(np.uint8)
    # Smooth: specks of ink in the paper (marks, dots) stay inside; the outline is one piece.
    close = max(3, round(glyph * 0.3)) | 1
    kept = cv2.morphologyEx(kept, cv2.MORPH_CLOSE, np.ones((close, close), np.uint8)) & box
    contours, _ = cv2.findContours(kept, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    biggest = max(contours, key=cv2.contourArea)
    whole = float(box.sum())
    area = cv2.contourArea(biggest)
    if area > (1 - PAPER_TRIM_LEAST) * whole or area < PAPER_KEEP * whole:
        return None
    shape = cv2.approxPolyDP(biggest, 1.5, True)[:, 0]
    if len(shape) < 3:
        return None
    return [(float(x + x0), float(y + y0)) for x, y in shape]


def hug_lines(quads, pad: float, outline) -> list[tuple[float, float]] | None:
    """An outline round lettering on the artwork that follows its lines, inside its box (outline).

    Lines of unequal length boxed together leave a corner of artwork in the box (a face beside a
    short column); stepping round each line leaves it out. None when the lines do not hold together.
    """
    boxes = [plain_outline([q], pad, (1e9, 1e9)) for q in quads]
    frame = np.concatenate([np.asarray(outline, np.float32)] + [np.asarray(b, np.float32) for b in boxes])
    corner = np.floor(frame.min(axis=0)).astype(int) - 2
    size = np.ceil(frame.max(axis=0)).astype(int) - corner + 3
    lines = np.zeros((int(size[1]), int(size[0])), np.uint8)
    for b in boxes:
        cv2.fillPoly(lines, [np.round(np.asarray(b) - corner).astype(np.int32)], 1)
    # Close the gaps between neighbouring lines, across the writing only.
    sizes = [quad_glyph(q) for q in quads]
    reach = max(3, int(round(float(np.median(sizes)))))
    widths = [float(np.ptp(np.asarray(q)[:, 0])) for q in quads]
    heights = [float(np.ptp(np.asarray(q)[:, 1])) for q in quads]
    columns = np.median(heights) >= np.median(widths)
    kernel = np.ones((1, reach) if columns else (reach, 1), np.uint8)
    lines = cv2.morphologyEx(lines, cv2.MORPH_CLOSE, kernel)
    inside = np.zeros_like(lines)
    cv2.fillPoly(inside, [np.round(np.asarray(outline, np.float32) - corner).astype(np.int32)], 1)
    shape = lines & inside
    count, _ = cv2.connectedComponents(shape, connectivity=4)
    if count != 2:
        return None
    contours, _ = cv2.findContours(shape, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    piece = cv2.approxPolyDP(max(contours, key=cv2.contourArea), 1.0, True)[:, 0]
    if len(piece) < 3:
        return None
    return [(float(x + corner[0]), float(y + corner[1])) for x, y in piece]


def shared_area(a, b) -> float:
    """Area two convex outlines have in common."""
    area, _ = cv2.intersectConvexConvex(np.asarray(a, np.float32), np.asarray(b, np.float32))
    return float(area)


def _drawn(a, b, margin: int = 3):
    """Both outlines filled in on one canvas just big enough for them, and the canvas's corner."""
    pa, pb = np.asarray(a, np.float32).reshape(-1, 2), np.asarray(b, np.float32).reshape(-1, 2)
    corner = np.floor(np.minimum(pa.min(axis=0), pb.min(axis=0))).astype(int) - margin
    size = np.ceil(np.maximum(pa.max(axis=0), pb.max(axis=0))).astype(int) - corner + margin + 1
    masks = []
    for points in (pa, pb):
        mask = np.zeros((int(size[1]), int(size[0])), np.uint8)
        cv2.fillPoly(mask, [np.round(points - corner).astype(np.int32)], 1)
        masks.append(mask)
    return masks[0], masks[1], corner


def drawn_overlap(a, b) -> int:
    """Pixels two outlines (convex or not) have in common."""
    ma, mb, _ = _drawn(a, b)
    return int((ma & mb).sum())


def cut_away(a, b) -> list[tuple[float, float]] | None:
    """Outline a with what it shares with outline b cut off; None when nothing of a is left."""
    ma, mb, corner = _drawn(a, b)
    mb = cv2.dilate(mb, np.ones((5, 5), np.uint8))      # a hair's gap, so the simplified edge keeps clear
    contours, _ = cv2.findContours(ma & (1 - mb), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    piece = cv2.approxPolyDP(max(contours, key=cv2.contourArea), 1.0, True)[:, 0]
    return [(float(x + corner[0]), float(y + corner[1])) for x, y in piece] if len(piece) >= 3 else None


def polygon_box(points) -> tuple[float, float, float, float]:
    xs = [x for x, _ in points]
    ys = [y for _, y in points]
    return min(xs), min(ys), max(xs), max(ys)


def box_overlap(a, b) -> float:
    """Intersection area divided by the smaller box's area."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w * h / smaller if smaller > 0 else 0.0


def reading_order(boxes) -> list[int]:
    """Manga order: rows from the top, right to left inside a row."""
    order = sorted(range(len(boxes)), key=lambda i: boxes[i][1])
    rows: list[list[int]] = []
    for index in order:
        top, bottom = boxes[index][1], boxes[index][3]
        for row in rows:
            row_top = min(boxes[i][1] for i in row)
            row_bottom = max(boxes[i][3] for i in row)
            shared = min(bottom, row_bottom) - max(top, row_top)
            if shared > 0.35 * min(bottom - top, row_bottom - row_top):
                row.append(index)
                break
        else:
            rows.append([index])
    rows.sort(key=lambda row: min(boxes[i][1] for i in row))
    return [i for row in rows for i in sorted(row, key=lambda i: -boxes[i][2])]


def _join(parts: list[str]) -> str:
    text = ""
    for part in parts:
        if not part:
            continue
        if text and not (CJK[0] <= text[-1] <= CJK[1] or CJK[0] <= part[0] <= CJK[1]
                         or "＀" <= part[0] <= "￯"):
            text += " "
        text += part
    return text.strip()


KANA = re.compile(r"[\u3041-\u30ff]")


def tidy_text(text: str, vertical: bool) -> str:
    """Undo the recogniser's habitual slips on manga punctuation."""
    if vertical:
        # Vertical ellipses read as colons; the dots are never a colon in vertical dialogue.
        text = re.sub(r"[:：︙]", "…", text)
    text = re.sub(r"(?:[・•.·]\s*){2,}", "…", text)
    text = re.sub(r"…[・•·]|[・•·]…", "……", text)
    text = re.sub(r"(?<=…)[.。・•·,、]+", "", text)            # a dot left over after an ellipsis
    text = re.sub(r"[-_.・•·、。,'`]{2,}", "", text)            # runs of stray marks
    text = re.sub(r"\s*[\-–—―]\s*[.・•·'`_]+\s*|\s+[.・•·'`_]+\s+", "", text)   # 「— .」 between words
    # A vertical bar before a counter was the digit one (嫌な1日), not a long vowel.
    text = re.sub(r"(?<![\u30a0-\u30ffー])ー(?=[日人回年月時分個度本枚歳週点位杯匹台])", "1", text)
    text = re.sub(r"^[-_.・•·、。,'`\s]+", "", text)          # marks before the first word
    # 「一」 and 「ー」 look the same: a long vowel only ever follows kana.
    chars = list(text)
    for i, ch in enumerate(chars):
        before = chars[i - 1] if i else ""
        after = chars[i + 1] if i + 1 < len(chars) else ""
        word_inside = bool(after) and (KANA.match(after) is not None or "\u4e00" <= after <= "\u9fff")
        if ch == "ー" and not KANA.match(before) and before != "ー" and (word_inside or not before):
            chars[i] = "一"
        elif ch == "一" and before and KANA.match(before) and before not in "っッ":
            if not after or not ("\u4e00" <= after <= "\u9fff"):
                chars[i] = "ー"
    return "".join(chars).strip()


def japanese(texts: list[str]) -> bool:
    """True when kana make up a good share of the text (Chinese has next to none)."""
    joined = "".join(texts)
    kana = len(re.findall(r"[\u3041-\u3096\u30a1-\u30fa]", joined))
    han = len(re.findall(r"[\u4e00-\u9fff]", joined))
    return kana >= 2 and kana >= 0.15 * (kana + han)


def merge_readings(tokens: list[tuple[str, float]], other: str) -> str:
    """manga-ocr's characters, with PP-OCR's in the few places manga-ocr is unsure of.

    Only like-for-like swaps are made: a run of one or two characters replacing as many,
    written in kana or kanji (PP-OCR's own slips are mostly stray Latin letters and marks).
    """
    chars = [ch for ch, _ in tokens]
    probabilities = [p for _, p in tokens]
    other_chars = list(other)
    norm = lambda ch: unicodedata.normalize("NFKC", ch)
    out = []
    matcher = difflib.SequenceMatcher(None, [norm(c) for c in chars], [norm(c) for c in other_chars], autojunk=False)
    for op, i0, i1, j0, j1 in matcher.get_opcodes():
        swap = "".join(other_chars[j0:j1])
        if (op == "replace" and i1 - i0 == j1 - j0 <= 2 and min(probabilities[i0:i1]) < MANGA_UNSURE
                and re.fullmatch(r"[\u3041-\u30ff\u4e00-\u9fff々]+", swap)):
            out.append(swap)
        else:
            out.extend(chars[i0:i1])
    return "".join(out)


def meaningful(text: str) -> bool:
    """True when the text has at least one letter, kana or ideograph (not only marks)."""
    return any(ch.isalnum() for ch in text)


def _runs(filled: np.ndarray, gap: int = 1) -> list[list[int]]:
    """[start, end) runs of True, joining runs separated by fewer than gap False values."""
    runs, start = [], None
    for i, on in enumerate(filled):
        if on and start is None:
            start = i
        elif not on and start is not None:
            runs.append([start, i])
            start = None
    if start is not None:
        runs.append([start, len(filled)])
    merged = []
    for run in runs:
        if merged and run[0] - merged[-1][1] < gap:
            merged[-1][1] = run[1]
        else:
            merged.append(run)
    return merged


def _split_columns(ink: np.ndarray) -> list[tuple[int, int]]:
    """Ranges of side-by-side text columns in one detected line, right to left (usually just one)."""
    parts = _runs(ink.any(axis=0), gap=2)
    if len(parts) < 2:
        return [(0, ink.shape[1])]
    rows = _runs(ink.any(axis=1), gap=2)
    pitch = float(np.median([b - a for a, b in rows])) if rows else 0
    if ink.shape[1] < 1.4 * max(pitch, 1):
        return [(0, ink.shape[1])]
    # Each candidate column must hold two or more characters and be about a glyph wide;
    # the separate strokes of 「い」 or 「は」 fail the width test.
    best = None
    for k in range(1, len(parts)):
        left, right = (parts[0][0], parts[k - 1][1]), (parts[k][0], parts[-1][1])
        ok = True
        for a, b in (left, right):
            cells = _runs(ink[:, a:b].any(axis=1), gap=2)
            height = float(np.median([y1 - y0 for y0, y1 in cells])) if cells else 0
            if len(cells) < 2 or (b - a) < 0.6 * height:
                ok = False
        gap = parts[k][0] - parts[k - 1][1]
        if ok and (best is None or gap > best[0]):
            best = (gap, left, right)
    if best is None:
        return [(0, ink.shape[1])]
    return [best[2], best[1]]


def _trim_neighbours(ink: np.ndarray) -> tuple[int, int]:
    """Column range of the main text column.

    Drops what sits beside it inside the detected box: slivers of neighbouring columns and
    furigana (a narrow column of small kana running beside only part of the text).
    """
    runs = _runs(ink.any(axis=0), gap=1)
    if not runs:
        return 0, ink.shape[1]

    def described(run):
        a, b = run
        ys = np.nonzero(ink[:, a:b].any(axis=1))[0]
        count, _labels, stats, _ = cv2.connectedComponentsWithStats(
            np.ascontiguousarray(ink[:, a:b]).astype(np.uint8), connectivity=8)
        glyphs = [stats[i, cv2.CC_STAT_HEIGHT] for i in range(1, count) if stats[i, cv2.CC_STAT_AREA] >= 3]
        return {"run": run, "width": b - a, "mass": int(ink[:, a:b].sum()),
                "height": (ys[-1] - ys[0] + 1) if len(ys) else 0,
                "pieces": len(glyphs), "tallest": max(glyphs, default=0)}

    parts = [described(run) for run in runs]
    while len(parts) > 1:
        main = max(parts, key=lambda p: p["width"])
        total = sum(p["mass"] for p in parts)
        extent = parts[-1]["run"][1] - parts[0]["run"][0]
        for side in (0, -1):
            part = parts[side]
            if part is main:
                continue
            sliver = part["width"] < 0.2 * extent and part["mass"] < 0.12 * total
            # Furigana runs down the right of a vertical line as several small kana; a single
            # stroke of a character (the left bar of 「は」) is one tall piece.
            ruby = (side == -1 and part["width"] <= 0.45 * main["width"]
                    and part["pieces"] >= 2 and part["tallest"] <= 0.55 * main["width"]
                    and (part["height"] <= 0.7 * main["height"] or part["mass"] < 0.12 * total))
            if sliver or ruby:
                parts.pop(side)
                break
        else:
            break
    return parts[0]["run"][0], parts[-1]["run"][1]


def _sideways(cell: np.ndarray, glyph: int) -> bool:
    """True for marks that vertical text turns on their side: 「ー」「〜」 and the dots of 「…」「‥」."""
    ys, xs = np.nonzero(cell)
    if len(ys) == 0:
        return False
    height, width = ys.max() - ys.min() + 1, xs.max() - xs.min() + 1
    if height < 0.45 * glyph or width > 0.45 * glyph or height < 1.6 * width:
        return False
    count, _labels, stats, _ = cv2.connectedComponentsWithStats(cell.astype(np.uint8), connectivity=8)
    parts = [stats[i] for i in range(1, count) if stats[i, cv2.CC_STAT_AREA] >= 3]
    if len(parts) == 1:
        # A straight bar (ー) or a wave (〜): every row crosses the stroke once and as thinly.
        spans = [np.nonzero(r)[0] for r in cell[ys.min():ys.max() + 1]]
        spans = [(s[0], s[-1]) for s in spans if len(s)]
        widths = [b - a + 1 for a, b in spans]
        # The stroke's path: 〜 swings both ways, 「く」 bends once, a bar runs straight.
        centres = [(a + b) / 2 for a, b in spans]
        step = max(2.0, 0.1 * glyph)
        turns, direction, anchor = 0, 0, centres[0]
        for c in centres[1:]:
            if direction >= 0 and c < anchor - step:
                turns, direction, anchor = turns + (direction > 0), -1, c
            elif direction <= 0 and c > anchor + step:
                turns, direction, anchor = turns + (direction < 0), 1, c
            elif (direction > 0 and c > anchor) or (direction < 0 and c < anchor):
                anchor = c
        if turns >= 2:
            return True
        if turns == 1 or max(widths) > 1.8 * float(np.median(widths)) + 1:
            return False    # 「く」, or a hook such as 「し」
        # A straight stroke: 「ー」 keeps one thickness; 「！」 tapers to its dot and 「1」 has a
        # flag at the top, so both are wider near the top than lower down.
        n = len(widths)
        top = float(np.median(widths[:max(1, n // 4)]))
        lower = widths[n * 45 // 100:max(n * 45 // 100 + 1, n * 85 // 100)]
        if top >= 1.6 * min(lower):
            return False
        return width <= 0.36 * glyph
    if 2 <= len(parts) <= 4:
        # Stacked dots; 「！」 fails this because its bar is long.
        return all(p[cv2.CC_STAT_HEIGHT] <= 0.3 * glyph and p[cv2.CC_STAT_WIDTH] <= 0.35 * glyph for p in parts)
    return False


def _bracket(mask: np.ndarray, glyph: int) -> str | None:
    """The bracket a piece of a vertical column is, from its shape, or None.

    Vertical text turns brackets on their side: 「 is set as ┐, 」 as └, 『』 the same with a
    second line inside, and （） as arches. Anything else wide and flat (「一」, the top of a
    kanji split off by a gap) fails the corner or arch test.
    """
    ys, xs = np.nonzero(mask)
    if len(ys) < 4:
        return None
    m = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    h, w = m.shape
    if w < 0.55 * glyph or h > 0.6 * glyph or w < 1.5 * h or h < 3 or m.mean() > 0.6:
        return None
    rows, cols = m.mean(axis=1), m.mean(axis=0)
    band_h, band_w = max(1, round(0.35 * h)), max(1, round(0.3 * w))
    edge_h, edge_w = max(2, round(0.2 * h)), max(2, round(0.12 * w))

    def empty(region):
        return region.size == 0 or region.mean() <= 0.06

    def strokes(x0, x1):
        """How many separate strokes a vertical scan crosses, typically, between x0 and x1."""
        counts = [len(_runs(m[:, x])) for x in range(int(x0 * w), max(int(x0 * w) + 1, int(x1 * w)))]
        return float(np.median(counts)) if counts else 0

    # A corner bracket is two straight strokes meeting square: the stem fills one column from end
    # to end and the corner itself is inked. The curled end of 「こ」 or 「さ」 is rounded off.
    if (0.2 * glyph <= h <= 0.5 * glyph and rows[:band_h].max() >= 0.8 and cols[-edge_w:].max() >= 0.85
            and m[:edge_h, -edge_w:].mean() >= 0.3 and empty(m[math.ceil(0.6 * h):, :int(0.55 * w)])):
        return "『" if strokes(0.1, 0.45) >= 2 else "「"
    if (0.2 * glyph <= h <= 0.5 * glyph and rows[-band_h:].max() >= 0.8 and cols[:edge_w].max() >= 0.85
            and m[-edge_h:, :edge_w].mean() >= 0.3 and empty(m[:int(0.4 * h), math.ceil(0.45 * w):])):
        return "』" if strokes(0.55, 0.9) >= 2 else "」"
    # An arch: as wide as a character, symmetric (「へ」 peaks off centre), and a quarter of a
    # character high or more (a flat 「ー」 or 「一」 with tilted ends is under a fifth).
    if not 0.22 * glyph <= h <= 0.42 * glyph or w < 0.7 * glyph or abs(np.nonzero(m)[1].mean() - (w - 1) / 2) > 0.08 * w:
        return None
    middle, ends = slice(int(0.3 * w), math.ceil(0.7 * w)), np.r_[0:max(1, int(0.12 * w)), math.ceil(0.88 * w) - 1:w]
    top, bottom = m[:band_h], m[h - band_h:]
    if top[:, middle].any() and empty(top[:, ends]) and empty(bottom[:, middle]) and bottom[:, ends].any():
        return "（"
    if bottom[:, middle].any() and empty(bottom[:, ends]) and empty(top[:, middle]) and top[:, ends].any():
        return "）"
    return None


def _split_brackets(ink: np.ndarray, glyph: int, claimed: np.ndarray) -> list[tuple[int, int, str | None]]:
    """Ink runs of a column as (top, bottom, bracket or None), with brackets cut out on their own.

    A bracket can share rows with the character it opens or closes (the stem of ┐ runs down beside
    the next glyph): it is then taken out by its own connected strokes. Bracket pixels are marked
    in claimed, so that the character next to it is drawn without them.
    """
    pieces = []
    for top, bottom in _runs(ink.any(axis=1)):
        run = ink[top:bottom]
        mark = _bracket(run, glyph)
        if mark:
            claimed[top:bottom] |= run
            pieces.append((top, bottom, mark))
            continue
        count, labels, stats, _ = cv2.connectedComponentsWithStats(run.astype(np.uint8), connectivity=4)
        parts = [i for i in range(1, count) if stats[i, cv2.CC_STAT_AREA] >= 3]
        found = None
        if len(parts) > 1:
            first = min(parts, key=lambda i: stats[i, cv2.CC_STAT_TOP])
            last = max(parts, key=lambda i: stats[i, cv2.CC_STAT_TOP] + stats[i, cv2.CC_STAT_HEIGHT])
            for i, opening in ((first, True), (last, False)):
                y, height = stats[i, cv2.CC_STAT_TOP], stats[i, cv2.CC_STAT_HEIGHT]
                mark = _bracket(labels == i, glyph)
                if not mark or (mark in "「『（") != opening:
                    continue
                others = [j for j in parts if j != i]
                # The character must start below the bracket's bar (or end above it).
                if opening and min(stats[j, cv2.CC_STAT_TOP] for j in others) >= y + height / 2:
                    found = (i, mark, True)
                elif not opening and max(stats[j, cv2.CC_STAT_TOP] + stats[j, cv2.CC_STAT_HEIGHT]
                                         for j in others) <= y + height / 2:
                    found = (i, mark, False)
                if found:
                    break
        if not found:
            pieces.append((top, bottom, None))
            continue
        i, mark, opening = found
        own = labels == i
        claimed[top:bottom] |= own
        rest = np.nonzero((run & ~own).any(axis=1))[0]
        y0, y1 = top + stats[i, cv2.CC_STAT_TOP], top + stats[i, cv2.CC_STAT_TOP] + stats[i, cv2.CC_STAT_HEIGHT]
        bracket, glyph_part = (y0, y1, mark), (top + int(rest[0]), top + int(rest[-1]) + 1, None)
        pieces.extend([bracket, glyph_part] if opening else [glyph_part, bracket])
    return pieces


def stack_vertical(column: np.ndarray) -> np.ndarray:
    """Re-set a vertical text column as one horizontal row of upright characters."""
    return stack_vertical_cells(column)[0]


def stack_vertical_cells(column: np.ndarray) -> tuple[np.ndarray, list[Cell]]:
    """Re-set a vertical text column as one horizontal row of upright characters, and list its cells.

    The recogniser reads horizontal lines; rotating a column would lay every glyph on its side.
    Ink runs are grouped into character cells no taller than the column's glyph width, so
    multi-stroke kana such as 「こ」 stay in one cell. Marks that vertical text sets sideways
    (long vowel, wave dash, ellipsis, brackets) are turned back so they read as in horizontal text.
    Each cell records where it sits in the row, how big its glyph is and which bracket it holds,
    so that read_group can check what the recogniser makes of it.
    """
    gray = cv2.cvtColor(column, cv2.COLOR_BGR2GRAY) if column.ndim == 3 else column
    background = int(np.median(np.concatenate([gray[0], gray[-1], gray[:, 0], gray[:, -1]])))
    dark_text = background > 127
    ink = (gray < background - 60) if dark_text else (gray > background + 60)
    if not ink.any():
        return np.rot90(column), []
    left, right = _trim_neighbours(ink)
    column = column[:, left:right]
    ink = ink[:, left:right]
    parts = _split_columns(ink)
    if len(parts) > 1:
        stacked = [stack_vertical_cells(column[:, a:b]) for a, b in parts]
        height = max(r.shape[0] for r, _ in stacked)
        rows, cells, x = [], [], 0
        for row, row_cells in stacked:
            scale = height / row.shape[0]
            if scale != 1:
                row = cv2.resize(row, (round(row.shape[1] * scale), height))
            cells.extend(Cell(x + round(c.x0 * scale), x + round(c.x1 * scale), c.size, c.mark, c.shift)
                         for c in row_cells)
            rows.append(row)
            x += row.shape[1]
        return np.ascontiguousarray(np.hstack(rows)), cells
    glyph = right - left
    claimed = np.zeros_like(ink)
    runs = _split_brackets(ink, glyph, claimed)

    def extent(top, bottom):
        xs = np.nonzero(ink[top:bottom].any(axis=0))[0]
        return (xs[-1] - xs[0] + 1) if len(xs) else 0

    def middle(top, bottom):
        xs = np.nonzero(ink[top:bottom].any(axis=0))[0]
        return (xs[0] + xs[-1]) / 2 if len(xs) else 0

    cells = []
    for top, bottom, mark in runs:
        if mark or (cells and cells[-1][2]):
            cells.append([top, bottom, mark])     # a bracket is a character of its own
            continue
        if cells and bottom - cells[-1][0] <= glyph * 1.12:
            cells[-1][1] = bottom
            continue
        if cells:
            # The dot of a tall 「！」 belongs with the bar above it.
            prev_top, prev_bottom, _ = cells[-1]
            dot = (bottom - top <= 0.3 * glyph and extent(top, bottom) <= 0.35 * glyph
                   and extent(top, bottom) <= 1.6 * (bottom - top)
                   and abs(middle(top, bottom) - middle(prev_top, prev_bottom)) <= 0.15 * glyph)
            bar = prev_bottom - prev_top >= 0.5 * glyph and extent(prev_top, prev_bottom) <= 0.35 * glyph
            if dot and bar and bottom - prev_top <= glyph * 1.6:
                cells[-1][1] = bottom
                continue
        cells.append([top, bottom, None])
    # A speck above the first character is a stray mark (balloon edge, tone), not text.
    while len(cells) > 1 and not cells[0][2] and max(cells[0][1] - cells[0][0], extent(*cells[0][:2])) < 0.3 * glyph:
        cells.pop(0)
    # A run taller than two glyphs means touching characters: cut it into even cells.
    split = []
    for top, bottom, mark in cells:
        count = 1 if mark else max(1, round((bottom - top) / (glyph * 1.02)))
        step = (bottom - top) / count
        split.extend((round(top + i * step), round(top + (i + 1) * step), mark, count == 1) for i in range(count))
    pad = max(4, glyph // 6)
    size = glyph + pad * 2
    fill = (background,) * (column.shape[2] if column.ndim == 3 else 1)
    row = np.full((size, size * len(split) + size // 2, *column.shape[2:]), fill if column.ndim == 3 else background,
                  dtype=column.dtype)
    blank = fill if column.ndim == 3 else background
    found: list[Cell] = []
    x = size // 4
    for top, bottom, mark, whole in split:
        piece = column[top:bottom].copy()
        # Draw only this cell's own strokes where a bracket and a character share rows.
        others = (ink[top:bottom] & ~claimed[top:bottom]) if mark else claimed[top:bottom]
        piece[cv2.dilate(others.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0] = blank
        mask = ink[top:bottom] & ~others
        small = False
        glyph_size, shift = 0, 0.0
        if mark or _sideways(mask, glyph):
            ys = np.nonzero(mask.any(axis=1))[0]
            piece = np.ascontiguousarray(np.rot90(piece[ys[0]:ys[-1] + 1]))
        elif mask.any():
            ys, xs = np.nonzero(mask)
            glyph_size = int(max(np.ptp(ys), np.ptp(xs)) + 1) if whole else 0
            shift = ((xs.min() + xs.max()) / 2 - (glyph - 1) / 2) / glyph
            if max(np.ptp(ys), np.ptp(xs)) + 1 <= 0.72 * glyph:
                # Small kana (ゃ ュ っ) and commas sit top right in vertical text but on the
                # baseline in horizontal text, which is where the recogniser expects them.
                piece = piece[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
                small = True
        h, w = piece.shape[:2]
        if h > size or w > size:
            scale = size / max(h, w)
            piece = cv2.resize(piece, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
            h, w = piece.shape[:2]
        oy, ox = (size - h) // 2, (size - w) // 2
        if small:
            oy = size - pad - h
        row[oy:oy + h, x + ox:x + ox + w] = piece
        found.append(Cell(x, x + size, glyph_size, mark, shift))
        x += size
    return row, found


def _owners(xs: list[float], cells: list[Cell]) -> list[int]:
    """The cell each character was read from, by where along the row it was read."""
    def owner(x):
        for k, cell in enumerate(cells):
            if cell.x0 <= x < cell.x1:
                return k
        return min(range(len(cells)), key=lambda k: min(abs(x - cells[k].x0), abs(x - cells[k].x1)))
    return [owner(x) for x in xs]


def _plain_kana(ch: str) -> bool:
    return "\u3041" <= ch <= "\u30fa" and ch not in SMALL_KANA and ch not in BIG_KANA


def kana_sizes(lines: list[tuple[str, list[float], list[Cell]]]) -> list[float]:
    """For each line of a balloon, the typical size of kana lettered at its size (in page pixels).

    The median of the kana that have no small form, over the balloon's lines lettered about as
    large: one balloon can hold a shout and a muttered aside in a smaller size. 0 when unknown.
    """
    scales, pools = [], []
    for text, xs, cells in lines:
        if not cells or len(xs) != len(text):
            scales.append(0.0)
            pools.append([])
            continue
        owners = _owners(xs, cells)
        shared = Counter(owners)
        sizes = [cell.size for cell in cells if cell.size]
        scales.append(float(np.median(sizes)) if sizes else 0.0)
        pools.append([cells[k].size for ch, k in zip(text, owners)
                      if cells[k].size and shared[k] == 1 and _plain_kana(ch)])
    found = []
    for scale in scales:
        pool = [size for other, sizes in zip(scales, pools)
                if scale and other and max(scale, other) <= 1.25 * min(scale, other) for size in sizes]
        found.append(float(np.median(pool)) if len(pool) >= 2 else 0.0)
    return found


def _kana_by_size(ch: str, before: str, cell: Cell, kana: float) -> str:
    big = SMALL_KANA.get(ch, ch)
    if big not in BIG_KANA or big in "いイ":     # 「い」 is too narrow and varied to measure
        return ch
    ratio = cell.size / kana
    if big in "やゆよヤユヨ":
        if not before:
            return ch
        if before not in I_ROW:
            return big
        return BIG_KANA[big] if ratio <= SMALL_YA_MAX else big if ratio >= FULL_YA_MIN else ch
    if ratio <= SMALL_KANA_MAX and cell.shift >= SMALL_KANA_SHIFT and big not in "わワ":
        return BIG_KANA[big]
    if ratio >= FULL_KANA_MIN and cell.shift <= SMALL_KANA_SHIFT / 2:
        return big
    return ch


def fit_cells(text: str, xs: list[float], cells: list[Cell], kana: float) -> str:
    """Correct what the recogniser read from a stacked column, using what each cell is known to hold.

    xs: where each character of text was read along the row; kana: the size of kana lettered like
    this line (kana_sizes). A bracket cell reads as its bracket, whatever the recogniser made of it; a kana's
    size and place decide between や and ゃ, which the recogniser confuses.
    """
    if not cells or len(xs) != len(text):
        return text
    owners = _owners(xs, cells)
    shared = Counter(owners)
    placed, marked = [], set()
    for i, (ch, x, k) in enumerate(zip(text, xs, owners)):
        cell = cells[k]
        if cell.mark:
            if k not in marked:
                placed.append((x, cell.mark))
                marked.add(k)
            continue
        if cell.size and kana and shared[k] == 1:
            ch = _kana_by_size(ch, text[i - 1] if i else "", cell, kana)
        placed.append((x, ch))
    placed.extend(((c.x0 + c.x1) / 2, c.mark) for k, c in enumerate(cells) if c.mark and k not in marked)
    return "".join(ch for _, ch in sorted(placed, key=lambda item: item[0]))


def flood(depth: np.ndarray, seeds: np.ndarray) -> np.ndarray:
    """Grow labelled seeds through the inside of a shape, deepest pixels first (a watershed).

    depth: larger is deeper (distance from the shape's edge); seeds: >0 labels, 0 unlabelled,
    -1 outside the shape. Floods from different seeds meet where the shape is narrowest.
    """
    labels = seeds.copy()
    height, width = labels.shape
    heap: list[tuple[float, int, int, int]] = []

    def push(y, x, label):
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= ny < height and 0 <= nx < width and labels[ny, nx] == 0:
                heapq.heappush(heap, (-float(depth[ny, nx]), ny, nx, label))

    for y, x in zip(*np.nonzero(labels > 0)):
        push(y, x, int(labels[y, x]))
    while heap:
        _, y, x, label = heapq.heappop(heap)
        if labels[y, x] != 0:
            continue
        labels[y, x] = label
        push(y, x, label)
    return labels


def drop_ruby(quads, vertical: bool):
    """Leave out furigana: thin lines of small kana running right beside a full-size line."""
    if len(quads) < 2:
        return quads
    across = 0 if vertical else 1
    along = 1 - across
    sizes = [float(np.ptp(q[:, across])) for q in quads]
    body = float(np.median(sizes))
    kept = []
    for i, q in enumerate(quads):
        if sizes[i] < 0.6 * body:
            a0, a1 = float(q[:, along].min()), float(q[:, along].max())
            c0, c1 = float(q[:, across].min()), float(q[:, across].max())
            beside = any(
                sizes[j] >= 0.8 * body
                and min(a1, float(o[:, along].max())) - max(a0, float(o[:, along].min())) > 0.6 * (a1 - a0)
                and max(c0, float(o[:, across].min())) - min(c1, float(o[:, across].max())) < 0.4 * body
                for j, o in enumerate(quads) if j != i)
            if beside:
                continue
        kept.append(q)
    return kept


def line_order(quads, vertical: bool) -> list[int]:
    """Indices of a block's lines in reading order.

    Vertical text: columns right to left, and pieces of one column top to bottom.
    Horizontal text: rows top to bottom, pieces of one row left to right.
    """
    axis, along = (0, 1) if vertical else (1, 0)
    spans = [(float(q[:, axis].min()), float(q[:, axis].max())) for q in quads]
    order = sorted(range(len(quads)), key=lambda i: -(spans[i][0] + spans[i][1]) if vertical
                   else spans[i][0] + spans[i][1])
    tracks: list[list[int]] = []
    for i in order:
        a, b = spans[i]
        for track in tracks:
            ta = min(spans[j][0] for j in track)
            tb = max(spans[j][1] for j in track)
            shared = min(b, tb) - max(a, ta)
            if shared > 0.5 * min(b - a, tb - ta):
                track.append(i)
                break
        else:
            tracks.append([i])
    result = []
    for track in tracks:
        result.extend(sorted(track, key=lambda j: float(quads[j][:, along].min())))
    return result


# ---------------------------------------------------------------- the finder

class DialogueFinder:
    def __init__(self):
        missing = missing_models()
        if missing:
            names = "、".join(str(path.relative_to(MODEL_DIR.parent)) for path in missing)
            raise FileNotFoundError(f"缺少自动找对白所需的模型文件：{names}")
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.log_severity_level = 3
        providers = ["CPUExecutionProvider"]
        # OpenCV runs this detector graph several times faster than onnxruntime on CPU.
        self.detector = cv2.dnn.readNetFromONNX(str(DETECTOR_PATH))
        self.detector_outputs = self.detector.getUnconnectedOutLayersNames()
        self.recognizer = ort.InferenceSession(str(RECOGNIZER_PATH), options, providers=providers)
        chars = CHARSET_PATH.read_text(encoding="utf-8").split("\n")
        if chars and chars[-1] == "":
            chars.pop()
        if " " not in chars:
            chars.append(" ")
        self.charset = ["<blank>", *chars]
        classes = self.recognizer.get_outputs()[0].shape[-1]
        if isinstance(classes, int) and classes != len(self.charset):
            raise ValueError("识别模型与字表不匹配，请重新下载 PP-OCRv6 模型。")
        self.lock = threading.Lock()
        # Which recogniser reads a block: "auto" reads every page with PP-OCRv6 (line by line, any
        # language) and then reads Japanese pages again with manga-ocr when it is installed;
        # "ppocr" and "manga" force one of them.
        self.reader = "auto"

    # -- detection

    def detect(self, image: np.ndarray):
        """Return (blocks, lines, text mask) in image coordinates. image: BGR uint8."""
        height, width = image.shape[:2]
        ratio = min(DETECT_SIZE / height, DETECT_SIZE / width)
        new_w, new_h = round(width * ratio), round(height * ratio)
        canvas = np.zeros((DETECT_SIZE, DETECT_SIZE, 3), np.uint8)
        canvas[:new_h, :new_w] = cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_AREA)
        blob = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).transpose(2, 0, 1)[None].astype(np.float32) / 255
        with self.lock:
            self.detector.setInput(blob)
            outputs = self.detector.forward(self.detector_outputs)
        raw_blocks = next(o for o in outputs if o.ndim == 3)
        seg = next(o for o in outputs if o.ndim == 4 and o.shape[1] == 1)
        det = next(o for o in outputs if o.ndim == 4 and o.shape[1] == 2)

        blocks = []
        rows = raw_blocks[0]
        scores = rows[:, 4] * rows[:, 5:].max(axis=1)
        keep = scores > BLOCK_CONFIDENCE
        if keep.any():
            rows, scores = rows[keep], scores[keep]
            rects = [[float(x - w / 2), float(y - h / 2), float(w), float(h)] for x, y, w, h in rows[:, :4]]
            for i in np.array(cv2.dnn.NMSBoxes(rects, scores.tolist(), BLOCK_CONFIDENCE, 0.35)).flatten():
                x, y, w, h = rects[i]
                box = (max(0.0, x / ratio), max(0.0, y / ratio),
                       min(width, (x + w) / ratio), min(height, (y + h) / ratio))
                if box[2] - box[0] > 6 and box[3] - box[1] > 6:
                    blocks.append((box, float(scores[i])))

        mask = cv2.resize(seg[0, 0, :new_h, :new_w], (width, height), interpolation=cv2.INTER_LINEAR)
        prob = det[0, 0, :new_h, :new_w]
        lines = []
        binary = (prob > LINE_THRESHOLD).astype(np.uint8)
        contours, _ = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            if cv2.contourArea(contour) < 6:
                continue
            fill = np.zeros_like(binary)
            cv2.drawContours(fill, [contour], -1, 1, -1)
            score = float(prob[fill > 0].mean()) if fill.any() else 0.0
            if score < LINE_SCORE:
                continue
            (cx, cy), (w, h), angle = cv2.minAreaRect(contour)
            area, perimeter = w * h, 2 * (w + h)
            grow = area * 1.8 / perimeter if perimeter else 0
            rect = ((cx / ratio, cy / ratio), ((w + 2 * grow) / ratio, (h + 2 * grow) / ratio), angle)
            if min(rect[1]) < 6:
                continue
            quad = cv2.boxPoints(rect)
            quad[:, 0] = quad[:, 0].clip(0, width - 1)
            quad[:, 1] = quad[:, 1].clip(0, height - 1)
            lines.append((quad, score))
        return blocks, lines, mask

    # -- recognition

    @staticmethod
    def orientation(quad: np.ndarray) -> bool | None:
        """True for a vertical line, False for horizontal, None when the box is too square to tell."""
        w, h = np.ptp(quad[:, 0]), np.ptp(quad[:, 1])
        if h >= w * 1.5:
            return True
        if w >= h * 1.5:
            return False
        return None

    def _crop(self, image: np.ndarray, quad: np.ndarray,
              vertical: bool | None = None) -> tuple[np.ndarray, bool, list[Cell]]:
        slant = quad_slant(quad)
        if abs(slant) >= SLANT_MIN:
            crop = upright_crop(image, quad, slant, 0)
        else:
            x0, y0 = np.floor(quad.min(axis=0)).astype(int)
            x1, y1 = np.ceil(quad.max(axis=0)).astype(int)
            crop = image[max(0, y0):y1 + 1, max(0, x0):x1 + 1]
        if vertical is None:
            vertical = crop.shape[0] >= crop.shape[1] * 1.5
        border = np.concatenate([crop[0], crop[-1], crop[:, 0], crop[:, -1]])
        if crop.size and float(np.median(border)) < 110:
            crop = 255 - crop     # white lettering on black: the recogniser wants dark on light
        cells: list[Cell] = []
        if vertical:
            crop, cells = stack_vertical_cells(crop)
        return np.ascontiguousarray(crop), vertical, cells

    def read_lines(self, crops: list[np.ndarray]) -> list[tuple[str, float]]:
        return [(text, confidence) for text, confidence, _ in self.read_placed(crops)]

    def read_placed(self, crops: list[np.ndarray]) -> list[tuple[str, float, list[float]]]:
        """Read each crop: its text, mean confidence, and where along the crop each character was seen."""
        results: list[tuple[str, float, list[float]]] = []
        for start in range(0, len(crops), 12):
            chunk = crops[start:start + 12]
            widths = [max(16, math.ceil(48 * c.shape[1] / max(1, c.shape[0]))) for c in chunk]
            batch_w = max(320, max(widths))
            batch = np.zeros((len(chunk), 3, 48, batch_w), np.float32)
            for i, (crop, w) in enumerate(zip(chunk, widths)):
                w = min(w, batch_w)
                resized = cv2.resize(crop, (w, 48), interpolation=cv2.INTER_CUBIC).astype(np.float32)
                batch[i, :, :, :w] = (resized.transpose(2, 0, 1) / 255 - 0.5) / 0.5
            with self.lock:
                output = self.recognizer.run(None, {"x": batch})[0]
            for pred, crop, w in zip(output, chunk, widths):
                text, confidence, frames = self._decode(pred)
                # One output step covers a fixed slice of the resized input.
                to_crop = batch_w / len(pred) * crop.shape[1] / min(w, batch_w)
                results.append((text, confidence, [(frame + 0.5) * to_crop for frame in frames]))
        return results

    def _decode(self, pred: np.ndarray) -> tuple[str, float, list[float]]:
        """CTC decoding: text, mean confidence, and the mean output step of each character."""
        indices = pred.argmax(axis=1)
        confidences = pred.max(axis=1)
        chars, scores, steps = [], [], []
        previous = 0
        for step, (index, score) in enumerate(zip(indices, confidences)):
            if index != 0 and index == previous and steps:
                steps[-1].append(step)
            elif index != 0 and index < len(self.charset):
                chars.append(self.charset[index])
                scores.append(float(score))
                steps.append([step])
            previous = index
        while chars and not chars[0].strip():
            chars, scores, steps = chars[1:], scores[1:], steps[1:]
        while chars and not chars[-1].strip():
            chars, scores, steps = chars[:-1], scores[:-1], steps[:-1]
        return "".join(chars), float(np.mean(scores)) if scores else 0.0, [float(np.mean(s)) for s in steps]

    # -- balloons

    @staticmethod
    def open_areas(gray: np.ndarray, text_mask: np.ndarray, line_boxes) -> np.ndarray:
        """White areas of the page, with the lettering inside each detected line counted as white.

        Text is filled only inside the line boxes themselves: the detector's mask bleeds, and filling
        it anywhere else could bridge a balloon border and open the balloon to the whole panel.
        """
        height, width = gray.shape
        white = (gray > 200).astype(np.uint8)
        for x0, y0, x1, y1 in line_boxes:
            x0, y0 = max(0, int(x0) + 2), max(0, int(y0) + 2)
            x1, y1 = min(width, int(math.ceil(x1)) - 2), min(height, int(math.ceil(y1)) - 2)
            if x1 > x0 and y1 > y0:
                white[y0:y1, x0:x1][text_mask[y0:y1, x0:x1] > 0] = 1
        return white

    @staticmethod
    def leaks(shape: np.ndarray, box, glyph: float) -> bool:
        """Whether a white area is a balloon that has run out through a gap in its border.

        shape: 0/1 mask of the area; box: the text inside it, in the mask's coordinates.
        """
        contours, _ = cv2.findContours(shape, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return True
        outline = max(contours, key=cv2.contourArea)
        solidity = cv2.contourArea(outline) / max(1.0, cv2.contourArea(cv2.convexHull(outline)))
        if solidity >= LEAK_LOOSE:
            return False
        if solidity < LEAK_SOLIDITY:
            return True
        _ys, _xs, distance = DialogueFinder.text_distance(shape, box)
        return float((distance > 2 * glyph).mean()) > LEAK_FAR

    @staticmethod
    def open_background(shape: np.ndarray, box, glyph: float) -> bool:
        """Whether a white area, leaks and spills cut off, is still the open background of the panel."""
        _ys, _xs, distance = DialogueFinder.text_distance(shape, box)
        return float((distance > 3 * glyph).mean()) > OPEN_FAR

    @staticmethod
    def open_outline(outline, box, glyph: float) -> bool:
        """open_background for a balloon's outline on the page."""
        pts = np.asarray(outline, np.float32)
        x0, y0 = (np.floor(pts.min(axis=0)) - 2).astype(int)
        x1, y1 = (np.ceil(pts.max(axis=0)) + 3).astype(int)
        shape = np.zeros((y1 - y0, x1 - x0), np.uint8)
        cv2.fillPoly(shape, [np.round(pts - (x0, y0)).astype(np.int32)], 1)
        return DialogueFinder.open_background(shape, (box[0] - x0, box[1] - y0, box[2] - x0, box[3] - y0), glyph)

    @staticmethod
    def fill_specks(shape: np.ndarray, glyph: float) -> np.ndarray:
        """A white area with the small holes glyphs and marks leave filled in.

        Shrinking the area would widen those holes until a column of text beside a narrow break came
        away with the background. A stretch of the balloon's own border cut loose at both ends is a
        hole too, a long one, and stays.
        """
        contours, _ = cv2.findContours(shape, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        filled = np.zeros_like(shape)
        cv2.drawContours(filled, contours, -1, 1, cv2.FILLED)
        count, holes, stats, _ = cv2.connectedComponentsWithStats(filled & (1 - shape), connectivity=8)
        small = [k for k in range(1, count)
                 if max(stats[k, cv2.CC_STAT_WIDTH], stats[k, cv2.CC_STAT_HEIGHT]) <= 1.5 * glyph]
        return shape | np.isin(holes, small).astype(np.uint8)

    @staticmethod
    def seal(shape: np.ndarray, box, glyph: float, lines=()) -> np.ndarray | None:
        """The balloon itself, with what leaked out through a narrow gap cut off; None if it can't be.

        The area is shrunk until the gap closes, the part holding the text is kept and grown back.
        lines: the boxes of the text's own lines, in the mask's coordinates.
        """
        x0, y0 = max(0, int(box[0])), max(0, int(box[1]))
        x1, y1 = int(math.ceil(box[2])), int(math.ceil(box[3]))
        bw, bh = box[2] - box[0], box[3] - box[1]
        for share in (0.35, 0.5, 0.7):
            radius = max(2, round(share * glyph))
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))
            count, labels = cv2.connectedComponents(cv2.erode(shape, kernel), connectivity=4)
            inside = labels[y0:y1, x0:x1]
            ids, hits = np.unique(inside[inside > 0], return_counts=True)
            if not len(ids):
                return None
            kept = cv2.dilate((labels == ids[hits.argmax()]).astype(np.uint8), kernel) & shape
            count, labels, stats, _ = cv2.connectedComponentsWithStats(kept, connectivity=4)
            if count < 2:
                return None
            kept = (labels == 1 + int(stats[1:, cv2.CC_STAT_AREA].argmax())).astype(np.uint8)
            sx, sy, sw, sh = cv2.boundingRect(kept)
            if sw < bw * 0.9 or sh < bh * 0.9:
                return None
            edge = kept - cv2.erode(kept, np.ones((3, 3), np.uint8))
            cut = edge & cv2.dilate(shape - kept, np.ones((3, 3), np.uint8))
            if cut.sum() > SEAL_CUT * max(1, edge.sum()):
                continue
            if not DialogueFinder.leaks(kept, box, glyph):
                return DialogueFinder.with_text(kept, shape, lines)
        return None

    @staticmethod
    def with_text(kept: np.ndarray, shape: np.ndarray, lines) -> np.ndarray:
        """A balloon cut free of a leak, with the white along its own lines of text put back.

        Shrinking the area to close the gap also eats into a column of text standing beside the gap
        (the strokes leave holes that widen), and growing back does not restore it. Each line's own
        box is the balloon's, whatever the cut; the box round all of them may reach past the balloon.
        """
        grown = kept.copy()
        height, width = shape.shape
        for lx0, ly0, lx1, ly1 in lines:
            lx0, ly0 = max(0, int(lx0)), max(0, int(ly0))
            lx1, ly1 = min(width, int(math.ceil(lx1))), min(height, int(math.ceil(ly1)))
            if lx1 > lx0 and ly1 > ly0:
                grown[ly0:ly1, lx0:lx1] |= shape[ly0:ly1, lx0:lx1]
        count, labels = cv2.connectedComponents(grown, connectivity=4)
        ids, hits = np.unique(labels[kept > 0], return_counts=True)
        return (labels == int(ids[hits.argmax()])).astype(np.uint8)

    @staticmethod
    def text_distance(shape: np.ndarray, box) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Pixels of a mask (ys, xs) and how far each lies outside the text box."""
        ys, xs = np.nonzero(shape)
        dx = np.maximum(0, np.maximum(box[0] - xs, xs - box[2]))
        dy = np.maximum(0, np.maximum(box[1] - ys, ys - box[3]))
        return ys, xs, np.hypot(dx, dy)

    @staticmethod
    def trim_spill(shape: np.ndarray, box, glyph: float) -> np.ndarray:
        """The balloon without the panel background it joins through a narrow break in its border.

        shape: 0/1 mask of a white area that passed as one balloon; box: its text, in the mask's
        coordinates. Returns shape itself when no part beyond a narrow neck lies away from the text.
        """
        _ys, _xs, distance = DialogueFinder.text_distance(shape, box)
        if not distance.size or float((distance > 2 * glyph).mean()) <= LEAK_FAR:
            return shape
        solid = DialogueFinder.fill_specks(shape, glyph)
        x0, y0 = max(0, int(box[0])), max(0, int(box[1]))
        x1, y1 = int(math.ceil(box[2])), int(math.ceil(box[3]))
        for radius in range(2, max(2, round(SPILL_NECK * glyph)) + 1):
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))
            count, labels, stats, _ = cv2.connectedComponentsWithStats(cv2.erode(solid, kernel), connectivity=4)
            if count < 3:
                continue
            inside = labels[y0:y1, x0:x1]
            ids, hits = np.unique(inside[inside > 0], return_counts=True)
            if not len(ids):
                return shape
            core = int(ids[hits.argmax()])
            total = float(stats[1:, cv2.CC_STAT_AREA].sum())
            away = []
            for part in range(1, count):
                if part == core or stats[part, cv2.CC_STAT_AREA] < SPILL_PART * total:
                    continue
                _, _, far = DialogueFinder.text_distance((labels == part).astype(np.uint8), box)
                if float((far > glyph).mean()) >= SPILL_AWAY:
                    away.append(part)
            if not away:
                continue
            cut = cv2.dilate(np.isin(labels, away).astype(np.uint8), kernel) & solid
            count, parts = cv2.connectedComponents(solid & (1 - cut), connectivity=4)
            inside = parts[y0:y1, x0:x1]
            ids, hits = np.unique(inside[inside > 0], return_counts=True)
            if not len(ids):
                return shape
            kept = (parts == int(ids[hits.argmax()])).astype(np.uint8)
            if kept[y0:y1, x0:x1].mean() < TEXT_COVERED or DialogueFinder.leaks(kept, box, glyph):
                return shape
            return kept
        return shape

    @staticmethod
    def balloon(open_area: np.ndarray, box, glyph: float | None = None, lines=()) -> list[tuple[float, float]] | None:
        """Outline of the white balloon holding a text block, or None when it is not enclosed.

        glyph: the lettering size, used to tell a balloon from one leaking into the artwork;
        lines: the boxes of the block's own lines, on the page.
        """
        height, width = open_area.shape
        bw, bh = box[2] - box[0], box[3] - box[1]
        margin = max(bw, bh) * 1.2 + 40
        x0, y0 = int(max(0, box[0] - margin)), int(max(0, box[1] - margin))
        x1, y1 = int(min(width, box[2] + margin)), int(min(height, box[3] + margin))
        roi = open_area[y0:y1, x0:x1]
        count, labels, stats, _ = cv2.connectedComponentsWithStats(roi, connectivity=4)
        bx0, by0 = int(box[0]) - x0, int(box[1]) - y0
        bx1, by1 = int(math.ceil(box[2])) - x0, int(math.ceil(box[3])) - y0
        inside = labels[max(0, by0):by1, max(0, bx0):bx1]
        if inside.size == 0:
            return None
        ids, hits = np.unique(inside[inside > 0], return_counts=True)
        if not len(ids):
            return None
        label = int(ids[hits.argmax()])
        if hits.max() < 0.6 * hits.sum() or hits.sum() < 0.25 * inside.size:
            return None
        sx, sy, sw, sh, area = stats[label]
        if sw < bw * 0.9 or sh < bh * 0.9:
            return None
        shape = (labels == label).astype(np.uint8)
        glyph = glyph or min(bw, bh)
        local = (box[0] - x0, box[1] - y0, box[2] - x0, box[3] - y0)

        def spills(sx, sy, sw, sh, area):
            touches = sx <= 0 or sy <= 0 or sx + sw >= roi.shape[1] or sy + sh >= roi.shape[0]
            return touches or area > 9 * bw * bh
        if spills(sx, sy, sw, sh, area) or DialogueFinder.leaks(shape, local, glyph):
            shape = DialogueFinder.seal(shape, local, glyph,
                                        [(a - x0, b - y0, c - x0, d - y0) for a, b, c, d in lines])
            if shape is None or spills(*cv2.boundingRect(shape), int(shape.sum())):
                return None
        else:
            shape = DialogueFinder.trim_spill(shape, local, glyph)
        return DialogueFinder.outline_points(shape, x0, y0)

    @staticmethod
    def halo(gray: np.ndarray, outline, box, glyph: float) -> bool:
        """Whether a white "balloon" is only the white rim drawn round lettering on dark artwork.

        A balloon leaves room round its text; a rim hugs the strokes, so no white point beyond the
        text lies more than a sliver of a glyph from the dark.
        """
        height, width = gray.shape
        points = np.round(np.asarray(outline, np.float32)).astype(np.int32)
        x0, y0 = max(0, int(points[:, 0].min()) - 2), max(0, int(points[:, 1].min()) - 2)
        x1, y1 = min(width, int(points[:, 0].max()) + 3), min(height, int(points[:, 1].max()) + 3)
        shape = np.zeros((y1 - y0, x1 - x0), np.uint8)
        cv2.fillPoly(shape, [points - np.array([x0, y0], np.int32)], 1)
        white = (gray[y0:y1, x0:x1] > 200).astype(np.uint8)
        beyond = (shape > 0) & (white > 0)
        bx0, by0 = max(0, int(box[0]) - x0), max(0, int(box[1]) - y0)
        bx1, by1 = max(0, int(math.ceil(box[2])) - x0), max(0, int(math.ceil(box[3])) - y0)
        beyond[by0:by1, bx0:bx1] = False
        if not beyond.any():
            return True
        room = cv2.distanceTransform(white, cv2.DIST_L2, 3)
        return float(room[beyond].max()) < HALO_ROOM * glyph

    @staticmethod
    def outline_points(shape: np.ndarray, x0: int = 0, y0: int = 0) -> list[tuple[float, float]] | None:
        """The outer edge of a 0/1 mask as at most 72 page points, offset by (x0, y0)."""
        contours, _ = cv2.findContours(shape, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if not contours:
            return None
        outline = max(contours, key=cv2.contourArea)
        outline = cv2.approxPolyDP(outline, 0.004 * cv2.arcLength(outline, True), True)
        if len(outline) > 72:
            step = math.ceil(len(outline) / 72)
            outline = outline[::step]
        points = [(float(px + x0), float(py + y0)) for px, py in outline[:, 0]]
        return points if len(points) >= 3 else None

    @staticmethod
    def checked_outline(points, box, glyph: float) -> list[tuple[float, float]] | None:
        """One part of a joined white area: kept, cut free of a leak, or None when it is no balloon.

        Lines written straight on the artwork can share one white area (a white background between
        characters); split up, its parts run on round the figures and are no balloons at all.
        """
        pts = np.array(points, np.float32)
        x0, y0 = (np.floor(pts.min(axis=0)) - 2).astype(int)
        x1, y1 = (np.ceil(pts.max(axis=0)) + 3).astype(int)
        shape = np.zeros((y1 - y0, x1 - x0), np.uint8)
        cv2.fillPoly(shape, [np.round(pts - (x0, y0)).astype(np.int32)], 1)
        local = (box[0] - x0, box[1] - y0, box[2] - x0, box[3] - y0)
        if not DialogueFinder.leaks(shape, local, glyph):
            return None if DialogueFinder.open_background(shape, local, glyph) else list(points)
        sealed = DialogueFinder.seal(shape, local, glyph)
        if sealed is None:
            return None
        bx0, by0 = max(0, int(local[0])), max(0, int(local[1]))
        covered = sealed[by0:int(math.ceil(local[3])), bx0:int(math.ceil(local[2]))]
        if covered.size == 0 or covered.mean() < TEXT_COVERED or DialogueFinder.open_background(sealed, local, glyph):
            return None
        return DialogueFinder.outline_points(sealed, x0, y0)

    @staticmethod
    def bubble_clusters(line_boxes, members: list[int], vertical: bool) -> list[list[int]]:
        """Split the lines of one white area into bubbles: lines of one bubble sit close together.

        Joined bubbles (two or more balloons drawn overlapping) share one white area, but the gap
        between their text is far wider than the spacing of lines inside one balloon.
        """
        parent = {m: m for m in members}

        def root(m):
            while parent[m] != m:
                parent[m] = parent[parent[m]]
                m = parent[m]
            return m

        across, along = (0, 1) if vertical else (1, 0)
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                ba, bb = line_boxes[a], line_boxes[b]
                size = min(ba[across + 2] - ba[across], bb[across + 2] - bb[across])
                gap_across = max(ba[across], bb[across]) - min(ba[across + 2], bb[across + 2])
                gap_along = max(ba[along], bb[along]) - min(ba[along + 2], bb[along + 2])
                if (gap_across <= 0.8 * size and gap_along < 0) or (gap_across < -0.5 * size and gap_along <= size):
                    parent[root(a)] = root(b)
        clusters: dict[int, list[int]] = {}
        for m in members:
            clusters.setdefault(root(m), []).append(m)
        return list(clusters.values())

    @staticmethod
    def split_balloon(open_area: np.ndarray, clusters: list[list[tuple]], vertical: bool = True):
        """Joined balloons cut along their narrow necks: [(cluster indices, outline)], or None.

        None means the white area is one balloon after all, or could not be traced.
        """
        height, width = open_area.shape
        x0 = min(b[0] for c in clusters for b in c); y0 = min(b[1] for c in clusters for b in c)
        x1 = max(b[2] for c in clusters for b in c); y1 = max(b[3] for c in clusters for b in c)
        margin = max(x1 - x0, y1 - y0) * 0.8 + 40
        rx0, ry0 = int(max(0, x0 - margin)), int(max(0, y0 - margin))
        rx1, ry1 = int(min(width, x1 + margin)), int(min(height, y1 + margin))
        white = open_area[ry0:ry1, rx0:rx1].copy()
        markers = np.zeros(white.shape, np.int32)
        for k, cluster in enumerate(clusters, 1):
            for bx0, by0, bx1, by1 in cluster:
                ax0, ay0 = int(bx0) - rx0 + 2, int(by0) - ry0 + 2
                ax1, ay1 = int(math.ceil(bx1)) - rx0 - 2, int(math.ceil(by1)) - ry0 - 2
                if ax1 <= ax0 or ay1 <= ay0:
                    continue
                markers[ay0:ay1, ax0:ax1] = k
        count, labels, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=4)
        seeded = labels[markers > 0]
        if not seeded.size:
            return None
        ids, hits = np.unique(seeded[seeded > 0], return_counts=True)
        if not len(ids):
            return None
        label = int(ids[hits.argmax()])
        sx, sy, sw, sh, _area = stats[label]
        if sx <= 0 or sy <= 0 or sx + sw >= white.shape[1] or sy + sh >= white.shape[0]:
            return None
        shape = (labels == label).astype(np.uint8)
        # Fill the holes the lettering leaves, so distances measure the balloon, not the glyphs.
        contours, _ = cv2.findContours(shape, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        shape = np.zeros_like(shape)
        cv2.drawContours(shape, contours, -1, 1, cv2.FILLED)
        markers[shape == 0] = -1
        distance = cv2.distanceTransform(shape, cv2.DIST_L2, 5)
        # Flood on a reduced grid: the cut only needs to fall in the right neck.
        scale = max(1, math.ceil(max(shape.shape) / 240))
        small = (shape.shape[1] // scale + 1, shape.shape[0] // scale + 1)
        seeds = cv2.resize(markers.astype(np.float32), small, interpolation=cv2.INTER_NEAREST).astype(np.int32)
        seeds[cv2.resize(shape, small, interpolation=cv2.INTER_NEAREST) == 0] = -1
        grown = flood(cv2.resize(distance, small, interpolation=cv2.INTER_AREA), seeds)
        grown = cv2.resize(grown.astype(np.float32), (shape.shape[1], shape.shape[0]),
                           interpolation=cv2.INTER_NEAREST).astype(np.int32)
        parts = [((grown == k) & (shape == 1)).astype(np.uint8) for k in range(1, len(clusters) + 1)]
        # Keep a cut only where it crosses a narrow neck. A cut straight across one balloon
        # (a blank line between two sentences) is about as long as the balloon is wide.
        parent = list(range(len(parts)))

        def root(k):
            while parent[k] != k:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k

        # Compare the width of the cut with the width of the balloons on either side.
        kernel = np.ones((5, 5), np.uint8)
        grown = [cv2.dilate(part, kernel) for part in parts]
        inner = [float(distance[part > 0].max()) if part.any() else 0.0 for part in parts]
        across = 0 if vertical else 1
        pitch = float(np.median([b[across + 2] - b[across] for c in clusters for b in c]))
        spans = [(min(b[across] for b in c), max(b[across + 2] for b in c)) for c in clusters]
        sizes = [float(np.median([b[across + 2] - b[across] for b in c])) for c in clusters]
        for a in range(len(parts)):
            for b in range(a + 1, len(parts)):
                seam = grown[a] & grown[b] & shape
                if not seam.any():
                    continue
                neck = float(distance[seam > 0].max())
                ratio = neck / max(1.0, min(inner[a], inner[b]))
                # A blank line inside one balloon is about one column wide; text of two joined
                # balloons sits much further apart, or is lettered at clearly different sizes, so
                # either allows a less pronounced neck.
                gap = (max(spans[a][0], spans[b][0]) - min(spans[a][1], spans[b][1])) / max(1.0, pitch)
                apart = max(sizes[a], sizes[b]) >= SIZE_APART * max(1.0, min(sizes[a], sizes[b]))
                limit = NECK_RATIO_WIDE_GAP if gap >= 1.7 or apart else NECK_RATIO
                if ratio >= limit:
                    parent[root(a)] = root(b)
        merged: dict[int, list[int]] = {}
        for k in range(len(parts)):
            merged.setdefault(root(k), []).append(k)
        groups = list(merged.values())
        if len(groups) == 1:
            return None
        outlines = []
        for group in groups:
            part = np.zeros_like(shape)
            for k in group:
                part |= parts[k]
            part = cv2.morphologyEx(part, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8)) & shape
            part = cv2.morphologyEx(part, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
            contours, _ = cv2.findContours(part, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            if not contours:
                return None
            outline = max(contours, key=cv2.contourArea)
            outline = cv2.approxPolyDP(outline, 0.004 * cv2.arcLength(outline, True), True)
            if len(outline) > 72:
                outline = outline[::math.ceil(len(outline) / 72)]
            if len(outline) < 3:
                return None
            outlines.append((group, [(float(px + rx0), float(py + ry0)) for px, py in outline[:, 0]]))
        return outlines

    @staticmethod
    def block_crop(image: np.ndarray, quads) -> np.ndarray:
        """The block's lines as one grey picture, dark on light, with a fifth of a character around.

        What lies around the lines is left in: whiting it out also cut off strokes that stray
        outside the detected lines, and manga-ocr read worse for it.
        """
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
        slant = float(np.median([quad_slant(q) for q in quads]))
        points = np.concatenate(quads)
        if abs(slant) >= SLANT_MIN:     # leaning lettering is read stood upright
            glyph = float(np.median([quad_glyph(q) for q in quads]))
            crop = upright_crop(gray, points, slant, max(3, int(round(0.2 * glyph))))
        else:
            glyph = float(np.median([min(np.ptp(q[:, 0]), np.ptp(q[:, 1])) for q in quads]))
            pad = max(3, int(round(0.2 * glyph)))
            x0, y0 = np.maximum(np.floor(points.min(axis=0)).astype(int) - pad, 0)
            x1, y1 = np.ceil(points.max(axis=0)).astype(int) + pad
            crop = gray[y0:y1 + 1, x0:x1 + 1]
        if crop.size:
            border = np.concatenate([crop[0], crop[-1], crop[:, 0], crop[:, -1]])
            if float(np.median(border)) < 110:
                crop = 255 - crop
        return np.ascontiguousarray(crop)

    def manga_reader(self, texts: list[str]):
        """manga-ocr, when it should read this text again: installed, and the text Japanese."""
        if self.reader == "ppocr" or (self.reader == "auto" and not japanese(texts)):
            return None
        return manga_reader.shared_reader()

    def read_group(self, image: np.ndarray, quads, default_vertical: bool = True,
                   reader: str = "ppocr", checked: tuple[str, float] | None = None) -> tuple[str, bool, float]:
        """Read the lines of one text block in order: columns right to left, rows top down.

        reader "manga" reads the block in one go with manga-ocr instead of line by line; checked,
        PP-OCR's (text, confidence) for the block, then stands in where manga-ocr is unsure.
        Short lines (one or two characters) are too square to show their direction; they follow
        the other lines of the block, or the page when the block has no clear line.
        """
        known = [v for v in map(self.orientation, quads) if v is not None]
        vertical = (sum(known) * 2 >= len(known)) if known else default_vertical
        quads = drop_ruby(list(quads), vertical)
        manga = manga_reader.shared_reader() if reader == "manga" and quads else None
        if manga is not None:
            tokens = manga.read_tokens(self.block_crop(image, quads))
            confidence = float(np.mean([p for _, p in tokens])) if tokens else 0.0
            raw = "".join(ch for ch, _ in tokens)
            unsure = sum(p < MANGA_UNSURE for _, p in tokens)
            lost = confidence < MANGA_LOST or (len(tokens) >= 8 and unsure >= MANGA_LOST_SHARE * len(tokens))
            if checked is not None:
                if lost and checked[1] >= MANGA_LOST:
                    return checked[0], vertical, checked[1]
                raw = merge_readings(tokens, checked[0])
            return tidy_text(manga_reader._tidy(raw), vertical), vertical, confidence
        order = line_order(quads, vertical)
        crops = [self._crop(image, quads[i], self.orientation(quads[i]) if self.orientation(quads[i]) is not None
                            else vertical) for i in order]
        reads = self.read_placed([crop for crop, _, _ in crops])
        lines = [(t, xs, cells) for (_, _, cells), (t, c, xs) in zip(crops, reads) if t and c > 0.3]
        fitted = [fit_cells(t, xs, cells, kana) for (t, xs, cells), kana in zip(lines, kana_sizes(lines))]
        text = tidy_text(_join(fitted), vertical)
        confidence = float(np.mean([c for _, c, _ in reads])) if reads else 0.0
        return text, vertical, confidence

    @staticmethod
    def extend_line(box, ink: np.ndarray, vertical: bool, others=()) -> tuple:
        """A line box grown along its writing direction over the lettering the line head missed.

        ink: the detector's text mask. Growth follows mask pixels inside the line's own column,
        crosses gaps of up to LINE_GAP glyphs, reaches at most LINE_REACH glyphs each way and stops
        short of any other line.
        """
        height, width = ink.shape
        x0, y0, x1, y1 = box
        glyph = max(1.0, min(x1 - x0, y1 - y0))
        across = (x0, x1) if vertical else (y0, y1)
        inset = 0.2 * (across[1] - across[0])
        a0, a1 = int(across[0] + inset), int(math.ceil(across[1] - inset))
        if a1 <= a0:
            return box
        if vertical:
            filled = ink[:, max(0, a0):min(width, a1)].any(axis=1)
        else:
            filled = ink[max(0, a0):min(height, a1), :].any(axis=0)
        start, end = (y0, y1) if vertical else (x0, x1)
        limit = len(filled)
        for other in others:
            o_across = (other[0], other[2]) if vertical else (other[1], other[3])
            if min(across[1], o_across[1]) - max(across[0], o_across[0]) <= 0:
                continue        # another column, not in the way
            o0, o1 = (other[1], other[3]) if vertical else (other[0], other[2])
            if o1 <= start:
                filled[:max(0, int(math.ceil(o1)) + 1)] = False
            elif o0 >= end:
                filled[min(limit, int(o0)):] = False
        gap, reach = max(2, round(LINE_GAP * glyph)), round(LINE_REACH * glyph)

        def grow(edge, step):
            best, missing, at = edge, 0, edge
            while 0 <= at + step < limit and abs(at + step - edge) <= reach and missing <= gap:
                at += step
                if filled[at]:
                    best, missing = at, 0
                else:
                    missing += 1
            return best
        new_start, new_end = grow(int(start), -1), grow(int(math.ceil(end)) - 1, 1) + 1
        new_start, new_end = min(start, new_start), max(end, new_end)
        return (x0, new_start, x1, new_end) if vertical else (new_start, y0, new_end, y1)

    @staticmethod
    def restack_slanted(lines, ink: np.ndarray, page_vertical: bool) -> list:
        """The detected lines, with leaning blocks the line head lumped together split into their lines.

        lines: (quad, score) pairs; ink: the 0/1 text mask.
        """
        quads = [np.asarray(q, np.float32).reshape(4, 2) for q, _ in lines]
        slants = [quad_slant(q) for q in quads]
        leaning = [i for i, slant in enumerate(slants) if abs(slant) >= SLANT_MIN]
        parent = {i: i for i in leaning}

        def root(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for k, a in enumerate(leaning):
            for b in leaning[k + 1:]:
                if abs(slants[a] - slants[b]) <= RESTACK_ANGLE and shared_area(quads[a], quads[b]) > 0:
                    parent[root(a)] = root(b)
        blocks: dict[int, list[int]] = {}
        for i in leaning:
            blocks.setdefault(root(i), []).append(i)
        dropped, added = set(), []
        for members in blocks.values():
            if len(members) < 2:
                continue
            directions = [DialogueFinder.orientation(quads[i]) for i in members]
            areas = {i: float(cv2.contourArea(quads[i])) for i in members}
            lumped = None in directions or any(
                shared_area(quads[a], quads[b]) > RESTACK_SHARED * min(areas[a], areas[b])
                for k, a in enumerate(members) for b in members[k + 1:])
            if not lumped:
                continue
            known = [v for v in directions if v is not None]
            vertical = sum(known) * 2 >= len(known) if known else page_vertical
            found = DialogueFinder.stacked_lines([quads[i] for i in members], ink, vertical)
            if found is None or len(found) < max(2, len(known)):
                continue
            score = max(lines[i][1] for i in members)
            dropped.update(members)
            added.extend((quad, score) for quad in found)
        if not dropped:
            return list(lines)
        return [line for i, line in enumerate(lines) if i not in dropped] + added

    @staticmethod
    def stacked_lines(quads, ink: np.ndarray, vertical: bool) -> list[np.ndarray] | None:
        """The lines of leaning lettering inside these boxes, found in the text mask stood upright.

        Rows (columns, written vertically) of mask with clear gaps between them are the lines; each
        is boxed with the margin the line head leaves round its own lines. None when the mask shows
        fewer than two lines.
        """
        height, width = ink.shape
        slant = float(np.median([quad_slant(q) for q in quads]))
        points = np.concatenate(quads)
        x0, y0 = np.maximum(np.floor(points.min(axis=0)).astype(int) - 2, 0)
        x1, y1 = np.minimum(np.ceil(points.max(axis=0)).astype(int) + 3, (width, height))
        inside = np.zeros((y1 - y0, x1 - x0), np.uint8)
        for q in quads:                 # one at a time: filled together, overlaps would cancel out
            cv2.fillConvexPoly(inside, np.round(q - (x0, y0)).astype(np.int32), 1)
        local = ink[y0:y1, x0:x1] & inside
        matrix = cv2.getRotationMatrix2D(tuple(float(v) for v in points.mean(axis=0) - (x0, y0)), slant, 1.0)
        corners = turned([(0, 0), (x1 - x0, 0), (x1 - x0, y1 - y0), (0, y1 - y0)], matrix)
        ux0, uy0 = np.floor(corners.min(axis=0)).astype(int)
        ux1, uy1 = np.ceil(corners.max(axis=0)).astype(int)
        matrix[:, 2] -= (ux0, uy0)
        upright = cv2.warpAffine(local, matrix, (int(ux1 - ux0 + 1), int(uy1 - uy0 + 1)), flags=cv2.INTER_NEAREST)
        if vertical:
            upright = upright.T
        profile = upright.sum(axis=1)
        if not profile.any():
            return None
        filled = profile > 0.04 * profile.max()
        runs, start = [], None
        for k, on in enumerate([*filled, False]):
            if on and start is None:
                start = k
            elif not on and start is not None:
                runs.append((start, k))
                start = None
        thickest = max(b - a for a, b in runs)
        runs = [(a, b) for a, b in runs if b - a >= 0.3 * thickest]
        if len(runs) < 2:
            return None
        pad = 0.25 * float(np.median([b - a for a, b in runs]))
        back = cv2.invertAffineTransform(matrix)
        found = []
        for a, b in runs:
            along = np.nonzero(upright[a:b].any(axis=0))[0]
            c0, c1 = float(along[0]) - pad, float(along[-1] + 1) + pad
            r0, r1 = a - pad, b + pad
            corners = [(c0, r0), (c1, r0), (c1, r1), (c0, r1)]
            if vertical:
                corners = [(r, c) for c, r in corners]
            quad = turned(corners, back) + np.array([x0, y0], np.float32)
            quad[:, 0] = quad[:, 0].clip(0, width - 1)
            quad[:, 1] = quad[:, 1].clip(0, height - 1)
            found.append(quad.astype(np.float32))
        return found

    @staticmethod
    def extend_quad(quad, ink: np.ndarray, vertical: bool, others=()) -> np.ndarray | None:
        """extend_line for a detected line box, which may lean; None when nothing was taken in.

        A leaning line is turned upright with the text mask, grown there and turned back.
        others: the page's other line boxes (quads), which growth stops short of.
        """
        quad = np.asarray(quad, np.float32).reshape(4, 2)
        slant = quad_slant(quad)
        if abs(slant) < SLANT_MIN:
            box = (*quad.min(axis=0), *quad.max(axis=0))
            grown = DialogueFinder.extend_line(box, ink, vertical,
                                               [(*np.min(o, axis=0), *np.max(o, axis=0)) for o in others])
            if grown == box:
                return None
            x0, y0, x1, y1 = grown
            return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], np.float32)
        matrix = cv2.getRotationMatrix2D(tuple(float(v) for v in quad.mean(axis=0)), slant, 1.0)
        height, width = ink.shape
        upright_ink = cv2.warpAffine(ink, matrix, (width, height), flags=cv2.INTER_NEAREST)
        upright = turned(quad, matrix)
        box = (*upright.min(axis=0), *upright.max(axis=0))
        near = [turned(o, matrix) for o in others]
        grown = DialogueFinder.extend_line(box, upright_ink, vertical,
                                           [(*o.min(axis=0), *o.max(axis=0)) for o in near])
        if grown == box:
            return None
        x0, y0, x1, y1 = grown
        return turned([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], cv2.invertAffineTransform(matrix))

    @staticmethod
    def glyph(line_box) -> float:
        """Lettering size of one line: its width across the writing direction."""
        return float(min(line_box[2] - line_box[0], line_box[3] - line_box[1]))

    @staticmethod
    def balloon_labels(open_area: np.ndarray, line_boxes) -> list[int]:
        """For each line, the white region (speech balloon) it sits in, or 0 when it is not in one.

        Lines sharing a balloon belong together and lines in different balloons never do, even when
        the detector put them in one block.
        """
        height, width = open_area.shape
        boxes = []
        for x0, y0, x1, y1 in line_boxes:
            x0, y0 = max(0, int(x0) + 2), max(0, int(y0) + 2)
            x1, y1 = min(width, int(math.ceil(x1)) - 2), min(height, int(math.ceil(y1)) - 2)
            boxes.append((x0, y0, x1, y1))
        count, labels, stats, _ = cv2.connectedComponentsWithStats(open_area, connectivity=4)
        result = []
        for x0, y0, x1, y1 in boxes:
            region = labels[y0:y1, x0:x1]
            values = region[region > 0]
            if not values.size:
                result.append(0)
                continue
            ids, hits = np.unique(values, return_counts=True)
            label = int(ids[hits.argmax()])
            sx, sy, sw, sh, area = stats[label]
            enclosed = area <= 0.2 * height * width and sw <= 0.6 * width and sh <= 0.6 * height
            result.append(label if enclosed and hits.max() >= 0.6 * hits.sum() else 0)
        # A white area much larger than its text is a panel background, not a balloon.
        text_area = {}
        for label, (x0, y0, x1, y1) in zip(result, boxes):
            if label:
                text_area[label] = text_area.get(label, 0) + max(0, x1 - x0) * max(0, y1 - y0)
        return [label if label and text_area[label] >= 0.06 * stats[label][cv2.CC_STAT_AREA] else 0
                for label in result]

    # -- whole page

    @staticmethod
    def on_artwork(text: str, vertical: bool, in_balloon: bool, page_vertical: bool,
                   glyph: float, dialogue_glyph: float) -> bool:
        """Whether lettering is part of the artwork (title, credit, sign, print) rather than speech.

        glyph: its lettering size; dialogue_glyph: the page's usual one (median line).
        """
        if in_balloon or not page_vertical or vertical:
            return False
        if not WRITTEN.search(text):
            return True
        text = text.strip()
        said = SPEECH_END.search(text) or (DRAWL_END.search(text) and HIRAGANA.search(text))
        return glyph >= DISPLAY_SIZE * dialogue_glyph and not said

    @staticmethod
    def worth_translating(text: str, confidence: float) -> bool:
        """Whether lettering on the artwork says something to translate: words, not a clock or stray marks."""
        written = len(WRITTEN.findall(text))
        letters = len(re.findall(r"[A-Za-z]", text))
        return confidence >= ARTWORK_CONFIDENCE and (written >= 2 or letters >= 3)

    @staticmethod
    def join_plain(kept: list, shape) -> list:
        """Give lettering outside balloons its box, joining boxes that cover one another.

        kept: [entry index, quads, box, glyph, outline, in balloon] per entry. Two plain boxes that
        share more than PLAIN_MERGE of the smaller are pieces of one line of speech the detector broke
        up (a leaning or staggered column): they become one entry, boxed again, until none do.
        """
        height, width = shape

        def box_for(quads, share=1.0):
            pad = share * max(6.0, 0.25 * float(np.median([quad_glyph(q) for q in quads])))
            return plain_outline(quads, pad, (width, height))

        for entry in kept:
            if not entry[5]:
                entry[4] = box_for(entry[1])
        joined = True
        while joined:
            joined = False
            plain = [e for e in kept if not e[5]]
            for a, b in ((a, b) for i, a in enumerate(plain) for b in plain[i + 1:]):
                common = shared_area(a[4], b[4])
                smaller = min(cv2.contourArea(np.asarray(a[4], np.float32)),
                              cv2.contourArea(np.asarray(b[4], np.float32)))
                if common <= PLAIN_MERGE * max(1.0, smaller):
                    continue
                a[1] = a[1] + b[1]
                a[2] = (min(a[2][0], b[2][0]), min(a[2][1], b[2][1]), max(a[2][2], b[2][2]), max(a[2][3], b[2][3]))
                a[3] = float(np.median([a[3], b[3]]))
                a[4] = box_for(a[1])
                kept.remove(b)
                joined = True
                break
        # Separate lines of speech set close together: draw their margins in until the boxes part.
        plain = [e for e in kept if not e[5]]
        shares = [1.0] * len(plain)
        for i, j in ((i, j) for i in range(len(plain)) for j in range(i + 1, len(plain))):
            for share in (0.5, 0.0):
                if shared_area(plain[i][4], plain[j][4]) <= 1.0:
                    break
                for k in (i, j):
                    if shares[k] > share:
                        shares[k] = share
                        plain[k][4] = box_for(plain[k][1], share)
        # A plain box reaching into a balloon gives up its margin there, then the corner it still holds.
        for k, entry in enumerate(plain):
            for other in (e for e in kept if e[5]):
                for share in (0.5, 0.0):
                    if drawn_overlap(entry[4], other[4]) <= 1:
                        break
                    if shares[k] > share:
                        shares[k] = share
                        entry[4] = box_for(entry[1], share)
                if drawn_overlap(entry[4], other[4]) > 1:
                    entry[4] = cut_away(entry[4], other[4]) or entry[4]
        return kept

    def find(self, image: np.ndarray, skip_boxes=(), artwork: bool = False) -> list[FoundDialogue]:
        """Dialogue on one page, in reading order. image: BGR uint8. Boxes in skip_boxes are left alone.

        artwork: also keep lettering drawn on the artwork (titles, signs, print) worth translating,
        marked artwork, which is otherwise left out as no speech.
        """
        if image.ndim == 2:
            image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
        elif image.shape[2] == 4:
            image = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
        blocks, lines, mask = self.detect(image)
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        ink = (mask > 0.3).astype(np.uint8)
        directions = [v for v in (self.orientation(q) for q, _score in lines) if v is not None]
        lines = self.restack_slanted(lines, ink, sum(directions) * 2 >= len(directions) if directions else True)

        quads = [quad for quad, _score in lines]
        line_boxes = [(*q.min(axis=0), *q.max(axis=0)) for q in quads]
        groups: list[dict] = [{"box": box, "lines": []} for box, _score in blocks]
        loose = []
        for index, lb in enumerate(line_boxes):
            best = max(groups, key=lambda g: box_overlap(g["box"], lb), default=None)
            if best is not None and box_overlap(best["box"], lb) > 0.5:
                best["lines"].append(index)
            else:
                loose.append(index)
        # Lines outside every block (often missed by the block head) gather into blocks of their own.
        for index in loose:
            lb = line_boxes[index]
            near = next((g for g in groups if g["lines"] and g.get("loose") and box_overlap(
                (g["box"][0] - 12, g["box"][1] - 12, g["box"][2] + 12, g["box"][3] + 12), lb) > 0), None)
            if near is None:
                groups.append({"box": lb, "lines": [index], "loose": True})
            else:
                near["lines"].append(index)
                b = near["box"]
                near["box"] = (min(b[0], lb[0]), min(b[1], lb[1]), max(b[2], lb[2]), max(b[3], lb[3]))

        # Regroup by balloon: one balloon is one entry, whatever blocks the detector drew.
        open_area = self.open_areas(gray, (mask > 0.3).astype(np.uint8), line_boxes)
        labels = self.balloon_labels(open_area, line_boxes)
        # Lettering outside any balloon has only its box to go by: take in the characters the line
        # head left off either end (widely spaced hand lettering). Lines in a balloon keep their own.
        known_page = [v for v in map(self.orientation, quads) if v is not None]
        page_upright = sum(known_page) * 2 >= len(known_page) if known_page else True
        grown_boxes, grown_quads = list(line_boxes), list(quads)
        for index in range(len(quads)):
            vertical = self.orientation(quads[index])
            vertical = page_upright if vertical is None else vertical
            grown = self.extend_quad(quads[index], ink, vertical, [q for i, q in enumerate(quads) if i != index])
            if grown is not None:
                grown_quads[index] = grown
                grown_boxes[index] = (*grown.min(axis=0), *grown.max(axis=0))
        by_balloon: dict[int, list[int]] = {}
        entries = []
        for group in groups:
            free = []
            for index in group["lines"]:
                if labels[index]:
                    by_balloon.setdefault(labels[index], []).append(index)
                else:
                    free.append(index)
            if free:
                entries.append((group["box"] if len(free) == len(group["lines"]) else None, free))
        known = [v for v in map(self.orientation, quads) if v is not None]
        page_vertical = sum(known) * 2 >= len(known) if known else True
        outlines: dict[int, list] = {}
        papered: set[int] = set()       # entries whose lines lie in one white area of the page
        for members in by_balloon.values():
            votes = [v for v in (self.orientation(quads[i]) for i in members) if v is not None]
            vertical = sum(votes) * 2 >= len(votes) if votes else page_vertical
            clusters = self.bubble_clusters(line_boxes, members, vertical)
            split = self.split_balloon(open_area, [[line_boxes[i] for i in c] for c in clusters],
                                       vertical) if len(clusters) > 1 else None
            if split is None:
                papered.add(len(entries))
                entries.append((None, members))
                continue
            for group, outline in split:
                lines_in = [i for k in group for i in clusters[k]]
                box = (min(line_boxes[i][0] for i in lines_in), min(line_boxes[i][1] for i in lines_in),
                       max(line_boxes[i][2] for i in lines_in), max(line_boxes[i][3] for i in lines_in))
                glyph = float(np.median([self.glyph(line_boxes[i]) for i in lines_in]))
                # False: this part is no balloon, and its text gets a plain box.
                outlines[len(entries)] = self.checked_outline(outline, box, glyph) or False
                papered.add(len(entries))
                entries.append((None, lines_in))

        kept = []
        for entry_index, (block_box, members) in enumerate(entries):
            lx0 = min(line_boxes[i][0] for i in members)
            ly0 = min(line_boxes[i][1] for i in members)
            lx1 = max(line_boxes[i][2] for i in members)
            ly1 = max(line_boxes[i][3] for i in members)
            box = (lx0, ly0, lx1, ly1) if block_box is None else (
                min(block_box[0], lx0), min(block_box[1], ly0), max(block_box[2], lx1), max(block_box[3], ly1))
            if any(box_overlap(box, skip) > 0.4 for skip in skip_boxes):
                continue
            glyph = float(np.median([self.glyph(line_boxes[i]) for i in members]))
            outline = outlines.get(entry_index)
            outline = None if outline is False else outline or self.balloon(
                open_area, box, glyph, [line_boxes[i] for i in members])
            # The open white background of the panel round lettering beside a figure is no balloon;
            # but the lettering lies on plain white, where the line head saw all of every line.
            on_white = outline is not None and self.open_outline(outline, box, glyph)
            if on_white or (outline is not None and self.halo(gray, outline, box, glyph)):
                outline = None      # or the white rim round lettering on dark artwork, not a balloon
            entry_quads = [quads[i] for i in members]
            in_balloon = outline is not None
            if not in_balloon and not on_white:
                entry_quads = [grown_quads[i] for i in members]
                box = (min(box[0], *(grown_boxes[i][0] for i in members)),
                       min(box[1], *(grown_boxes[i][1] for i in members)),
                       max(box[2], *(grown_boxes[i][2] for i in members)),
                       max(box[3], *(grown_boxes[i][3] for i in members)))
            kept.append([entry_index, entry_quads, box, glyph, outline, in_balloon])
        kept = self.join_plain(kept, gray.shape)
        for entry in kept:
            if not entry[5] and len(entry[1]) > 1:
                pad = max(6.0, 0.25 * float(np.median([quad_glyph(q) for q in entry[1]])))
                entry[4] = hug_lines(entry[1], pad, entry[4]) or entry[4]
        # A balloon that could not be cut free of what runs into it (a head drawn over its edge) gets a
        # box round its text; that box keeps to the balloon's paper and leaves the drawing in its corners.
        for entry in kept:
            if not entry[5] and entry[0] in papered:
                entry[4] = on_paper(gray, entry[4], entry[1], entry[3]) or entry[4]
        reads = None if self.reader == "manga" else [self.read_group(image, k[1], page_vertical) for k in kept]
        if self.manga_reader([text for text, _, _ in reads or []]) is not None:
            reads = [self.read_group(image, k[1], page_vertical, "manga", (r[0], r[2]) if reads else None)
                     for k, r in zip(kept, reads or [None] * len(kept))]
        elif reads is None:
            reads = [self.read_group(image, k[1], page_vertical) for k in kept]

        dialogue_glyph = float(np.median([self.glyph(b) for b in line_boxes])) if line_boxes else 0.0
        found = []
        boxes = []
        for (entry_index, _members_quads, box, glyph, outline, in_balloon), (text, vertical, confidence) \
                in zip(kept, reads):
            drawn = self.on_artwork(text, vertical, in_balloon, page_vertical, glyph, dialogue_glyph)
            if drawn and not (artwork and self.worth_translating(text, confidence)):
                continue    # a title, author credit, sign or print drawn on the artwork
            if not meaningful(text) and not (in_balloon and re.search(r"[…！？!?]", text)):
                continue    # stray marks from speed lines, screentone or panel borders
            if not in_balloon and confidence < 0.6 and len(text) <= 2:
                continue
            found.append(FoundDialogue(outline, text, vertical, confidence, in_balloon, float(glyph), drawn))
            boxes.append(polygon_box(outline))
        return [found[i] for i in reading_order(boxes)]


def read_region(finder: DialogueFinder, image: np.ndarray, points) -> str:
    """Text inside one hand-drawn region, detected at the page's own scale."""
    _blocks, lines, _mask = finder.detect(image)
    outline = np.array(points, np.float32).reshape(-1, 1, 2)
    inside = [quad for quad, _score in lines
              if cv2.pointPolygonTest(outline, tuple(map(float, quad.mean(axis=0))), False) >= 0]
    if not inside:
        return ""
    text, _vertical, confidence = finder.read_group(image, inside)
    if finder.manga_reader([text]) is not None:
        text, _vertical, _confidence = finder.read_group(
            image, inside, default_vertical=_vertical, reader="manga", checked=(text, confidence)
        )
    return text


_shared: DialogueFinder | None = None
_shared_lock = threading.Lock()


def shared_finder() -> DialogueFinder:
    """Load the models once per process (about a second), then reuse them."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = DialogueFinder()
        return _shared


def image_to_bgr(data: bytes) -> np.ndarray:
    array = np.frombuffer(data, np.uint8)
    image = cv2.imdecode(array, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("无法读取这一页的图片。")
    return image
