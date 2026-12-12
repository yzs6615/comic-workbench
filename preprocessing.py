"""Local screenshot segmentation and tiled FSRCNN inference."""

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage


MODEL = Path(__file__).with_name("models") / "fsrcnn" / "FSRCNN_x2.pb"


@dataclass
class PreparedPage:
    image: QImage
    crop: QRect
    scale: int


def _pixels(image, channels):
    return np.ndarray(
        (image.height(), image.width(), channels), dtype=np.uint8, buffer=image.bits(),
        strides=(image.bytesPerLine(), channels, 1),
    )


def _border_candidate(lines):
    """Look for a page-wide transition after a band touching the outer edge."""
    depth, width = lines.shape[:2]
    middle = lines[:, width // 8:width - width // 8].astype(np.int16)
    edge_color = np.median(middle[:2].reshape(-1, 3), axis=0)
    distance = np.max(np.abs(middle - edge_color), axis=2)
    same = np.mean(distance < 22, axis=1)
    if same[0] < 0.8:
        return 0
    maximum = int(depth * 0.30)
    for i in range(2, maximum + 1):
        if same[i - 1] > 0.65 and np.all(same[i:i + 3] < 0.32):
            if np.median(same[:i]) > 0.85:
                return i
    return 0


def suggest_crop(image):
    """Return a conservative source-pixel rectangle verified by GrabCut."""
    if image.isNull():
        raise ValueError("截图为空。")
    small = image
    if max(image.width(), image.height()) > 480:
        small = image.scaled(480, 480, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    small = small.convertToFormat(QImage.Format.Format_RGB888)
    pixels = _pixels(small, 3)
    height, width = pixels.shape[:2]
    if min(width, height) < 12:
        return image.rect()
    vertical = pixels.swapaxes(0, 1)
    left, right = _border_candidate(vertical), _border_candidate(vertical[::-1])
    top, bottom = _border_candidate(pixels), _border_candidate(pixels[::-1])
    if not any((left, top, right, bottom)):
        return image.rect()

    # Fit the color distributions on this screenshot. Outer bands and the
    # center provide the two seed classes for the graph cut.
    mask = np.full((height, width), cv2.GC_PR_BGD, np.uint8)
    mask[top:height - bottom, left:width - right] = cv2.GC_PR_FGD
    cx, cy = (left + width - right) // 2, (top + height - bottom) // 2
    mask[cy - 2:cy + 2, cx - 2:cx + 2] = cv2.GC_FGD
    if top:
        mask[:max(1, top // 2)] = cv2.GC_BGD
    if bottom:
        mask[-max(1, bottom // 2):] = cv2.GC_BGD
    if left:
        mask[:, :max(1, left // 2)] = cv2.GC_BGD
    if right:
        mask[:, -max(1, right // 2):] = cv2.GC_BGD
    cv2.grabCut(np.ascontiguousarray(pixels), mask, None, np.zeros((1, 65)),
                np.zeros((1, 65)), 3, cv2.GC_INIT_WITH_MASK)
    foreground = (mask & 1) > 0

    def supported(lines, cut, offset):
        if not cut:
            return 0
        # A rejected side is kept, even if other sides can be removed.
        center = lines[:, offset:lines.shape[1] - offset]
        inner = center[cut:cut + 3].mean()
        outer = center[cut - 2:cut].mean()
        return cut if inner - outer > 0.38 else 0

    left = supported(foreground.T, left, height // 5)
    right = supported(foreground.T[::-1], right, height // 5)
    top = supported(foreground, top, width // 5)
    bottom = supported(foreground[::-1], bottom, width // 5)
    def original_margin(cut, vertical_edge, far_edge):
        long_side = image.height() if vertical_edge else image.width()
        depth = image.width() if vertical_edge else image.height()
        ratio = depth / (width if vertical_edge else height)
        if cut == 0 or ratio == 1:
            return cut
        estimate = int(cut * ratio)
        low = max(0, int((cut - 2) * ratio))
        high = min(depth - 1, int((cut + 2) * ratio) + 1)
        # Refine the low-resolution estimate against actual source pixels.
        positions = np.linspace(long_side // 5, long_side - long_side // 5 - 1, 64, dtype=int)
        lines = []
        for margin in range(low, high + 1):
            axis = depth - margin - 1 if far_edge else margin
            colors = [image.pixel(axis, int(p)) if vertical_edge else image.pixel(int(p), axis)
                      for p in positions]
            lines.append(colors)
        colors = np.asarray(lines, dtype=np.uint32)
        rgb = ((colors[:, :, None] >> [16, 8, 0]) & 255).astype(np.int16)
        changes = np.median(np.max(np.abs(np.diff(rgb, axis=0)), axis=2), axis=1)
        if changes.max() < 20:
            return estimate
        near = np.flatnonzero(changes >= changes.max() - 3) + low + 1
        return int(min(near, key=lambda value: abs(value - estimate)))

    return image.rect().adjusted(original_margin(left, True, False), original_margin(top, False, False),
                                 -original_margin(right, True, True), -original_margin(bottom, False, True))


def upscale_2x(image, cancelled=lambda: False):
    if image.isNull():
        raise ValueError("图片为空。")
    if not MODEL.is_file():
        raise FileNotFoundError(f"缺少本地超分模型：{MODEL}")
    model = cv2.dnn_superres.DnnSuperResImpl_create()
    model.readModel(str(MODEL))
    model.setModel("fsrcnn", 2)
    alpha = image.hasAlphaChannel()
    fmt = QImage.Format.Format_RGBA8888 if alpha else QImage.Format.Format_RGB888
    channels = 4 if alpha else 3
    destination = QImage(image.width() * 2, image.height() * 2, fmt)
    if destination.isNull():
        raise MemoryError("可用内存不足，无法生成两倍尺寸的图片。")
    result = _pixels(destination, channels)
    tile, halo = 256, 12
    for y in range(0, image.height(), tile):
        for x in range(0, image.width(), tile):
            if cancelled():
                raise InterruptedError("已取消超分。")
            width, height = min(tile, image.width() - x), min(tile, image.height() - y)
            expanded = QRect(x - halo, y - halo, width + 2 * halo, height + 2 * halo)
            expanded = expanded.intersected(image.rect())
            source = image.copy(expanded).convertToFormat(fmt)
            samples = _pixels(source, channels)
            bgr = cv2.cvtColor(samples, cv2.COLOR_RGBA2BGR if alpha else cv2.COLOR_RGB2BGR)
            enhanced = cv2.cvtColor(model.upsample(bgr), cv2.COLOR_BGR2RGB)
            u, v = (x - expanded.x()) * 2, (y - expanded.y()) * 2
            inset = np.s_[v:v + height * 2, u:u + width * 2]
            output = result[y * 2:(y + height) * 2, x * 2:(x + width) * 2]
            output[:, :, :3] = enhanced[inset]
            if alpha:
                opacity = cv2.resize(samples[:, :, 3], None, fx=2, fy=2, interpolation=cv2.INTER_LINEAR)
                output[:, :, 3] = opacity[inset]
    destination.setColorSpace(image.colorSpace())
    return destination
