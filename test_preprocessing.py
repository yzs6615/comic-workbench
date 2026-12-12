import time
import unittest

import cv2
import numpy as np
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from preprocess_dialog import PreparationDialog
from preprocessing import MODEL, _pixels, suggest_crop, upscale_2x


def screenshot():
    image = QImage(150, 200, QImage.Format.Format_RGB32)
    image.fill(QColor("#141621"))
    painter = QPainter(image)
    painter.fillRect(QRect(12, 22, 124, 150), QColor("#f6ecd3"))
    painter.fillRect(QRect(25, 40, 65, 28), QColor("#453327"))
    painter.fillRect(QRect(100, 120, 18, 31), QColor("#8972aa"))
    # Status bar icons in the outer letterbox are common in phone captures.
    painter.fillRect(QRect(120, 7, 14, 3), QColor("white"))
    painter.end()
    return image


class ScreenshotTest(unittest.TestCase):
    def test_crop_detects_screenshot_frame_and_keeps_uniform_page(self):
        image = screenshot()
        self.assertEqual(suggest_crop(image), QRect(12, 22, 124, 150))
        image.fill(QColor("white"))
        self.assertEqual(suggest_crop(image), image.rect())

    def test_tiled_model_matches_full_frame_inference_and_preserves_alpha(self):
        rng = np.random.default_rng(281)
        pixels = rng.integers(0, 256, (72, 290, 4), dtype=np.uint8)
        image = QImage(pixels.data, 290, 72, pixels.strides[0], QImage.Format.Format_RGBA8888)
        output = _pixels(upscale := upscale_2x(image), 4)
        self.assertEqual((upscale.width(), upscale.height()), (580, 144))
        net = cv2.dnn_superres.DnnSuperResImpl_create()
        net.readModel(str(MODEL))
        net.setModel("fsrcnn", 2)
        expected = cv2.cvtColor(net.upsample(cv2.cvtColor(pixels, cv2.COLOR_RGBA2BGR)), cv2.COLOR_BGR2RGB)
        self.assertLessEqual(int(np.abs(output[:, :, :3].astype(int) - expected).max()), 2)
        alpha = cv2.resize(pixels[:, :, 3], None, fx=2, fy=2, interpolation=cv2.INTER_LINEAR)
        np.testing.assert_array_equal(output[:, :, 3], alpha)
        ordinary = cv2.resize(pixels[:, :, :3], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        self.assertGreater(np.abs(output[:, :, :3].astype(float) - ordinary).mean(), 1)
        with self.assertRaises(InterruptedError):
            upscale_2x(image, cancelled=lambda: True)

    def test_dialog_changes_crop_and_upscale_independently(self):
        app = QApplication.instance() or QApplication([])
        image = screenshot()
        dialog = PreparationDialog(None, image)
        self.addCleanup(dialog.close)
        dialog.show()
        app.processEvents()
        ok = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.assertFalse(ok.isEnabled())
        QTest.mouseClick(dialog.crop_toggle, Qt.MouseButton.LeftButton)
        self.assertEqual(dialog.crop_rect(), QRect(12, 22, 124, 150))
        dialog.margins[0].setValue(15)
        self.assertEqual(dialog.crop_rect().x(), 15)
        dialog.margins[0].setValue(145)
        self.assertFalse(ok.isEnabled())
        dialog.margins[0].setValue(15)
        dialog.crop_toggle.setChecked(False)
        self.assertEqual(dialog.crop_rect(), image.rect())
        dialog.upscale.setChecked(True)
        dialog.crop_toggle.setChecked(True)
        QTest.mouseClick(ok, Qt.MouseButton.LeftButton)
        until = time.monotonic() + 15
        while dialog.job is not None and time.monotonic() < until:
            QTest.qWait(20)
        self.assertIsNone(dialog.job)
        self.assertEqual(dialog.prepared.scale, 2)
        self.assertEqual(dialog.prepared.crop, QRect(15, 22, 121, 150))
        self.assertEqual(dialog.prepared.image.width(), 242)
        self.assertEqual(image.width(), 150)
