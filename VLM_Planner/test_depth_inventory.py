import unittest

import numpy as np

from depth_inventory import clusters


def patch(x, y, z):
    return np.array([(x + i*.003, y + j*.003, z)
                     for i in range(10) for j in range(10)])


class DepthInventoryTests(unittest.TestCase):
    def test_background_and_noise(self):
        points = np.vstack([patch(.5, -.2, 0), patch(.5, .35, .01),
                            patch(.38, .35, .095) * [0, 1, 1] + [.385, 0, 0],
                            patch(.5, .1, .25), [np.nan, 0, 0], [.3, .3, .04]])
        self.assertEqual(clusters(points), [])

    def test_independent_regions(self):
        points = np.vstack([patch(.45, -.2, .05), patch(.56, -.2, .05),
                            patch(.55, .35, .055)])
        self.assertEqual([area for area, _, _ in clusters(points)],
                         ["green bin", "table", "table"])

    def test_arm_next_to_short_part(self):
        points = np.vstack([patch(.65, .05, .079), patch(.68, .05, .17)])
        result = clusters(points)
        self.assertEqual(len(result), 1)
        self.assertAlmostEqual(result[0][2][2], .079)

    def test_empty_cloud(self):
        self.assertEqual(clusters(np.empty((0, 3))), [])


class VisibilityTests(unittest.TestCase):
    def test_fixed_base_excluded(self):
        self.assertEqual(clusters(patch(.01, -.045, .055)), [])

    def test_reject_missing_floor_and_blocked_bin(self):
        from depth_inventory import check_visibility
        for source in ("table", "green bin"):
            with self.assertRaises(RuntimeError):
                check_visibility(patch(.3, .2, .05), source)
        floor = np.tile(patch(.45, .36, .01), (10, 1))
        check_visibility(floor, "green bin")
        with self.assertRaises(RuntimeError):
            check_visibility(np.vstack([floor, [.46,.37,.4]]), "green bin")
