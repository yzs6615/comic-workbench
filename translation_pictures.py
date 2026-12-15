"""Pictures of the page round lines of a translation batch, for a model that can see.

Each picture shows one line's region outlined on the page, with enough of the artwork round it to
tell speech from a monologue, a sign or a shirt's print. Pictures are JPEG data URLs.
"""

import base64

import cv2
import numpy as np

REACH = 0.8                 # the picture reaches this many region sizes beyond the region each way
MIN_REACH = 160             # and at least this many pixels
MIN_MARGIN = 24             # the region always keeps at least this much artwork round it
MAX_SPAN = 0.6              # a picture never spans more than this share of the page's width or height
MAX_SHARE = 0.4             # nor covers more than this share of its area: past that it is not sent at all
MAX_SIDE = 1024             # longer pictures are scaled down (the model scales them to ~1300² anyway)
OUTLINE = (40, 92, 200)     # BGR: the orange the editor draws regions in
QUALITY = 85


def region_pictures(project, ids) -> list[tuple[int, str]]:
    """(id, data URL) for each line in ids that still has a region on a readable page, in order."""
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return []
    found = {}
    for page in project.pages():
        for bubble in project.bubbles(page.id):
            if bubble.id in wanted:
                found[bubble.id] = (page.id, bubble)
    pages, pictures = {}, []
    for identifier in wanted:
        if identifier not in found:
            continue
        page_id, bubble = found[identifier]
        if page_id not in pages:
            data = project.image_bytes(page_id)
            pages[page_id] = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
        image = pages[page_id]
        points = getattr(bubble, "points", None)
        if image is None or not points or len(points) < 3:
            continue
        picture = region_picture(image, points)
        if picture is not None:
            pictures.append((identifier, picture))
    return pictures


def _span(lo: float, hi: float, reach: float, size: int) -> tuple[int, int]:
    """One axis of the picture: the region plus ``reach`` each way, kept within MAX_SPAN of the page
    (but never closer to the region than MIN_MARGIN), shifted inside the page instead of clipped."""
    lo, hi = max(0.0, float(lo)), min(float(size), float(hi))
    wanted = (hi - lo) + 2 * reach
    allowed = max((hi - lo) + 2 * MIN_MARGIN, MAX_SPAN * size)
    length = min(wanted, allowed, float(size))
    start = (lo + hi - length) / 2
    start = min(max(0.0, start), size - length)
    return int(np.floor(start)), int(np.ceil(start + length))


def crop_box(width: int, height: int, points) -> tuple[int, int, int, int] | None:
    """The part of the page a region's picture shows, or None when that would be (nearly) the whole page.

    The picture is promised to be local: it reaches round the region for context, but never spans more
    than MAX_SPAN of either side nor MAX_SHARE of the page. A region so large that even a tight crop
    breaks that is not pictured at all (its text still goes)."""
    outline = np.asarray(points, np.float32).reshape(-1, 2)
    x0, y0 = outline.min(axis=0)
    x1, y1 = outline.max(axis=0)
    reach = max(MIN_REACH, REACH * max(x1 - x0, y1 - y0))
    cx0, cx1 = _span(x0, x1, reach, width)
    cy0, cy1 = _span(y0, y1, reach, height)
    cx0, cy0, cx1, cy1 = max(0, cx0), max(0, cy0), min(width, cx1), min(height, cy1)
    if cx1 - cx0 < 2 or cy1 - cy0 < 2:
        return None
    if (cx1 - cx0) * (cy1 - cy0) > MAX_SHARE * width * height:
        return None
    return cx0, cy0, cx1, cy1


def region_picture(image: np.ndarray, points) -> str | None:
    """One region outlined, with the artwork round it, as a JPEG data URL (None: not sent)."""
    height, width = image.shape[:2]
    outline = np.asarray(points, np.float32).reshape(-1, 2)
    box = crop_box(width, height, outline)
    if box is None:
        return None
    cx0, cy0, cx1, cy1 = box
    crop = image[cy0:cy1, cx0:cx1].copy()
    scale = min(1.0, MAX_SIDE / max(crop.shape[:2]))
    if scale < 1.0:
        crop = cv2.resize(crop, (max(1, round(crop.shape[1] * scale)), max(1, round(crop.shape[0] * scale))),
                          interpolation=cv2.INTER_AREA)
    ring = np.round((outline - (cx0, cy0)) * scale).astype(np.int32)
    cv2.polylines(crop, [ring], True, OUTLINE, max(2, round(max(crop.shape[:2]) / 400)), cv2.LINE_AA)
    ok, encoded = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, QUALITY])
    if not ok:
        return None
    return "data:image/jpeg;base64," + base64.b64encode(encoded.tobytes()).decode("ascii")
