"""Synthetic stand-ins for the sample chapters in 样例/, which stays out of the repository.

样例/ holds real comic pages, so a clone has none of it. The tests that copied a chapter from there
copy one of these instead: pages drawn here from flat shapes and plain lettering, with the regions,
dialogue, roles, translations and chapter notes those tests check. Each is built on first use, once
per process, and never changed after: a test copies it before opening it, as it copied the sample.

    rehearsal_review()     样例/看图校对/排练场-看图校对.comicproj
                           one 1500×1320 page, seven lines: an off-panel voice, confirmed, hand-made and
                           machine translations, two untranslated lines left to the model's lettering
    rehearsal_variants()   样例/长短译文校对/排练场-长短译文.comicproj
                           one 530×608 page, two long hand translations with hand-made short versions
    benefit_night()        样例/独立拟声词图层/义演之夜-独立拟声词.comicproj
                           a 1140×852 dialogue storyboard (six strips under a title), an art page of
                           machine translations, and a third page
    locksmith_day()        样例/修锁铺的一天.comicproj
                           three storyboard pages (720×222, 720×670, 720×222) and the chapter's notes
    emphasis_reply()       样例/WorkBuddy句内强调/WorkBuddy首次回复.json
                           a WorkBuddy first reply: fourteen translations, each with one emphasis quote

The pages are drawn with OpenCV, not Qt: the web backend's tests keep Qt in a thread of its own.

    .venv\\Scripts\\python.exe -X utf8 tests/sample_projects.py OUT   writes them all to OUT to look at
"""
from __future__ import annotations

import json
import math
import shutil
import sys
from dataclasses import replace
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np

if __name__ == "__main__":         # run as a script: the workbench's modules are one folder up
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from storage import Project  # noqa: E402

_folder: TemporaryDirectory | None = None


def _built(name: str) -> Path:
    """Where a sample is built: a folder of this process's own, removed when it exits."""
    global _folder
    if _folder is None:
        _folder = TemporaryDirectory(prefix="comic-workbench-samples-")
    return Path(_folder.name) / name


# -- drawing

FONT = cv2.FONT_HERSHEY_DUPLEX
INK = "#222222"


def _bgr(color: str) -> tuple[int, int, int]:
    value = int(color.lstrip("#"), 16)
    return value & 255, (value >> 8) & 255, value >> 16


def _canvas(width: int, height: int, color: str) -> np.ndarray:
    return np.full((height, width, 3), _bgr(color), np.uint8)


def _png(image: np.ndarray) -> bytes:
    ok, data = cv2.imencode(".png", image)
    assert ok
    return data.tobytes()


def _fixed(points) -> list[np.ndarray]:
    """Points to OpenCV's 4-bit fixed point, so outlines are drawn where the regions are."""
    return [np.round(np.asarray(points, np.float64) * 16).astype(np.int32)]


def _fill(image, points, color: str):
    cv2.fillPoly(image, _fixed(points), _bgr(color), cv2.LINE_AA, shift=4)


def _outline(image, points, color: str, thickness: int, closed=True):
    cv2.polylines(image, _fixed(points), closed, _bgr(color), thickness, cv2.LINE_AA, shift=4)


def rounded_rect(x: float, y: float, w: float, h: float, r: float, steps: int = 16) -> list[tuple[float, float]]:
    """A balloon's outline, clockwise from the top of its top-right corner."""
    points = []
    for cx, cy, start in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90),
                          (x + r, y + r, 180)):
        for i in range(steps + 1):
            angle = math.radians(start + 90 * i / steps)
            points.append((round(cx + r * math.cos(angle), 2), round(cy + r * math.sin(angle), 2)))
    return points


def ellipse(cx: float, cy: float, rx: float, ry: float, steps: int = 48, tail=None) -> list[tuple[float, float]]:
    """An oval balloon; ``tail`` is the tip of its tail, which replaces the outline point nearest it."""
    points = [(round(cx + rx * math.cos(2 * math.pi * i / steps), 2), round(cy + ry * math.sin(2 * math.pi * i / steps), 2))
              for i in range(steps)]
    if tail is not None:
        nearest = min(range(steps), key=lambda i: math.dist(points[i], tail))
        points[nearest] = tail
    return points


def _wrap(text: str, width: float, scale: float, thickness: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and cv2.getTextSize(trial, FONT, scale, thickness)[0][0] > width:
            lines.append(line)
            line = word
        else:
            line = trial
    return [*lines, line] if line else lines


def letter(image, text: str, box: tuple[float, float, float, float], scale: float, color: str = INK, thickness: int = 1):
    """The original's lettering: ``text`` in lines, centred in ``box`` (x, y, w, h)."""
    x, y, w, h = box
    lines = _wrap(text, w * 0.86, scale, thickness)
    height = cv2.getTextSize("Hg", FONT, scale, thickness)[0][1]
    gap = height * 0.9
    top = y + (h - (len(lines) * height + (len(lines) - 1) * gap)) / 2
    for i, line in enumerate(lines):
        width = cv2.getTextSize(line, FONT, scale, thickness)[0][0]
        baseline = top + height + i * (height + gap)
        cv2.putText(image, line, (round(x + (w - width) / 2), round(baseline)), FONT, scale, _bgr(color), thickness,
                    cv2.LINE_AA)


def balloon(image, points, tail=None, *, line: str = INK, thickness: int = 3):
    """A white balloon with its outline; ``tail`` is a triangle (base left, base right, tip) below it."""
    _fill(image, points, "#ffffff")
    _outline(image, points, line, thickness)
    if tail is not None:
        left, right, tip = tail
        _fill(image, [left, right, tip], "#ffffff")
        _outline(image, [left, tip, right], line, thickness, closed=False)


def _figure(image, x: float, y: float, hair: str, shirt: str, scale: float = 1.0):
    """Someone in the panel: shoulders and a head, enough for a page that is plainly a picture."""
    cv2.ellipse(image, (round(x), round(y + 190 * scale)), (round(150 * scale), round(120 * scale)), 0, 180, 360,
                _bgr(shirt), -1, cv2.LINE_AA)
    cv2.circle(image, (round(x), round(y)), round(70 * scale), _bgr("#e8c4a0"), -1, cv2.LINE_AA)
    cv2.ellipse(image, (round(x), round(y - 20 * scale)), (round(78 * scale), round(62 * scale)), 0, 180, 360,
                _bgr(hair), -1, cv2.LINE_AA)


def _panel(image, rect, wall: str, floor: str, band: str | None = None, band_height: int = 0):
    x1, y1, x2, y2 = rect
    cv2.rectangle(image, (x1, y1), (x2, y2), _bgr(wall), -1)
    cv2.rectangle(image, (x1, (y1 + 2 * y2) // 3), (x2, y2), _bgr(floor), -1)
    if band:
        cv2.rectangle(image, (x1, y1), (x2, y1 + band_height), _bgr(band), -1)
    cv2.rectangle(image, (x1, y1), (x2, y2), _bgr("#2b2b2b"), 3)


def storyboard(width: int, height: int, title: str, subtitle: str, rows, *, top: int, pitch: int, left: int,
               strip: int, scale: float) -> tuple[bytes, list[list[tuple[float, float]]]]:
    """A dialogue storyboard: a title, then each line in a white strip under its "speaker -> listener".

    Returns the page and each line's region: the strip's text area, ``strip`` tall from ``top`` down,
    ``pitch`` apart, ``left`` in from both sides."""
    image = _canvas(width, height, "#faf6ee")
    cv2.putText(image, title, (34, 66), cv2.FONT_HERSHEY_TRIPLEX, 1.2, _bgr("#1f3d36"), 2, cv2.LINE_AA)
    cv2.putText(image, subtitle, (34, 96), FONT, 0.55, _bgr("#333333"), 1, cv2.LINE_AA)
    regions = []
    for i, (speaker, listener, text) in enumerate(rows):
        y = top + i * pitch
        cv2.putText(image, f"{speaker} -> {listener}", (left - 14, y - 10), FONT, 0.55, _bgr("#3d6158"), 1, cv2.LINE_AA)
        frame = rounded_rect(left - 16, y - 3, width - 2 * (left - 16), strip + 6, 12, 6)
        _fill(image, frame, "#ffffff")
        _outline(image, frame, "#cfcfcf", 1)
        letter(image, text, (left, y, width - 2 * left, strip), scale, "#2a2a2a")
        regions.append([(left, y), (width - left, y), (width - left, y + strip), (left, y + strip)])
    return _png(image), regions


# -- building

def _add_lines(project: Project, page: int, regions, rows, *, font_size: int | None = None):
    """Each row (source, speaker, listener) as a region of ``page``, in reading order."""
    for points, (source, speaker, listener) in zip(regions, rows, strict=True):
        bubble = project.add_bubble(page, points)
        changes = dict(source=source, speaker=speaker, listener=listener)
        if font_size is not None:
            changes["font_size"] = font_size           # set by hand, as the samples' sizes were
        project.update_bubble(replace(bubble, **changes))


def _translate(project: Project, page: int, order: int, text: str, state: str, language: str = "zh-Hans"):
    bubble = project.bubbles(page)[order]
    return project.set_translation(bubble, text, state, language)


def _create(name: str) -> Project:
    path = _built(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    return Project.create(path)


# The rehearsal page's lines: source, speaker, listener, translation, its state.
REHEARSAL = [
    ("Stand by, both of you.", "", "", "", ""),
    ("You're really going to ask her?", "阿乔", "米娅", "你真要开口问她？", "confirmed"),
    ("Stay with me.", "米娅", "主管", "你陪我一块儿去。", "manual"),
    ("What if she says no?", "阿乔", "米娅", "她要是不肯呢？", "machine"),
    ("Could you put that in writing?", "米娅", "主管", "", ""),
    ("Could you put that in writing?", "阿乔", "米娅", "", ""),
    ("Bring me the ledger.", "主管", "米娅", "把账本拿来。", "confirmed"),
]
REHEARSAL_NOTES = {
    "reference_language": "zh-Hans",
    "synopsis": "剧院排练，即将接受检查。",
    "characters": [{"name": "米娅", "voice": "黑色齐耳短发，穿墨绿工作服。说话直接。"},
                   {"name": "阿乔", "voice": "铜色卷短发、芥黄条纹衫，爱开玩笑。"},
                   {"name": "主管", "voice": "银发盘起，戴眼镜，穿砖红背心。说话简练。"},
                   {"name": "任", "voice": "舞台调度。发布口令简短。"}],
    "relationships": [{"speaker": s, "listener": l, "relationship": r} for s, l, r in (
        ("阿乔", "米娅", "相熟的同事，经常互相打趣"), ("米娅", "阿乔", "放心开玩笑的好友"),
        ("米娅", "主管", "下属对严谨的上司"), ("阿乔", "主管", "晚辈第一次与上司正式沟通"))],
}


@cache
def rehearsal_review() -> Path:
    """Four panels, one page: an off-panel voice in a box (no tail), then six balloons over the cast.

    B1 off-panel and untranslated; B2 and B7 confirmed; B3 a hand translation with a hand-made short
    version; B4 a machine draft; B5 and B6 untranslated, their size left to the model's lettering.
    B2 (258×116) is low and wide, B7 (338×145) tall enough for columns. Every line is horizontal."""
    image = _canvas(1500, 1320, "#f5efe1")
    cv2.putText(image, "REHEARSAL", (36, 50), cv2.FONT_HERSHEY_TRIPLEX, 1.1, _bgr("#3a3a3a"), 2, cv2.LINE_AA)
    cv2.putText(image, "page 2", (1385, 48), FONT, 0.6, _bgr("#3a3a3a"), 1, cv2.LINE_AA)
    cv2.line(image, (32, 64), (1468, 64), _bgr("#cfc7b4"), 2, cv2.LINE_AA)
    _panel(image, (32, 80, 742, 686), "#3b3f52", "#6b4a35")
    for x in (40, 600):                                                    # curtains and a clock
        cv2.rectangle(image, (x, 84), (x + 110, 682), _bgr("#8c2f2f"), -1)
    cv2.circle(image, (680, 170), 55, _bgr("#d9cdb0"), -1, cv2.LINE_AA)
    cv2.circle(image, (680, 170), 55, _bgr("#2b2b2b"), 4, cv2.LINE_AA)
    _panel(image, (758, 80, 1468, 686), "#5a4a42", "#7a5a3a", "#cdbf9f", 132)
    _figure(image, 930, 420, "#b5562a", "#c9a227")
    _figure(image, 1290, 420, "#1d1d1d", "#2f4a44")
    _panel(image, (32, 702, 742, 1308), "#4a4f63", "#6b4a35", "#cdbf9f", 133)
    _figure(image, 300, 1010, "#b5562a", "#c9a227")
    _figure(image, 600, 1000, "#1d1d1d", "#2f4a44")
    _panel(image, (758, 702, 1468, 1308), "#5a4a42", "#7a5a3a", "#cdbf9f", 133)
    _figure(image, 900, 1040, "#b5562a", "#c9a227", .85)
    _figure(image, 1110, 1030, "#1d1d1d", "#2f4a44", .85)
    _figure(image, 1320, 1010, "#9a9a9a", "#8c3a2a", .9)

    voice = [(114, 132), (470, 132), (470, 218), (114, 218)]
    box = rounded_rect(105, 125, 375, 100, 8, 4)
    _fill(image, box, "#ffffff")
    _outline(image, box, "#333333", 3)
    boxes = [(802.95, 116, 258, 116), (1165.05, 87, 258, 145), (36.95, 738, 338, 116),
             (439.05, 709, 258, 145), (792.95, 738, 278, 116), (1125.05, 709, 338, 145)]
    regions = [voice]
    for x, y, w, h in boxes:
        points = rounded_rect(x, y, w, h, 32)
        regions.append(points)
        base = x + w * .4
        balloon(image, points, ((base - 14, y + h - 2), (base + 14, y + h - 2), (base + 4, y + h + 34)))
    for points, (source, *_rest) in zip(regions, REHEARSAL):
        xs, ys = zip(*points)
        letter(image, source, (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)), 0.85)

    project = _create("看图校对/排练场-看图校对.comicproj")
    try:
        page = project.add_page("排练场.png", _png(image)).id
        _add_lines(project, page, regions, [(s, sp, li) for s, sp, li, _t, _st in REHEARSAL], font_size=28)
        for order in (4, 5):                         # left to the model's lettering
            project.allow_model_lettering(project.bubbles(page)[order])
        for order, (_s, _sp, _li, text, state) in enumerate(REHEARSAL):
            if text:
                bubble = _translate(project, page, order, text, state)
                if state == "manual":
                    project.save_short_variant(bubble, "陪我去。", manual=True,
                                               expected=project.translation_variants(bubble))
        project.save_translation_metadata(REHEARSAL_NOTES)
        project.mark_scanned(page)
        return project.path
    finally:
        project.close()


@cache
def rehearsal_variants() -> Path:
    """Two long lines, each translated by hand (no language set) with a hand-made short version."""
    lines = [
        ("The poster says eight tonight, but the lighting desk clock is ten minutes fast. "
         "Which one am I supposed to trust?", "米娅", "阿乔",
         "海报上明明写着今晚八点准时开场，可灯光台的钟已经快了十分钟。你说，我到底该信哪一个？",
         "海报明明写着今晚八点开场，灯光台的钟却快十分钟。你说，信哪个？", 40),
        ("Watch the light by the door. The moment it goes out, I will hit PLAY and the whole house will hear it.",
         "阿乔", "米娅", "你看门口那盏灯。红灯一灭，我就会按下 PLAY，到时候全场的人都会听见。",
         "你看门口那盏红灯。一灭我就按 PLAY，全场都听得见。", 39),
    ]
    image = _canvas(530, 608, "#e9e4da")
    _panel(image, (12, 12, 518, 596), "#c9d3d9", "#9c8f7c")
    _figure(image, 150, 470, "#1d1d1d", "#2f4a44", .7)
    _figure(image, 390, 480, "#b5562a", "#c9a227", .7)
    regions = [ellipse(266, 171, 236, 105, tail=(94, 294)), ellipse(262, 463, 231, 98, tail=(24, 540))]
    for points, (source, *_rest) in zip(regions, lines):
        _fill(image, points, "#ffffff")
        _outline(image, points, INK, 3)
        xs, ys = zip(*points)
        letter(image, source, (min(xs) + 40, min(ys) + 20, max(xs) - min(xs) - 80, max(ys) - min(ys) - 40), 0.6)

    project = _create("长短译文校对/排练场-长短译文.comicproj")
    try:
        page = project.add_page("排练场的两句对白.png", _png(image)).id
        for points, (source, speaker, listener, full, short, size) in zip(regions, lines):
            bubble = project.add_bubble(page, points)
            bubble = replace(bubble, source=source, speaker=speaker, listener=listener, translation=full,
                             font_size=size)
            project.update_bubble(bubble)
            bubble = project.bubbles(page)[-1]
            project.save_short_variant(bubble, short, manual=True, expected=project.translation_variants(bubble))
        project.mark_scanned(page)
        return project.path
    finally:
        project.close()


NIGHT_STORYBOARD = [
    ("Vale", "Mia", "The council inspector wants the hall empty by six."),
    ("Mia", "Vale", "Even if we have a full house waiting outside?"),
    ("Vale", "Mia", "A full house is no use if the front door stays shut."),
    ("Jo", "Mia", "I counted forty tickets in the rain. Forty."),
    ("Mia", "Jo", "Keep the ink dry. We may need every name."),
    ("Jo", "Mia", "You say that like you already have a plan."),
]
NIGHT_ART = [
    ("Jo", "Mia", "The doors open in ten minutes.", "还有十分钟就开门了。"),
    ("Mia", "Jo", "Then we have ten minutes to find the key.", "那我们还有十分钟找钥匙。"),
    ("Vale", "Mia", "Nobody leaves the hall before the count.", "清点完之前，谁也不许离开大厅。"),
    ("Mia", "Vale", "Understood. I will keep the list.", "明白。名单我来管。"),
]


@cache
def benefit_night() -> Path:
    """Page 1: the storyboard, "Benefit Night" at (34, 30)–(270, 70) on a page with no frame round it, each
    "speaker -> listener" label 26 px above its strip, the six regions 50…1090 wide, 70 tall, 118 apart from
    y 156. Page 2: four balloons of machine translations (zh-Hans). Page 3: two more storyboard lines."""
    first, regions = storyboard(1140, 852, "Benefit Night", "Dialogue storyboard  /  1 of 3", NIGHT_STORYBOARD,
                                top=156, pitch=118, left=50, strip=70, scale=0.8)

    art = _canvas(1200, 1500, "#f5efe1")
    _panel(art, (30, 30, 1170, 740), "#3b3f52", "#6b4a35", "#cdbf9f", 170)
    _figure(art, 330, 480, "#b5562a", "#c9a227")
    _figure(art, 850, 470, "#1d1d1d", "#2f4a44")
    _panel(art, (30, 760, 1170, 1470), "#5a4a42", "#7a5a3a", "#cdbf9f", 170)
    _figure(art, 330, 1220, "#1d1d1d", "#2f4a44")
    _figure(art, 850, 1210, "#9a9a9a", "#8c3a2a")
    art_regions = []
    for x, y in ((70, 50), (640, 50), (70, 780), (640, 780)):
        points = rounded_rect(x, y, 460, 130, 32)
        art_regions.append(points)
        balloon(art, points, ((x + 180, y + 128), (x + 210, y + 128), (x + 200, y + 168)))
    for points, (_sp, _li, source, _text) in zip(art_regions, NIGHT_ART):
        xs, ys = zip(*points)
        letter(art, source, (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)), 0.95)

    later = [("Jo", "Mia", "The inspector is at the corner."), ("Mia", "Jo", "Then let him walk. No running to meet him.")]
    third, third_regions = storyboard(1140, 852, "Benefit Night", "Dialogue storyboard  /  3 of 3", later,
                                      top=156, pitch=118, left=50, strip=70, scale=0.8)

    project = _create("独立拟声词图层/义演之夜-独立拟声词.comicproj")
    try:
        page = project.add_page("01 义演之夜.png", first).id
        _add_lines(project, page, regions, [(text, speaker, listener) for speaker, listener, text in NIGHT_STORYBOARD])
        project.mark_scanned(page)
        page = project.add_page("02 义演之夜 · 漫画画面.png", _png(art)).id
        _add_lines(project, page, art_regions, [(source, speaker, listener) for speaker, listener, source, _t in NIGHT_ART])
        for order, (*_rest, text) in enumerate(NIGHT_ART):
            _translate(project, page, order, text, "machine")
        project.mark_scanned(page)
        page = project.add_page("03 义演之夜.png", third).id
        _add_lines(project, page, third_regions, [(text, speaker, listener) for speaker, listener, text in later])
        project.mark_scanned(page)
        return project.path
    finally:
        project.close()


LOCKSMITH_PAGES = [
    [("Chief", "Kai", "Take the red key.")],
    [("Ren", "Kai", "Anyone home?"), ("Ren", "Kai", "Look at this."), ("Kai", "Ren", "Sure thing, boss."),
     ("Kai", "Chief", "Sure thing, boss."), ("Chief", "Kai", "That's odd.")],
    [("Ren", "Kai", "The red key was a joke all along.")],
]
LOCKSMITH_NOTES = {
    "synopsis": "A comedy about a locksmith apprentice.",
    "chapter_summary": "Ren's prank goes wrong when the chief returns.",
    "reference_language": "zh-Hans",
    "characters": [{"name": "Chief", "voice": "formal"}, {"name": "Ren", "voice": "playful"},
                   {"name": "Mother", "voice": "quiet"}],
    "relationships": [{"speaker": "Kai", "listener": "Ren", "relationship": "childhood friends", "address": "老大"},
                      {"speaker": "Ren", "listener": "Kai", "relationship": "teasing", "address": "小凯"},
                      {"speaker": "Kai", "listener": "Chief", "relationship": "new apprentice to supervisor",
                       "address": "领班"}],
    "glossary": [{"source": "BOSS", "target": "老大"}, {"source": "red key", "target": "红钥匙"}],
}


@cache
def locksmith_day() -> Path:
    """Three storyboard pages, 720 wide: one line, five, one; "Look at this." confirmed as 你看。"""
    project = _create("修锁铺的一天.comicproj")
    try:
        for number, rows in enumerate(LOCKSMITH_PAGES, 1):
            height = 112 + 112 * len(rows) - 2
            image, regions = storyboard(720, height, "The Locksmith's Day", f"page {number} of 3",
                                        rows, top=112, pitch=112, left=40, strip=60, scale=0.7)
            page = project.add_page(f"第{number}页.png", image).id
            _add_lines(project, page, regions, [(text, speaker, listener) for speaker, listener, text in rows])
            if number == 2:
                _translate(project, page, 1, "你看。", "confirmed")
            project.mark_scanned(page)
        project.save_translation_metadata(LOCKSMITH_NOTES)
        return project.path
    finally:
        project.close()


# Fourteen lines of one page, each with the word WorkBuddy would stress: text, quote, speaker, listener.
EMPHASIS_LINES = [
    ("雨下了一整晚，票口的队伍还在。", "一整晚", "Jo", "Mia"),
    ("让他们先进来躲雨吧。", "躲雨", "Mia", "Jo"),
    ("消防通道必须一直空着。", "一直空着", "Vale", "Mia"),
    ("我已经把椅子都搬开了。", "都搬开了", "Mia", "Vale"),
    ("灯光台说备用灯泡只剩两个。", "两个", "Jo", "Mia"),
    ("两个就够撑到散场。", "撑到散场", "Mia", "Jo"),
    ("谁把后门的钥匙拿走了？", "后门", "Vale", "Jo"),
    ("在我口袋里，一直都在。", "口袋里", "Jo", "Vale"),
    ("开场前我会再点一遍人数。", "再点一遍", "Mia", "Vale"),
    ("点完直接来找我签字。", "签字", "Vale", "Mia"),
    ("你听，外面在鼓掌了。", "鼓掌", "Jo", "Mia"),
    ("那是雨声，不是掌声。", "雨声", "Mia", "Jo"),
    ("今晚总得有人相信会满座。", "满座", "Jo", "Mia"),
    ("那就由你来相信吧。", "由你", "Mia", "Jo"),
]


@cache
def emphasis_reply() -> Path:
    """WorkBuddy's first reply for a page of fourteen lines (ids 1…14): every line has one emphasis quote and
    no emphasis_cue or emphasis_rank, as the archived reply had."""
    rows = []
    for ident, (text, quote, speaker, listener) in enumerate(EMPHASIS_LINES, 1):
        friendly = "Vale" not in (speaker, listener)
        rows.append({"id": ident, "text": text, "speaker": speaker, "listener": listener, "lettering": {
            "tone": "随口打趣" if friendly else "公事公办", "style": "dialogue",
            "family": "ChillRoundF" if friendly else "Noto Sans CJK SC",
            "font_reason": "熟人之间的玩笑，用圆润字。" if friendly else "上下级之间的交代，用常规黑体。",
            "weight": "normal", "size_percent": 100, "emphasis": [{"quote": quote, "occurrence": 1}]}})
    path = _built("WorkBuddy句内强调/WorkBuddy首次回复.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"translations": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


SAMPLES = (rehearsal_review, rehearsal_variants, benefit_night, locksmith_day, emphasis_reply)


if __name__ == "__main__":
    out = Path(sys.argv[1])
    for build in SAMPLES:
        built = build()
        target = out / built.relative_to(_built(""))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(built, target)
        print(target)
