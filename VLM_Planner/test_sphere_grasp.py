import unittest
import numpy as np
from sphere_grasp import ball_center, center_ball_grasps


class SphereTests(unittest.TestCase):
    def test_visible_cap(self):
        rng = np.random.default_rng(0)
        center = np.array([.64, -.3, .0305])
        directions = rng.normal(size=(400, 3))
        directions[:, 2] = abs(directions[:, 2])
        points = center + .0305 * directions / np.linalg.norm(directions, axis=1)[:, None]
        np.testing.assert_allclose(ball_center(points), center, atol=.0001)
        self.assertIsNone(ball_center(points + [0., 0., .05]))
        in_bin = points + [.011, .724, .010]
        np.testing.assert_allclose(ball_center(in_bin), [.651, .424, .0405], atol=.0001)
        self.assertIsNone(ball_center(in_bin - [0., 0., .010]))
        self.assertIsNone(ball_center(points + [0., 0., .010]))
        points[:, 2] = .05
        self.assertIsNone(ball_center(points))

    def test_tcp_and_rotation(self):
        center = np.array([.64, -.3, .0305])
        pose = center_ball_grasps(np.eye(4)[None], center)[0]
        self.assertAlmostEqual(np.linalg.det(pose[:3, :3]), 1.)
        np.testing.assert_allclose(pose[:3, 3] + .15 * pose[:3, 2], [.64, -.3, .0235])
