"""Strict pixel masks and black ink extraction for generated lettering."""

import cv2
import numpy as np
from PySide6.QtCore import QBuffer, QIODevice, QRect, Qt
from PySide6.QtGui import QImage, QImageReader, QPainter


def rgba(image):
    converted = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return np.frombuffer(converted.constBits(), np.uint8).reshape(converted.height(), converted.width(), 4).copy()


def from_rgba(pixels):
    pixels = np.ascontiguousarray(pixels)
    height, width = pixels.shape[:2]
    return QImage(pixels.data, width, height, pixels.strides[0], QImage.Format.Format_RGBA8888).copy()


def png_bytes(image):
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise ValueError("无法保存字迹图层。")
    return bytes(buffer.data())


def strict_mask(path, bounds):
    """Only fully covered interior pixels, with an extra pixel protecting the contour."""
    mask = QImage(bounds.size(), QImage.Format.Format_Grayscale8)
    mask.fill(0)
    with QPainter(mask) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(-bounds.x(), -bounds.y())
        painter.fillPath(path, Qt.GlobalColor.white)
    values = np.frombuffer(mask.constBits(), np.uint8).reshape(bounds.height(), mask.bytesPerLine())
    inside = np.ascontiguousarray((values[:, :bounds.width()] == 255).astype(np.uint8))
    return cv2.erode(inside, np.ones((3, 3), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0).astype(bool)


def erase_marked_ink(layer, source, bounds, mask):
    """Clear dark neutral ink only on a nearly flat, light field inside a hand-marked area."""
    if source is None or source.isNull() or not mask.any():
        return
    original = rgba(source.copy(bounds))
    rgb = original[:, :, :3]
    field = rgb[mask]
    paper = np.median(field, axis=0).round().astype(np.int16)
    if paper.min() < 185 or paper.max() - paper.min() > 45:
        return
    delta = paper - rgb.astype(np.int16)
    # Preserve texture and colored pixels; leave ambiguous or illustrated fields untouched.
    near_paper = (np.abs(delta).max(axis=2) <= 9) & (original[:, :, 3] == 255)
    if near_paper[mask].mean() < 0.63:
        return
    ink = mask & (delta.min(axis=2) >= 23) & (rgb.max(axis=2) - rgb.min(axis=2) <= 42)
    ink &= original[:, :, 3] == 255
    layer[ink] = (*paper, 255)


def extracted_ink(candidate):
    if isinstance(candidate, (bytes, bytearray)):
        buf = QBuffer()
        buf.setData(bytes(candidate))
        buf.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(buf)
        size = reader.size()
        if size.isEmpty() or size.width() * size.height() > 16_777_216:
            raise ValueError("模型图片尺寸无效或过大。")
        image = reader.read()
    else:
        image = candidate
    if not isinstance(image, QImage) or image.isNull() or image.width() * image.height() > 16_777_216:
        raise ValueError("模型没有返回可读取的字迹图片。")
    pixels = rgba(image)
    rgb, opacity = pixels[:, :, :3], pixels[:, :, 3]
    visible = opacity > 24
    if not visible.any():
        raise ValueError("模型图中没有可用文字。")
    saturated = (rgb.max(axis=2) - rgb.min(axis=2) > 38) & visible
    if saturated.sum() > visible.sum() * 0.035:
        raise ValueError("模型图含明显彩色背景或插画，请检查字样。")
    darkest = 255 - rgb.max(axis=2)
    alpha = ((darkest.astype(np.uint16) * opacity + 127) // 255).astype(np.uint8)
    # An off-white scan can otherwise become a gray rectangle on top of the art.
    background = int(np.percentile(alpha, 30))
    if background > 62:
        raise ValueError("模型图的背景过暗，无法可靠分离字迹。")
    if background:
        alpha = np.maximum(alpha.astype(np.int16) - background, 0).astype(np.uint8)
    alpha[(alpha < 24) | saturated] = 0
    strong = alpha > 72
    if strong.sum() < 4 or strong.mean() > 0.62 or alpha.max() < 125:
        raise ValueError("模型图为空白、背景过暗或不是清晰的墨迹。")
    # Keep the soft antialiasing edge of strokes, not faint unrelated shadows.
    near_stroke = cv2.dilate(strong.astype(np.uint8), np.ones((3, 3), np.uint8))
    alpha[near_stroke == 0] = 0
    x, y, w, h = cv2.boundingRect(alpha)
    if strong[y:y+h, x:x+w].mean() > 0.90:
        raise ValueError("模型图只包含实心色块。")
    return alpha[y:y+h, x:x+w].copy()


def fit_ink(alpha, allowed, target):
    """Place the entire glyph block in the given rectangle; do not discard strokes."""
    height, width = allowed.shape
    target = target.intersected(QRect(0, 0, width, height))
    if target.isEmpty():
        raise ValueError("气泡内没有可用于生成字迹的区域。")
    ratio = min(target.width() / alpha.shape[1], target.height() / alpha.shape[0])
    w, h = max(1, round(alpha.shape[1] * ratio)), max(1, round(alpha.shape[0] * ratio))
    resized = cv2.resize(alpha, (w, h), interpolation=cv2.INTER_AREA if ratio < 1 else cv2.INTER_LINEAR)
    ink = np.zeros((height, width, 4), np.uint8)
    x = target.x() + (target.width() - w) // 2
    y = target.y() + (target.height() - h) // 2
    ink[y:y+h, x:x+w, 3] = resized
    if np.any(ink[:, :, 3][~allowed] > 0) or np.count_nonzero(ink[:, :, 3] > 30) < 2:
        raise ValueError("生成字形无法完整放入排版区。")
    return png_bytes(from_rgba(ink))
