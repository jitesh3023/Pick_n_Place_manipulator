import unittest
import numpy as np
from grasp_geometry import approach_variants, refine_grasps, support_height, TCP_LENGTH


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.pose = np.diag([1., -1., -1., 1.])
        self.pose[:3, 3] = [.004, -.003, .185]
        x, y = np.mgrid[-.024:.025:.002, -.024:.025:.002]
        self.cloud = np.column_stack((x.ravel(), y.ravel(), np.full(x.size, .05)))

    def test_arbitrary_heights_and_supports(self):
        for offset in (np.zeros(3), np.array([.5, .37, .010])):
            for height, expected in ((.037, .018), (.073, .0265), (.12, .05)):
                points = self.cloud + offset + [0., 0., height-.05]
                pose = self.pose.copy()
                pose[:3, 3] += offset
                result = refine_grasps([pose], points, support_height(points))[0]
                tip = result[:3, 3] + TCP_LENGTH * result[:3, 2]
                np.testing.assert_allclose(tip, offset + [0., 0., expected], atol=.001)

    def test_curved_top_and_tilt(self):
        points = self.cloud.copy()
        points[:, 2] = .031 + np.sqrt(np.maximum(0., .031**2 - (points[:, :2]**2).sum(axis=1)))
        pose = self.pose.copy()
        pose[1:3, 2] = [.2, -np.sqrt(.96)]
        pose[1, 3] = -.03
        result = refine_grasps([pose], points, 0.)[0]
        self.assertAlmostEqual(np.linalg.det(result[:3, :3]), 1.)
        np.testing.assert_allclose(result[:3, 2], pose[:3, 2])
        self.assertAlmostEqual(result[2, 3] + TCP_LENGTH*result[2, 2], .021, delta=.001)

    def test_reject_unsupported_contacts(self):
        for points in (self.cloud[:30], self.cloud * [2, 1, 1],
                       self.cloud[abs(self.cloud[:, 0]) > .012], self.cloud * [1, 1, .3]):
            self.assertTrue(np.isnan(refine_grasps([self.pose], points, 0.)).all())

    def test_keep_score_indices(self):
        poses = [np.eye(4), self.pose, self.pose * np.nan]
        result = refine_grasps(poses, self.cloud, 0.)
        self.assertEqual(np.isfinite(result).all(axis=(1, 2)).tolist(), [False, True, False])

    def test_variants_preserve_tcp_and_jaw(self):
        variants = list(approach_variants([(self.pose, .8)]))
        self.assertEqual(len(variants), 2)
        for pose, _ in variants:
            np.testing.assert_allclose(pose[:3, 3] + TCP_LENGTH * pose[:3, 2],
                                       [.004, -.003, .035], atol=1e-6)
            np.testing.assert_allclose(pose[:3, 0], self.pose[:3, 0])
            self.assertAlmostEqual(np.linalg.det(pose[:3, :3]), 1.)

    def test_opening_uses_jaw_span_and_clearance(self):
        from grasp_geometry import required_opening, opening_angle
        pose = self.pose.copy()
        pose[:2, 3] = 0.
        self.assertAlmostEqual(required_opening(pose, self.cloud), .060)
        self.assertIsNone(required_opening(pose, self.cloud * [2., 1., 1.]))
        samples = [.135, .130, .125, .120]
        self.assertAlmostEqual(opening_angle(.078, samples), .005)
        self.assertEqual(opening_angle(.085, samples), 0.)
        with self.assertRaises(ValueError):
            opening_angle(.090, samples)
