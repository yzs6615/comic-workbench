"""Dialogue as large as the original lettering it replaces, and running the same way.

Chapters found before the dialogue finder recorded the original's size started every line at the 24 px
default, often two thirds of what the page's own lettering measures, and in lines whatever the original did.
This measures the original lettering inside each region again, so its size and direction can be set from it.
"""

import cv2
import numpy as np

from auto_dialogue import DialogueFinder, lettering_pixels, quad_glyph


def _lines(finder, image_data: bytes):
    image = cv2.imdecode(np.frombuffer(image_data, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        return None
    _blocks, lines, _mask = finder.detect(image)
    return [quad for quad, _score in lines]


def _inside(points, centre) -> bool:
    return cv2.pointPolygonTest(np.asarray(points, np.float32).reshape(-1, 1, 2), centre, False) >= 0


def directions(finder, image_data: bytes, outlines: dict[int, list]) -> dict[int, str]:
    """For each region with original lettering inside: "vertical" or "horizontal", as the original runs.

    The finder's own rule: each line votes by its shape, a tie goes vertical, and a region of square lines
    only (a lone ！ or …) goes with the page.
    """
    quads = _lines(finder, image_data) if outlines else None
    if not quads:
        return {}
    votes = [DialogueFinder.orientation(q) for q in quads]
    known = [v for v in votes if v is not None]
    page = sum(known) * 2 >= len(known) if known else True
    found = {}
    for region, points in outlines.items():
        inside = [v for q, v in zip(quads, votes) if _inside(points, tuple(map(float, q.mean(axis=0))))]
        if not inside:
            continue
        sure = [v for v in inside if v is not None]
        vertical = sum(sure) * 2 >= len(sure) if sure else page
        found[region] = "vertical" if vertical else "horizontal"
    return found


def measure(finder, image_data: bytes, outlines: dict[int, list]) -> dict[int, int]:
    """For each region (id → outline): the size matching the original lettering inside it, when there is any."""
    image = cv2.imdecode(np.frombuffer(image_data, np.uint8), cv2.IMREAD_COLOR)
    if image is None or not outlines:
        return {}
    _blocks, lines, _mask = finder.detect(image)
    found = [(tuple(map(float, quad.mean(axis=0))), quad_glyph(quad)) for quad, _score in lines]
    sizes = {}
    for region, points in outlines.items():
        outline = np.asarray(points, np.float32).reshape(-1, 1, 2)
        widths = [width for centre, width in found if cv2.pointPolygonTest(outline, centre, False) >= 0]
        size = lettering_pixels(float(np.median(widths))) if widths else None
        if size:
            sizes[region] = size
    return sizes
