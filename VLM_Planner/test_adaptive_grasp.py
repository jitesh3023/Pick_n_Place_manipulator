import unittest

import numpy as np
from adaptive_grasp import alternatives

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

    def test_moved_object_is_rejected(self):
        scene = bin_scene((.55, .37))
        with self.assertRaisesRegex(ValueError, "moved"):
            alternatives(scene, scene + [.01, 0, 0], self.bounds, 0., INTERIOR)


if __name__ == "__main__":
    unittest.main()
