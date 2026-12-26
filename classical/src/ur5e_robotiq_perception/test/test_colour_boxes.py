import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from object_detector import best_colour_box


class ColourBoxes(unittest.TestCase):
    def test_stronger_second_box_wins_in_either_order(self):
        mask = np.zeros((10, 20), bool)
        mask[:3, :10] = True
        mask[:7, 10:] = True
        first, second = [0, 0, 10, 10], [10, 0, 20, 10]
        for boxes in ([first, second], [second, first]):
            self.assertEqual(best_colour_box(boxes, mask, .2), second)
        self.assertIsNone(best_colour_box([first, second], mask, .8))

    def test_ignore_tiny_patch_and_break_ties_by_detector_order(self):
        mask = np.ones((10, 20), bool)
        first, second = [0, 0, 10, 10], [10, 0, 20, 10]
        self.assertEqual(best_colour_box([[0, 0, 1, 1], first, second], mask, .2, 50), first)
