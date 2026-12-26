import unittest
from unittest.mock import patch
from subprocess import CompletedProcess, TimeoutExpired

import numpy as np

from push_preview import side_path, screen_path


def target(x, y, width=.05):
    return "green bin", [x-width/2, y-.025, .01], [x+width/2, y+.025, .06]


class PushPreview(unittest.TestCase):
    def setUp(self):
        self.groups = [target(.55, .37)]
        self.shift = np.array([.02, 0.])

    def test_phases_and_spacing(self):
        pose, points, phases = side_path(self.groups, 0, self.shift)
        self.assertEqual(list(dict.fromkeys(phases)),
                         ["descent", "approach", "push", "withdrawal", "lift"])
        self.assertAlmostEqual(np.linalg.det(pose[:3, :3]), 1.)
        self.assertLessEqual(np.linalg.norm(np.diff(points, axis=0), axis=1).max(), .003001)
        self.assertAlmostEqual(points[0, 2], points[-1, 2])
        self.assertAlmostEqual(points[-1, 0]-points[0, 0], .02)

    def test_block_before_ik(self):
        for groups, reason in (([target(.422, .37)], "wall"),
                               ([target(.55, .37, .09)], "wide"),
                               (self.groups+[target(.65, .37)], "near D2")):
            with self.assertRaisesRegex(ValueError, reason):
                side_path(groups, 0, self.shift)

    @patch("push_preview.subprocess.run")
    def test_failure_is_closed(self, run):
        run.side_effect = TimeoutExpired("screen", 35)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            screen_path(self.groups, 0, self.shift)

    @patch("push_preview.subprocess.run")
    def test_collision_phase(self, run):
        run.return_value = CompletedProcess([], 0, "PATH: collision at waypoint 2",
            "contact between 'finger' (type 'Robot link') and 'wall'")
        result = screen_path(self.groups, 0, self.shift)
        self.assertIn("during descent", result)
        self.assertIn("finger / wall", result)
