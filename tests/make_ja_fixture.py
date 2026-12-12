"""Draw the synthetic Japanese manga pages in tests/fixtures, each with known dialogue.

ja-vertical-page.png   plain vertical balloons and one horizontal caption
ja-joined-page.png     joined balloons, a sentence break inside one balloon, furigana, and the
                       marks vertical text sets sideways (ー 〜 …) next to upright 「！」 and 「く」
ja-marks-page.png      vertical brackets 「」（） and small kana (じゃ, しよぉ) beside full-size ones
ja-leak-page.png       a balloon whose border has a gap onto a white shirt, an author credit lettered
                       large and sideways on the artwork, and a small chapter caption in the margin
"""
import sys
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lettering_fonts import qt_family, register_fonts  # noqa: E402

# (bubble rect, columns right-to-left, tail)
BUBBLES = [
    ((560, 70, 250, 330), ["まだ終わって", "ないよ！"], ((600, 380), (560, 450), (650, 392))),
    ((110, 110, 220, 300), ["行こうか", "先輩"], ((290, 360), (340, 430), (250, 390))),
    ((520, 700, 300, 340), ["どうして", "ここに", "いるの？"], ((560, 1000), (500, 1080), (600, 1020))),
]
HORIZONTAL = ((120, 1010, 300, 90), "ちょっと待って")


# Marks that vertical typesetting turns a quarter turn; small kana sit top right of their cell.
SIDEWAYS = set("ー〜…")
SMALL = set("ぁぃぅぇぉっゃゅょァィゥェォッャュョ")
# Brackets have their own vertical forms, drawn as ┐ └ ︵ ︶.
VERTICAL_FORMS = {"「": "﹁", "」": "﹂", "『": "﹃", "』": "﹄", "（": "︵", "）": "︶"}


def draw_column(p: QPainter, metrics: QFontMetricsF, cx: float, top: float, step: float, text: str):
    for i, ch in enumerate(text):
        cy = top + i * step + step / 2
        if ch in SIDEWAYS:
            p.save()
            p.translate(cx, cy)
            p.rotate(90)
            p.drawText(QPointF(-metrics.horizontalAdvance(ch) / 2, (metrics.ascent() - metrics.descent()) / 2), ch)
            p.restore()
            continue
        ch = VERTICAL_FORMS.get(ch, ch)
        dx, dy = (step * 0.12, -step * 0.12) if ch in SMALL else (0.0, 0.0)
        p.drawText(QPointF(cx - metrics.horizontalAdvance(ch) / 2 + dx,
                           cy + (metrics.ascent() - metrics.descent()) / 2 + dy), ch)


def joined_page(out: Path):
    QApplication.instance() or QApplication([])
    register_fonts()
    img = QImage(900, 1280, QImage.Format.Format_RGB32)
    img.fill(QColor("#ffffff"))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    ink = QColor("#111111")
    p.setPen(QPen(ink, 5))
    for r in (QRectF(40, 40, 820, 560), QRectF(40, 630, 400, 610), QRectF(470, 630, 390, 610)):
        p.drawRect(r)
    font = QFont(qt_family("Noto Sans CJK JP"))
    font.setPixelSize(34)
    font.setWeight(QFont.Weight.Bold)
    metrics = QFontMetricsF(font)
    step = 40

    def balloon(path: QPainterPath):
        p.setPen(QPen(ink, 4))
        p.setBrush(QColor("#ffffff"))
        p.drawPath(path)
        p.setPen(ink)
        p.setFont(font)

    # Two balloons drawn as one shape: the border is gone where they overlap.
    joined = QPainterPath()
    joined.addEllipse(QRectF(500, 70, 270, 380))
    other = QPainterPath()
    other.addEllipse(QRectF(250, 150, 270, 320))
    joined = joined.united(other)
    balloon(joined)
    for x, text in ((658, "ゲームの"), (612, "発売日だ！")):
        draw_column(p, metrics, x, 160, step, text)
    for x, text in ((408, "よく眠れ"), (362, "そう〜")):
        draw_column(p, metrics, x, 230, step, text)

    # One balloon, two sentences: a wider gap between columns, no second balloon.
    single = QPainterPath()
    single.addEllipse(QRectF(500, 700, 340, 420))
    balloon(single)
    for x, text in ((745, "あの〜"), (680, "話して"), (634, "ください")):
        draw_column(p, metrics, x, 830, step, text)

    # Furigana beside the first two kanji.
    ruby_balloon = QPainterPath()
    ruby_balloon.addEllipse(QRectF(80, 720, 330, 400))
    balloon(ruby_balloon)
    draw_column(p, metrics, 268, 820, step, "可愛い")
    draw_column(p, metrics, 216, 820, step, "ですね")
    ruby = QFont(font)
    ruby.setPixelSize(14)
    ruby_metrics = QFontMetricsF(ruby)
    p.setFont(ruby)
    draw_column(p, ruby_metrics, 296, 822, 26, "かわい")
    p.end()
    out.parent.mkdir(parents=True, exist_ok=True)
    assert img.save(str(out))
    print(out)


def marks_page(out: Path):
    QApplication.instance() or QApplication([])
    register_fonts()
    img = QImage(900, 700, QImage.Format.Format_RGB32)
    img.fill(QColor("#ffffff"))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    ink = QColor("#111111")
    p.setPen(QPen(ink, 5))
    p.drawRect(QRectF(40, 40, 820, 620))
    font = QFont(qt_family("Noto Sans CJK JP"))
    font.setPixelSize(34)
    font.setWeight(QFont.Weight.Bold)
    metrics = QFontMetricsF(font)
    step = 40
    # Columns half a character apart, as lettered in print.
    for rect, columns, top in (((470, 80, 360, 480), [(740, "もしかして"), (686, "「バイト」で"), (632, "何か…？")], 170),
                               ((80, 90, 360, 500), [(310, "じゃあ"), (256, "練習しよぉ〜"), (202, "（ほんと）")], 170)):
        path = QPainterPath()
        path.addEllipse(QRectF(*rect))
        p.setPen(QPen(ink, 4))
        p.setBrush(QColor("#ffffff"))
        p.drawPath(path)
        p.setPen(ink)
        p.setFont(font)
        for x, text in columns:
            draw_column(p, metrics, x, top, step, text)
    p.end()
    out.parent.mkdir(parents=True, exist_ok=True)
    assert img.save(str(out))
    print(out)


def leak_page(out: Path):
    QApplication.instance() or QApplication([])
    register_fonts()
    img = QImage(900, 1100, QImage.Format.Format_RGB32)
    img.fill(QColor("#ffffff"))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    ink = QColor("#111111")
    # One panel of flat grey artwork.
    p.setPen(QPen(ink, 5))
    p.setBrush(QColor("#a8a8a8"))
    p.drawRect(QRectF(40, 40, 820, 960))
    font = QFont(qt_family("Noto Sans CJK JP"))
    font.setPixelSize(34)
    font.setWeight(QFont.Weight.Bold)
    metrics = QFontMetricsF(font)

    def balloon(rect, columns, top):
        p.setPen(QPen(ink, 4))
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(*rect))
        p.setPen(ink)
        p.setFont(font)
        for x, text in columns:
            draw_column(p, metrics, x, top, 40, text)

    balloon((560, 80, 260, 330), [(714, "まさか"), (666, "本当に？")], 160)
    # A white shirt below the second balloon, joined to it through a gap in the balloon's border.
    shirt = QPolygonF([QPointF(*pt) for pt in ((170, 470), (400, 470), (450, 560), (470, 760),
                                               (380, 740), (330, 640), (250, 700), (150, 760), (140, 560))])
    p.setPen(QPen(ink, 4))
    p.setBrush(QColor("#ffffff"))
    p.drawPolygon(shirt)
    balloon((150, 120, 260, 330), [(304, "そんな"), (256, "感じかな")], 190)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRect(QRectF(262, 440, 36, 40))
    # The author's credit on the artwork, lettered large and sideways.
    credit = QFont(font)
    credit.setPixelSize(64)
    p.setFont(credit)
    p.setPen(ink)
    p.drawText(QRectF(520, 820, 320, 90), Qt.AlignmentFlag.AlignCenter, "星野ペン")
    # The chapter caption in the margin below the panel.
    caption = QFont(font)
    caption.setPixelSize(26)
    p.setFont(caption)
    p.drawText(QPointF(50, 1050), "第１話　はじまり")
    p.end()
    out.parent.mkdir(parents=True, exist_ok=True)
    assert img.save(str(out))
    print(out)


def main(out: Path):
    app = QApplication.instance() or QApplication([])
    register_fonts()
    img = QImage(900, 1280, QImage.Format.Format_RGB32)
    img.fill(QColor("#ffffff"))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    ink = QColor("#111111")
    # panels with some screentone so the page is not trivially white
    p.setPen(QPen(ink, 5))
    p.setBrush(Qt.BrushStyle.NoBrush)
    panels = [QRectF(40, 40, 820, 600), QRectF(40, 670, 400, 570), QRectF(470, 670, 390, 570)]
    for r in panels:
        p.drawRect(r)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#9a9a9a"))
    for y in range(48, 230, 9):
        for x in range(48, 856, 9):
            p.drawEllipse(QPointF(x + (4 if (y // 9) % 2 else 0), y), 2.0, 2.0)
    p.setPen(QPen(ink, 3))
    for i in range(40):
        p.drawLine(QPointF(60 + i * 9, 700), QPointF(240 + i * 2, 960))
    font = QFont(qt_family("Noto Sans CJK JP"))
    font.setPixelSize(34)
    font.setWeight(QFont.Weight.Bold)
    metrics = QFontMetricsF(font)
    for (x, y, w, h), columns, tail in BUBBLES:
        path = QPainterPath()
        path.addEllipse(QRectF(x, y, w, h))
        spike = QPainterPath()
        spike.addPolygon(QPolygonF([QPointF(*pt) for pt in tail]))
        path = path.united(spike)
        p.setPen(QPen(ink, 4))
        p.setBrush(QColor("#ffffff"))
        p.drawPath(path)
        p.setPen(ink)
        p.setFont(font)
        step, gap = 38, 46
        centre_x = x + w / 2 + (len(columns) - 1) * gap / 2
        longest = max(len(c) for c in columns)
        top = y + h / 2 - longest * step / 2
        for ci, column in enumerate(columns):
            cx = centre_x - ci * gap
            for i, ch in enumerate(column):
                p.drawText(QPointF(cx - metrics.horizontalAdvance(ch) / 2, top + metrics.ascent() + i * step), ch)
    (x, y, w, h), line = HORIZONTAL
    p.setPen(QPen(ink, 4))
    p.setBrush(QColor("#ffffff"))
    p.drawRoundedRect(QRectF(x, y, w, h), 30, 30)
    p.setPen(ink)
    small = QFont(font)
    small.setPixelSize(30)
    p.setFont(small)
    p.drawText(QRectF(x, y, w, h), Qt.AlignmentFlag.AlignCenter, line)
    p.end()
    out.parent.mkdir(parents=True, exist_ok=True)
    assert img.save(str(out))
    print(out)


if __name__ == "__main__":
    folder = Path(__file__).resolve().parent / "fixtures"
    main(folder / "ja-vertical-page.png")
    joined_page(folder / "ja-joined-page.png")
    marks_page(folder / "ja-marks-page.png")
    leak_page(folder / "ja-leak-page.png")
