import unittest
from unittest.mock import patch
import numpy as np

from push_preview import ScreeningUnavailable, side_path
from push_strategies import first_feasible


class Strategies(unittest.TestCase):
    options = [(np.array([.015, 0.]), 20, 35), (np.array([0., .01]), 20, 30)]

    @patch("push_strategies.screen_path")
    def test_first_pass_stops_search(self, screen):
        screen.side_effect = [ValueError("wall"), "IK", "collision",
                              "81 local waypoints passed static checks. Contact unverified."]
        mode, delta = first_feasible([], 0, self.options)
        self.assertEqual(mode, "closed")
        np.testing.assert_equal(delta, self.options[1][0])
        self.assertEqual([c.args[-1] for c in screen.call_args_list],
                         ["open", "open", "closed", "closed"])

    @patch("push_strategies.screen_path", return_value="collision")
    def test_all_blocked(self, screen):
        self.assertIsNone(first_feasible([], 0, self.options))
        self.assertEqual([c.args[-1] for c in screen.call_args_list],
                         [m for m in ("open", "closed", "single+", "single-", "top-drag", "tilted") for _ in range(2)])

    @patch("push_strategies.screen_path", side_effect=ScreeningUnavailable("timeout"))
    def test_no_retry_on_worker_failure(self, screen):
        self.assertIsNone(first_feasible([], 0, self.options))
        screen.assert_called_once()

    def test_idle_finger_still_checked(self):
        groups = [("green bin", [.525, .400, .01], [.575, .450, .060])]
        side_path(groups, 0, self.options[0][0], "single+")
        with self.assertRaisesRegex(ValueError, "wall"):
            side_path(groups, 0, self.options[0][0], "single-")
        side_path(groups, 0, self.options[0][0], "closed")

    @patch("push_strategies.screen_path")
    def test_surface_fallback_order(self, screen):
        for count, expected in ((4, "top-drag"), (5, "tilted")):
            screen.reset_mock()
            screen.side_effect = ["collision"]*count + ["86 local waypoints passed static checks"]
            mode, _ = first_feasible([], 0, self.options[:1])
            self.assertEqual(mode, expected)
            self.assertEqual(screen.call_count, count+1)

    def test_surface_paths(self):
        groups = [("green bin", [.525, .345, .01], [.575, .395, .06])]
        for mode in ("top-drag", "tilted"):
            shift = self.options[0][0]
            pose, points, phases = side_path(groups, 0, shift, mode)
            rot = pose[:3, :3]
            np.testing.assert_allclose(rot.T @ rot, np.eye(3), atol=1e-9)
            self.assertAlmostEqual(np.linalg.det(rot), 1.)
            self.assertLessEqual(np.linalg.norm(np.diff(points, axis=0), axis=1).max(), .003001)
            a, b = phases.index(mode)-1, phases.index("withdrawal")-1
            np.testing.assert_allclose(points[b,:2]-points[a,:2], shift)
            if mode == "top-drag":
                self.assertAlmostEqual(points[a, 2], .0731+.00424+.016*(np.hypot(.55,.37)-.612))
            else:
                self.assertAlmostEqual(rot[2, 0], -.5)
                edge = points[a]+rot @ [.0118, 0., .0122]
                np.testing.assert_allclose(edge, [.525, .37, .056])

    def test_small_top_and_nearby_finger(self):
        groups = [("green bin", [.54, .36, .01], [.56, .38, .06])]
        with self.assertRaisesRegex(ValueError, "footprint"):
            side_path(groups, 0, self.options[0][0], "top-drag")
        groups.append(("green bin", [.545, .345, .01], [.595, .395, .06]))
        with self.assertRaisesRegex(ValueError, "near D1"):
            side_path(groups, 1, np.array([-.025, 0.]), "top-drag")

    @patch("push_strategies.screen_path")
    def test_voxel_contact_requires_complete_plan(self, screen):
        from unittest.mock import Mock
        planner = Mock(return_value=True)
        screen.side_effect = ["collision"]*4 + [
            "collision at waypoint 38 during approach at TCP z=0.073 m (<octomap> / robotiq_85_left_finger_tip_link)"]
        result = first_feasible([], 0, self.options[:1], contact_plan=planner)
        self.assertEqual(result[0], "top-drag")
        planner.assert_called_once()
        planner.reset_mock()
        screen.side_effect = None
        screen.return_value = "collision during approach (bin_wall_back / robotiq_85_left_finger_tip_link)"
        self.assertIsNone(first_feasible([], 0, self.options[:1], contact_plan=planner))
        planner.assert_not_called()
