"""Where a translator's note goes: blank paper outside the panel frames, as near its line as can be.

A scanlation prints the note to a pun in the page's margin or a gutter, small, so the joke inside the
balloon stays the translation's own. The paper outside the frames is the blank that reaches the page
edge: blank inside a panel is fenced off by the panel's border. Only when no such paper is left is
any blank of the page taken.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import ceil

import cv2
import numpy as np

NOTE_SHARE = 0.6        # a note is lettered at this share of the page's dialogue size
SMALLEST_SHARE = 0.38   # and never smaller than this share, so it stays readable
LEAST_PIXELS = 11
LINE_HEIGHT = 1.45      # the box allows this many sizes per line
INK_BELOW_PAPER = 32    # darker than the paper by this much is ink (lines, tone dots, lettering)
WIDTHS = (0.86, 0.66, 0.5, 0.36, 0.26)   # shares of the page width tried for a box
LEAST_COLUMNS = 6       # never a box narrower than this many characters
EDGE_SHARE = 0.02       # kept clear along the page's edge, as a share of its shorter side


@dataclass(frozen=True)
class NoteBox:
    x: int
    y: int
    width: int
    height: int
    size: int
    outside: bool       # on paper outside the frames (else on blank paper inside one)


def note_text(note: str) -> str:
    """The note as printed: marked 注 unless the model already marked it."""
    note = " ".join(note.split())
    return note if note.startswith(("注", "译注", "譯注", "※")) else f"注：{note}"


def note_size(dialogue_sizes) -> tuple[int, int]:
    """(largest, smallest) lettering size for a note, from the sizes of the page's dialogue."""
    sizes = sorted(s for s in dialogue_sizes if s > 0)
    middle = sizes[len(sizes) // 2] if sizes else 32
    return max(LEAST_PIXELS, round(middle * NOTE_SHARE)), max(LEAST_PIXELS, round(middle * SMALLEST_SHARE))


def blank_paper(gray: np.ndarray, size: int, avoid=()) -> tuple[np.ndarray, np.ndarray] | None:
    """(blank paper outside the frames, any blank paper) as masks; None for a page with no paper.

    Blank keeps a gap of about half a character from every stroke, and from the boxes in avoid
    (x, y, w, h: other lettering already on the page).
    """
    height, width = gray.shape
    band = max(2, round(min(height, width) * 0.02))
    edge = np.concatenate([gray[:band].ravel(), gray[-band:].ravel(), gray[:, :band].ravel(), gray[:, -band:].ravel()])
    paper = float(np.percentile(edge, 75))
    if paper < 170:
        return None
    ink = (gray < paper - INK_BELOW_PAPER).astype(np.uint8)
    for x, y, w, h in avoid:
        x0, y0 = max(0, int(x)), max(0, int(y))
        ink[y0:max(y0, int(ceil(y + h))), x0:max(x0, int(ceil(x + w)))] = 1
    gap = max(3, round(size * 0.5))
    near = cv2.dilate(ink, cv2.getStructuringElement(cv2.MORPH_RECT, (2 * gap + 1, 2 * gap + 1)))
    blank = near == 0
    count, labels = cv2.connectedComponents(blank.astype(np.uint8), connectivity=4)
    # Label 0 is the strokes and their gap; every other label is one stretch of blank paper.
    reached = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    reached = reached[reached > 0]
    outside = np.isin(labels, reached) & blank
    # Off the page's own edge too: trimming in print takes a little of it.
    edge = max(gap, round(min(height, width) * EDGE_SHARE))
    for mask in (outside, blank):
        mask[:edge], mask[-edge:], mask[:, :edge], mask[:, -edge:] = False, False, False, False
    return outside, blank


def _fits(mask: np.ndarray, w: int, h: int) -> np.ndarray:
    """For every top-left corner, whether a w × h box there lies wholly on the mask."""
    holes = cv2.integral((~mask).astype(np.uint8))
    return (holes[h:, w:] - holes[:-h, w:] - holes[h:, :-w] + holes[:-h, :-w]) == 0


def _box(text: str, size: int, width: int) -> tuple[int, int]:
    columns = max(1, width // size)
    lines = ceil(len(text) / columns)
    used = min(width, size * min(len(text), columns))
    return used + size // 2, round(lines * size * LINE_HEIGHT) + size // 2


def _nearest(fits: np.ndarray, w: int, h: int, target) -> tuple[float, int, int] | None:
    ys, xs = np.nonzero(fits)
    if not len(xs):
        return None
    left, top, right, bottom = target
    dx = np.maximum(0, np.maximum(left - (xs + w), xs - right))
    dy = np.maximum(0, np.maximum(top - (ys + h), ys - bottom))
    # Level with the line and centred on it reads as belonging to it.
    off = np.abs(xs + w / 2 - (left + right) / 2) * 0.15
    score = np.hypot(dx, dy) + off
    best = int(np.argmin(score))
    return float(score[best]), int(xs[best]), int(ys[best])


def place_note(gray: np.ndarray, target, text: str, sizes: tuple[int, int], avoid=()) -> NoteBox | None:
    """The box for this note text near target (left, top, right, bottom of its line); None if none fits.

    The largest size that fits outside the frames within reach of the line wins; failing that, the
    nearest place outside the frames however far. Blank paper inside a frame only when there is no
    paper outside them at all.
    """
    largest, smallest = sizes
    height, width = gray.shape
    reach = 0.45 * height
    steps = sorted({largest, round((largest + smallest) / 2), smallest}, reverse=True)
    for inside_too in (False, True):
        fallback = None
        for size in steps:
            masks = blank_paper(gray, size, avoid)
            if masks is None:
                return None
            mask = masks[1] if inside_too else masks[0]
            best = None
            for share in WIDTHS:
                box_w, box_h = _box(text, size, max(size * LEAST_COLUMNS, round(width * share)))
                if box_w >= width or box_h >= height:
                    continue
                hit = _nearest(_fits(mask, box_w, box_h), box_w, box_h, target)
                if hit and (best is None or hit[0] < best[0]):
                    best = (hit[0], NoteBox(hit[1], hit[2], box_w, box_h, size, not inside_too))
            if best is None:
                continue
            if best[0] <= reach:
                return best[1]
            fallback = fallback or best[1]
        if fallback is not None:
            return fallback
    return None


CAPTION_REACH = 0.3     # blank paper within this share of the lettering's length counts as beside it
CAPTION_REACH_SIZES = 4  # or within this many caption sizes, for short lettering
CAPTION_WIDTHS = (1.0, 0.7, 0.45)   # shares of the lettering's own width tried for a caption box


def place_caption(gray: np.ndarray, target, text: str, sizes: tuple[int, int], avoid=()) -> NoteBox:
    """The box for the translation of lettering drawn on the artwork (target: left, top, right, bottom).

    Beside it, never over it: blank paper, in a panel or outside the frames, within reach of it is best;
    else the side of it with the least drawing under the box, where the caption's white edge keeps it
    readable. text: what is translated, for the box's length. avoid: (x, y, w, h) of other lettering.
    """
    height, width = gray.shape
    left, top, right, bottom = target
    largest, smallest = sizes
    reach = max(CAPTION_REACH * max(right - left, bottom - top), CAPTION_REACH_SIZES * largest)
    shield = [*avoid, (left, top, right - left, bottom - top)]
    panel = panel_of(gray, target)
    for size in sorted({largest, round((largest + smallest) / 2), smallest}, reverse=True):
        masks = blank_paper(gray, size, shield)
        if masks is None:
            break
        # Paper in its own panel, or outside the frames: never in the next panel over.
        paper = masks[1] if panel is None else masks[0] | (masks[1] & panel)
        best = None
        for share in CAPTION_WIDTHS:
            box_w, box_h = _box(text, size, max(size * LEAST_COLUMNS, round((right - left) * share)))
            if box_w >= width or box_h >= height:
                continue
            hit = _nearest(_fits(paper, box_w, box_h), box_w, box_h, target)
            if hit and (best is None or hit[0] < best[0]):
                best = (hit[0], NoteBox(hit[1], hit[2], box_w, box_h, size, False))
        if best is not None and best[0] <= reach:
            return best[1]
    return _on_drawing(gray, target, text, largest, avoid, panel)


def panel_of(gray: np.ndarray, target) -> np.ndarray | None:
    """The panel round the middle of target as a mask: all that the paper reaching the page's edge (the
    margins and gutters) fences off there. None when that cannot be told: no paper, or no gutters."""
    height, width = gray.shape
    band = max(2, round(min(height, width) * 0.02))
    edge = np.concatenate([gray[:band].ravel(), gray[-band:].ravel(), gray[:, :band].ravel(), gray[:, -band:].ravel()])
    paper = float(np.percentile(edge, 75))
    if paper < 170:
        return None
    ink = cv2.dilate((gray < paper - INK_BELOW_PAPER).astype(np.uint8), np.ones((3, 3), np.uint8))
    blank = (ink == 0).astype(np.uint8)
    _count, labels = cv2.connectedComponents(blank, connectivity=4)
    reached = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    outside = np.isin(labels, reached[reached > 0]) & (blank > 0)
    _count, panels = cv2.connectedComponents((~outside).astype(np.uint8), connectivity=8)
    left, top, right, bottom = target
    x = int(min(max((left + right) / 2, 0), width - 1))
    y = int(min(max((top + bottom) / 2, 0), height - 1))
    label = panels[y, x]
    if label == 0:
        return None
    mask = panels == label
    return None if mask.mean() > PANEL_MOST else mask


PANEL_MOST = 0.8        # a "panel" this much of the page is no panel: the page has no gutters to tell


def _on_drawing(gray: np.ndarray, target, text: str, size: int, avoid, panel=None) -> NoteBox:
    """Below, above, right or left of target: the side clear of other lettering with the least ink,
    inside its own panel where that is known."""
    height, width = gray.shape
    left, top, right, bottom = target
    box_w, box_h = _box(text, size, max(size * LEAST_COLUMNS, round(right - left)))
    box_w, box_h = min(box_w, width - 2), min(box_h, height - 2)
    gap = max(4, size // 3)
    edge = max(1, round(min(height, width) * EDGE_SHARE))
    # Each side: centred on the lettering first, then flush with either end of it.
    across = [(left + right - box_w) / 2, left, right - box_w]
    down = [(top + bottom - box_h) / 2, top, bottom - box_h]
    sides = ([(x, bottom + gap) for x in across] + [(x, top - gap - box_h) for x in across]
             + [(right + gap, y) for y in down] + [(left - gap - box_w, y) for y in down])
    ink = gray < 128
    blocked = [(left, top, right - left, bottom - top), *avoid]
    best = None
    for order, (x, y) in enumerate(sides):
        x = int(round(min(max(x, edge), width - edge - box_w)))
        y = int(round(min(max(y, edge), height - edge - box_h)))
        covered = sum(_shared(x, y, box_w, box_h, *box) for box in blocked) / (box_w * box_h)
        if panel is not None:
            covered += 1 - float(panel[y:y + box_h, x:x + box_w].mean())
        score = 10 * covered + float(ink[y:y + box_h, x:x + box_w].mean()) + 0.01 * order
        if best is None or score < best[0]:
            best = (score, NoteBox(x, y, box_w, box_h, size, False))
    return best[1]


def _shared(x, y, w, h, bx, by, bw, bh) -> float:
    return max(0.0, min(x + w, bx + bw) - max(x, bx)) * max(0.0, min(y + h, by + bh) - max(y, by))


def place_captions(gray: np.ndarray, found, existing=(), existing_sizes=()) -> list:
    """found, each piece of lettering on the artwork (artwork) given the box its translation goes in.

    found: FoundDialogue of one page; existing: (left, top, right, bottom) of regions already there,
    existing_sizes: their lettering sizes. Each caption keeps clear of all the lettering and of the
    captions placed before it. The lettering's own outline is kept to its panel.
    """
    from dataclasses import replace

    from auto_dialogue import lettering_pixels, polygon_box

    if not any(getattr(item, "artwork", False) for item in found):
        return list(found)
    sizes = note_size([*existing_sizes, *(lettering_pixels(item.glyph) or 0 for item in found if not item.artwork)])
    taken = [(x0, y0, x1 - x0, y1 - y0) for x0, y0, x1, y1 in
             [*existing, *(polygon_box(item.points) for item in found)]]
    placed = []
    for item in found:
        if not item.artwork:
            placed.append(item)
            continue
        x0, y0, x1, y1 = polygon_box(item.points)
        own = (x0, y0, x1 - x0, y1 - y0)
        panel = panel_of(gray, (x0, y0, x1, y1))
        points = (_kept_to(item.points, panel) if panel is not None else None) or item.points
        target = polygon_box(points)
        spot = place_caption(gray, target, item.text, sizes, [box for box in taken if box != own])
        beside = [(float(spot.x), float(spot.y)), (float(spot.x + spot.width), float(spot.y)),
                  (float(spot.x + spot.width), float(spot.y + spot.height)), (float(spot.x), float(spot.y + spot.height))]
        placed.append(replace(item, points=points, beside=beside, caption_size=spot.size))
        taken.append((spot.x, spot.y, spot.width, spot.height))
    return placed


PANEL_KEEP = 0.6        # an outline clipped to its panel must keep this much of itself, or it stays as found


def _kept_to(points, panel: np.ndarray) -> list[tuple[float, float]] | None:
    """The outline cut back to the part inside panel (a slanted line's loose corners reach past its
    frame); None when that would lose too much of it, or changes nothing."""
    region = np.zeros(panel.shape, np.uint8)
    cv2.fillPoly(region, [np.round(np.asarray(points, np.float64)).astype(np.int32)], 1)
    whole = int(region.sum())
    kept = (region & panel.astype(np.uint8))
    if not whole or int(kept.sum()) >= whole or int(kept.sum()) < PANEL_KEEP * whole:
        return None
    contours, _ = cv2.findContours(kept, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    outline = cv2.approxPolyDP(max(contours, key=cv2.contourArea), 1.5, True)[:, 0]
    return [(float(x), float(y)) for x, y in outline] if len(outline) >= 3 else None


def decode_gray(data: bytes) -> np.ndarray:
    gray = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
    if gray is None:
        raise ValueError("无法读取页面图片。")
    return gray
