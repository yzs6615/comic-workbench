"""A balloon that cannot be cut free of a head drawn over its edge gets a box round its text; the box keeps
to the balloon's paper, so lettering never whites out the drawing in its corner."""
import unittest

import cv2
import numpy as np

from auto_dialogue import on_paper

BOX = [(494.0, 1342.0), (650.0, 1342.0), (650.0, 1535.0), (494.0, 1535.0)]
LINES = [np.array([(567, 1359), (633, 1359), (633, 1517), (567, 1517)], np.float32),
         np.array([(510, 1359), (578, 1359), (578, 1517), (510, 1517)], np.float32)]


def balloon_page(head=True, paper=255):
    gray = np.full((1700, 1200), paper, np.uint8)
    for quad in LINES:                                   # the lettering: strokes across each column
        x0, y0 = quad.min(axis=0).astype(int)
        x1, y1 = quad.max(axis=0).astype(int)
        for y in range(y0 + 8, y1 - 8, 22):
            cv2.line(gray, (x0 + 10, y), (x1 - 10, y + 6), 0, 5)
    if head:                                             # hair hatched over the balloon's lower left
        cv2.circle(gray, (470, 1580), 85, 0, 3)
        for x in range(390, 560, 6):
            cv2.line(gray, (x, 1495), (x - 20, 1600), 60, 2)
        cv2.circle(gray, (470, 1600), 60, 255, -1)       # the face below the hair is white again
    return gray


def inside(points, x, y):
    return cv2.pointPolygonTest(np.asarray(points, np.float32).reshape(-1, 1, 2), (float(x), float(y)), False) >= 0


class OnPaperTest(unittest.TestCase):
    def test_the_hair_in_the_corner_is_left_out_and_the_lettering_kept(self):
        trimmed = on_paper(balloon_page(), BOX, LINES, 66.8)
        self.assertIsNotNone(trimmed)
        self.assertFalse(inside(trimmed, 505, 1528))            # the hair in the box's lower left corner
        for quad in LINES:                                      # every corner of every line stays inside
            for x, y in quad:
                self.assertTrue(inside(trimmed, min(max(x, 497), 647), min(max(y, 1345), 1532)), (x, y))
        self.assertTrue(inside(trimmed, 640, 1530))             # the paper in the other corners stays

    def test_a_box_wholly_on_paper_is_left_as_it_is(self):
        self.assertIsNone(on_paper(balloon_page(head=False), BOX, LINES, 66.8))

    def test_lettering_on_tone_is_no_lettering_on_paper(self):
        self.assertIsNone(on_paper(balloon_page(paper=120), BOX, LINES, 66.8))


if __name__ == "__main__":
    unittest.main()
