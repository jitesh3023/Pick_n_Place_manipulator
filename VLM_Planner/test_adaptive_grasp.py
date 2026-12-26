from pathlib import Path
import subprocess
from unittest.mock import patch
import unittest

import numpy as np
from adaptive_grasp import alternatives, _select

INTERIOR = [.55, .37, .16, .11]


def cube(cx, cy, h=.05, s=.05):
    x, y = np.mgrid[-s/2:s/2+1e-9:.0025, -s/2:s/2+1e-9:.0025]
    return np.column_stack((x.ravel()+cx, y.ravel()+cy, np.full(x.size, .010+h)))


def bin_scene(*centers):
    grid = np.mgrid[.39:.71:.004, .26:.48:.004].reshape(2, -1).T
    free = ~np.any([(abs(grid - c) < .026).all(axis=1) for c in centers], axis=0)
    floor = np.column_stack((grid[free], np.full(free.sum(), .010)))
    return np.vstack([floor] + [cube(*c) for c in centers])


class AdaptiveTests(unittest.TestCase):
    bounds = [.55, .37, .06, .05, .05]

    def jaw_angles(self, scene):
        ranked, _ = alternatives(scene, scene, self.bounds, 0., INTERIOR)
        return [np.degrees(np.arctan2(p[1, 0], p[0, 0])) % 180 for p, _ in ranked]

    def test_neighbour_blocks_jaws_on_its_side(self):
        self.assertIn(0., np.round(self.jaw_angles(bin_scene((.55, .37)))))
        angles = self.jaw_angles(bin_scene((.55, .37), (.62, .37)))
        self.assertTrue(angles)
        self.assertTrue(all(45 - 1e-6 <= a <= 135 + 1e-6 for a in angles))

    def test_guard_only_allows_nonnegative_wall_clearance(self):
        def horizontal(x, guarded):
            scene = bin_scene((x, .37))
            poses, _ = alternatives(scene, scene, [x, .37, .06, .05, .05], 0., INTERIOR,
                                    guarded=guarded)
            return any(abs(p[1, 0]) < .01 for p, _ in poses)
        self.assertFalse(horizontal(.435, False))
        self.assertTrue(horizontal(.435, True))
        self.assertFalse(horizontal(.433, True))

    def test_moved_object_is_rejected(self):
        scene = bin_scene((.55, .37))
        with self.assertRaisesRegex(ValueError, "moved"):
            alternatives(scene, scene + [.01, 0, 0], self.bounds, 0., INTERIOR)


class ScreeningTests(unittest.TestCase):
    ranked = [(np.eye(4), .8)]

    def test_worker_failure(self):
        for error in (subprocess.CalledProcessError(-11, "worker"),
                      subprocess.TimeoutExpired("worker", 45)):
            with patch("adaptive_grasp.subprocess.run", side_effect=error):
                with self.assertRaisesRegex(RuntimeError, "Adaptive screening"):
                    _select(self.ranked, cube(0, 0))

    def test_worker_result(self):
        def respond(command, **kwargs):
            (Path(command[-1]) / "result.json").write_text(reply)

        with patch("adaptive_grasp.subprocess.run", side_effect=respond):
            reply = "[[0], 0.1]"
            self.assertEqual(_select(self.ranked, cube(0, 0)), ([0], .1))
            for reply in ("[[1], 0.1]", "[[0], 0.4]", "broken"):
                with self.assertRaises(RuntimeError):
                    _select(self.ranked, cube(0, 0))


if __name__ == "__main__":
    unittest.main()
