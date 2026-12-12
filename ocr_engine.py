"""Offline Windows OCR for an original page or a manually selected polygon."""

import asyncio
import math
import re
import sys
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPolygonF, QTransform


@dataclass(frozen=True)
class OcrLine:
    text: str
    points: list[tuple[float, float]]


# Windows inserts word separators between Han characters and punctuation.
_EAST_ASIAN = r"\u3000-\u303f\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uff01-\uff65"
_SPACED_GLYPHS = re.compile(rf"(?<=[{_EAST_ASIAN}]) +(?=[{_EAST_ASIAN}])")


def _engine_type():
    if sys.platform != "win32":
        raise RuntimeError("本机文字识别需要 Windows 10 或更新版本。")
    try:
        from winrt.windows.media.ocr import OcrEngine
    except ImportError as exc:
        raise RuntimeError("缺少 Windows 文字识别组件，请在工程目录执行 uv sync --frozen。") from exc
    return OcrEngine


def available_languages() -> dict[str, str]:
    """Installed OCR languages, keyed by BCP 47 tag; no network or downloads."""
    return {lang.language_tag: lang.display_name
            for lang in _engine_type().available_recognizer_languages}


def _prepare_image(image, points, limit):
    if image.isNull():
        raise ValueError("无法识别空图片。")
    bounds = image.rect()
    clip = None
    if points is not None:
        coords = [(float(x), float(y)) for x, y in points]
        if len(set(coords)) < 3 or not all(math.isfinite(v) for pt in coords for v in pt):
            raise ValueError("识别区域至少需要三个有效的轮廓点。")
        clip = QPainterPath()
        clip.addPolygon(QPolygonF([QPointF(*pt) for pt in coords]))
        clip.closeSubpath()
        bounds = clip.boundingRect().toAlignedRect().intersected(bounds)
        if bounds.isEmpty():
            raise ValueError("所选识别区域位于图片之外。")

    scale = min(1.0, limit / max(bounds.width(), bounds.height()))
    width = max(1, round(bounds.width() * scale))
    height = max(1, round(bounds.height() * scale))
    pixels = QImage(width, height, QImage.Format.Format_RGB32)
    if pixels.isNull():
        raise MemoryError("可用内存不足，请缩小识别区域后再试。")
    pixels.fill(Qt.GlobalColor.white)
    painter = QPainter(pixels)
    try:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, scale < 1)
        painter.scale(width / bounds.width(), height / bounds.height())
        painter.translate(-bounds.x(), -bounds.y())
        if clip is not None:
            painter.setClipPath(clip)
        # Explicit source and target rectangles always refer to raw image pixels.
        painter.drawImage(QRectF(bounds), image, QRectF(bounds))
    finally:
        painter.end()
    return pixels, bounds


def recognize(image: QImage, language: str, points=None) -> list[OcrLine]:
    """Return candidate lines in original image coordinates; call in a worker."""
    engine_type = _engine_type()
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap

    if not language or not Language.is_well_formed(language):
        raise ValueError("请选择有效的文字识别语言。")
    engine = engine_type.try_create_from_language(Language(language))
    if engine is None:
        raise ValueError(f"本机未安装 {language} 的文字识别语言包。")

    pixels, bounds = _prepare_image(image, points, engine_type.max_image_dimension)
    bitmap = SoftwareBitmap.create_copy_from_buffer(
        pixels.constBits(), BitmapPixelFormat.BGRA8, pixels.width(), pixels.height(),
        BitmapAlphaMode.IGNORE,
    )

    async def read_lines():
        return await engine.recognize_async(bitmap)

    try:
        result = asyncio.run(read_lines())
    finally:
        bitmap.close()

    # WinRT's unrotated word boxes use the image center as the rotation origin.
    rotation = QTransform()
    rotation.translate(pixels.width() / 2, pixels.height() / 2)
    rotation.rotate(result.text_angle or 0)
    rotation.translate(-pixels.width() / 2, -pixels.height() / 2)
    lines = []
    for line in result.lines:
        text = line.text.strip()
        if language.lower().split("-")[0] in {"zh", "ja"}:
            text = _SPACED_GLYPHS.sub("", text)
        rect = QRectF()
        for word in line.words:
            box = word.bounding_rect
            rect = rect.united(QRectF(box.x, box.y, box.width, box.height))
        if rect.isEmpty() or not text:
            continue
        corners = [rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft()]
        polygon = []
        for corner in corners:
            pt = rotation.map(corner)
            x = min(max(pt.x(), 0), pixels.width()) / pixels.width()
            y = min(max(pt.y(), 0), pixels.height()) / pixels.height()
            polygon.append((bounds.x() + x * bounds.width(), bounds.y() + y * bounds.height()))
        if len(set(polygon)) >= 3:
            lines.append(OcrLine(text, polygon))
    return lines
