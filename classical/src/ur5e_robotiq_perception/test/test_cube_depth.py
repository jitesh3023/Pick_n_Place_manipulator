"""Run with the vision interpreter and the ROS workspace sourced."""
from pathlib import Path
import sys
import unittest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from object_detector import ObjectDetector


class CubeDepth(unittest.TestCase):
    support_z = 0.
    min_points = 50
    _fit_box = ObjectDetector._fit_box

    def measure(self, top, width=.048):
        x, y = np.meshgrid(np.linspace(0, width, 20), np.linspace(0, .048, 20))
        points = np.column_stack((x.ravel(), y.ravel(), np.full(x.size, top)))
        points[:15, 2] = .297
        return ObjectDetector._validated_box(self, "red cube", points, self.support_z)

    def test_outliers_on_both_supports(self):
        for top in (.05, .07):
            pose, size = self.measure(top)
            self.assertAlmostEqual(pose.position.z, top-.025)
            self.assertAlmostEqual(size.z, .05)

    def test_partial_and_false_depth(self):
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.measure(.05, .022)
        with self.assertRaisesRegex(ValueError, "Unreliable"):
            self.measure(.297)


if __name__ == "__main__":
    unittest.main()
