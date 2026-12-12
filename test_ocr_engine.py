import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtGui import QColor, QImage

from ocr_engine import _prepare_image, available_languages, recognize


FIXTURE = Path(__file__).parent / "tests" / "fixtures" / "ocr-dialogue.png"


class OcrInputTests(unittest.TestCase):
    def test_concave_mask_downscale_and_full_page_coordinates(self):
        image = QImage(400, 330, QImage.Format.Format_ARGB32)
        image.fill(QColor("black"))
        polygon = [(100, 50), (300, 50), (300, 100), (200, 100),
                   (200, 250), (100, 250)]
        pixels, bounds = _prepare_image(image, polygon, 100)
        self.assertEqual((pixels.width(), pixels.height()), (100, 100))
        self.assertEqual((bounds.x(), bounds.y()), (100, 50))
        self.assertEqual(pixels.pixelColor(4, 95), QColor("black"))
        self.assertEqual(pixels.pixelColor(80, 80), QColor("white"))
        self.assertEqual(image.pixelColor(260, 210), QColor("black"))

    def test_empty_image_and_outside_polygon_rejected(self):
        with self.assertRaises(ValueError):
            _prepare_image(QImage(), None, 100)
        with self.assertRaises(ValueError):
            _prepare_image(QImage(str(FIXTURE)), [(800, 0), (900, 0), (900, 100)], 100)


@unittest.skipUnless(sys.platform == "win32", "Windows OCR requires Windows")
class WindowsOcrTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = QImage(str(FIXTURE))
        cls.languages = available_languages()

    def language(self, prefix):
        matched = next((tag for tag in self.languages if tag.lower().startswith(prefix)), None)
        if matched is None:
            self.skipTest(f"OCR language pack {prefix} is not installed")
        return matched

    def test_native_english_ocr_in_worker(self):
        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(recognize, self.image, self.language("en")).result(timeout=30)
        line = next(line for line in result if line.text == "Wait for me!")
        xs, ys = zip(*line.points)
        self.assertGreaterEqual(min(xs), 64)
        self.assertLessEqual(max(xs), 325)
        self.assertGreaterEqual(min(ys), 50)
        self.assertLessEqual(max(ys), 100)

    def test_chinese_crop_recovers_text_and_original_coordinates(self):
        area = [(175, 150), (550, 150), (550, 295), (175, 295)]
        lines = recognize(self.image, self.language("zh"), area)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].text.rstrip("！!"), "等等我")
        self.assertTrue(all(195 <= x <= 390 and 185 <= y <= 265 for x, y in lines[0].points))

    def test_blank_image_returns_no_candidates(self):
        blank = self.image.copy()
        blank.fill(QColor("white"))
        self.assertEqual(recognize(blank, self.language("en")), [])


if __name__ == "__main__":
    unittest.main()
