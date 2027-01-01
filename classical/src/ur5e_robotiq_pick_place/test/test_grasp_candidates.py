import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from geometry_msgs.msg import Pose, Vector3

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from pick_place import PickPlaceNode, PoseStamped, PoseArray


class CandidateTests(unittest.TestCase):
    def filter(self, *offsets):
        result = SimpleNamespace(pose=PoseStamped(), size=Vector3(x=.05, y=.05, z=.05))
        selection = PoseArray()
        selection.header.frame_id = "world"
        for offset in offsets:
            pose = Pose()
            pose.position.x = offset
            pose.orientation.w = 1.
            selection.poses.append(pose)
        return PickPlaceNode._valid_tcps(Mock(), selection, result)

    def test_mixed_batch_preserves_order(self):
        valid = self.filter(.09, .02, -.12, .01)
        self.assertEqual([tcp.pose.position.x for tcp in valid], [.02, .01])
        self.assertEqual(valid[0].header.frame_id, "world")

    def test_no_usable_candidates(self):
        self.assertEqual(self.filter(.09, float("nan")), [])
        self.assertEqual(self.filter(), [])


class ClearanceTests(unittest.TestCase):
    def test_raise_only_from_low_start(self):
        goal = PickPlaceNode._clearance_goal
        self.assertEqual(goal({"shoulder_lift_joint": 0.}), {"shoulder_lift_joint": -.35})
        for angle in (-.35, -1.5653):
            self.assertIsNone(goal({"shoulder_lift_joint": angle}))
        with self.assertRaises(RuntimeError):
            goal({})


class BinTests(unittest.TestCase):
    def test_fixed_drop_above_rim(self):
        from pick_place import INSTRUCTION, bin_obstacle
        obstacle = bin_obstacle()
        for phrase in ("in the green bin", "into the box", "in the container", "on the green pad"):
            match = INSTRUCTION.fullmatch("pick up the orange sphere and place it " + phrase)
            target, err = PickPlaceNode._support(None, match["target"])
            self.assertFalse(err)
            name, pose, size = target
            self.assertEqual(name, obstacle.id)
            self.assertEqual(pose.header.frame_id, "world")
            self.assertEqual(pose.pose.position.x, obstacle.pose.position.x)
            self.assertEqual(pose.pose.position.y, obstacle.pose.position.y)
            self.assertAlmostEqual(pose.pose.position.z, .135)
            self.assertEqual(size[2], 0.)
            self.assertEqual(list(obstacle.primitives[0].dimensions), [.34, .24, .095])


class SceneReadTests(unittest.TestCase):
    def setUp(self):
        self.node = Mock(guard_session=42)
        self.node.scene_client.srv_name = "/get_planning_scene"
        self.timeout = (None, "/get_planning_scene timed out")

    @patch("pick_place.active_guard", return_value=42)
    def test_retry_only_read(self, guard):
        request, snapshot = Mock(), Mock()
        self.node._call.side_effect = [self.timeout, (snapshot, "")]
        self.assertEqual(PickPlaceNode._read_scene(self.node, request), (snapshot, ""))
        self.assertEqual(self.node._call.call_count, 2)
        self.node._call.assert_called_with(self.node.scene_client, request, 15.)

    @patch("pick_place.active_guard", return_value=42)
    def test_bounded_timeout(self, guard):
        self.node._call.return_value = self.timeout
        result, error = PickPlaceNode._read_scene(self.node, Mock())
        self.assertIsNone(result)
        self.assertIn("4 attempts", error)
        self.assertEqual(self.node._call.call_count, 4)

    @patch("pick_place.active_guard", side_effect=[42, 43])
    def test_reject_snapshot_from_changed_session(self, guard):
        self.node._call.return_value = (Mock(), "")
        self.assertIsNone(PickPlaceNode._read_scene(self.node, Mock())[0])
        self.node._call.assert_called_once()


class RefreshTests(unittest.TestCase):
    def test_skip_held_closed_and_non_sim(self):
        node = Mock()
        for sim, held, angle in [(True, ["cube"], 0.), (True, [], .4), (False, [], 0.)]:
            node.get_parameter.return_value.value = sim
            PickPlaceNode._refresh_grasp_map(node, held, {"robotiq_85_left_knuckle_joint": angle})
        node._call.assert_not_called()

    def test_clear_failure_stops_before_depth_wait(self):
        node = Mock()
        node._call.return_value = (None, "clear failed")
        with self.assertRaisesRegex(RuntimeError, "clear failed"):
            PickPlaceNode._refresh_grasp_map(node, [], {"robotiq_85_left_knuckle_joint": 0.})
        node.filtered_depth.after.assert_not_called()

    def test_stale_cloud_stops_before_planning(self):
        node = Mock()
        node._call.return_value = (Mock(), "")
        node.filtered_depth.after.return_value = None
        with self.assertRaisesRegex(RuntimeError, "No fresh filtered depth"):
            PickPlaceNode._refresh_grasp_map(node, [], {"robotiq_85_left_knuckle_joint": 0.})
        node.destroy_subscription.assert_not_called()
        node._call.assert_called_once()

    def test_empty_map_stops_before_planning(self):
        node = Mock()
        snapshot = Mock()
        snapshot.scene.world.octomap.octomap.data = []
        node._call.return_value = (Mock(), "")
        node._read_scene.return_value = (snapshot, "")
        with self.assertRaisesRegex(RuntimeError, "OctoMap still empty"):
            PickPlaceNode._refresh_grasp_map(node, [], {"robotiq_85_left_knuckle_joint": 0.})

    def test_reuse_subscription_and_require_new_stamp(self):
        from pick_place import DepthStream, PointCloud2
        from unittest.mock import patch
        node = Mock()
        stream = DepthStream(node, "/depth", Mock())
        msg = PointCloud2()
        msg.header.frame_id = "scene_camera_optical"
        msg.header.stamp.nanosec = 15
        with patch.object(stream.condition, "wait_for", side_effect=lambda *_: stream.receive(msg)):
            self.assertIs(stream.after(14, 1.), msg)
            self.assertIsNone(stream.after(15, 1.))
            self.assertIsNone(stream.after(16, 1.))
        node.create_subscription.assert_called_once()
        node.destroy_subscription.assert_not_called()


class CornerTests(unittest.TestCase):
    def test_camera_orientation(self):
        for vertical, y in (("top", .425), ("bottom", .315)):
            for horizontal, x in (("left", .445), ("right", .655)):
                query = f"{vertical} {horizontal} corner of the green bin"
                (name, pose, _), _ = PickPlaceNode._support(None, query)
                self.assertEqual(name, "green_bin")
                self.assertAlmostEqual(pose.pose.position.x, x)
                self.assertAlmostEqual(pose.pose.position.y, y)
                self.assertAlmostEqual(pose.pose.position.z, .135)


class FreeSpaceTests(unittest.TestCase):
    def setUp(self):
        import numpy as np
        self.points = np.array([(.3925 + .005*i, .2625 + .005*j, .01)
                                for i in range(64) for j in range(44)])

    def choose(self, target="green bin"):
        from pick_place import free_bin_target
        return free_bin_target(self.points, target, (.052, .052), "yellow_cylinder")

    def test_avoid_stack_and_prior_drop(self):
        import math
        p = self.points
        p[(abs(p[:, 0] - .5) < .025) & (abs(p[:, 1] - .355) < .025), 2] = .11
        x, y, height = self.choose()
        self.assertEqual(height, .11)
        self.assertGreater(math.hypot(x - .5, y - .355), .06)
        p[(abs(p[:, 0] - x) < .026) & (abs(p[:, 1] - y) < .026), 2] = .089
        x2, y2, _ = self.choose()
        self.assertGreater(math.hypot(x - x2, y - y2), .06)

    def test_hidden_corner_and_full_bin(self):
        self.points[self.points[:, 0] < .55, 2] = .5
        with self.assertRaises(ValueError):
            self.choose("top left corner of the green bin")
        self.assertGreater(self.choose()[0], .55)
        self.points[:, 2] = .08
        with self.assertRaises(ValueError):
            self.choose()

    def test_five_objects_on_clear_floor(self):
        from pick_place import free_bin_target
        floor = self.points
        for name, width, depth in [
                ("red_cube", .050, .050), ("blue_cube", .050, .050),
                ("yellow_cylinder", .052, .052), ("purple_block", .045, .095),
                ("orange_sphere", .061, .061)]:
            x, y, _ = free_bin_target(floor, "green bin", (width, depth), name)
            self.assertLessEqual(abs(x - .55) + width / 2, .16)
            self.assertLessEqual(abs(y - .37) + depth / 2, .11)
            patch = (abs(floor[:, 0] - x) < width / 2) & (abs(floor[:, 1] - y) < depth / 2)
            self.assertTrue(patch.any())
            self.assertTrue((floor[patch, 2] == .01).all())
            floor[patch, 2] = .08

    def test_cuboid_fits_only_lengthwise(self):
        from pick_place import free_bin_target
        self.points[self.points[:, 0] < .635, 2] = .08
        x, _, _ = free_bin_target(self.points, "green bin", (.045, .095), "purple_block")
        self.assertGreater(x, .66)
        with self.assertRaises(ValueError):
            free_bin_target(self.points, "green bin", (.095, .045), "purple_block")


class PlacementRetryTests(unittest.TestCase):
    def test_only_failed_plans_advance_to_another_target(self):
        from unittest.mock import patch
        for outcomes, expected in [([None, (True, "completed")], 2),
                                   ([(False, "execution timed out")], 1)]:
            node = Mock(use_detection=True, planning_timeout=90.)
            node._plan_task.side_effect = outcomes
            pose = PoseStamped()
            pose.pose.position.z = .163
            with patch("pick_place.free_bin_targets", return_value=[
                    (.555, .395, .110), (.555, .330, .110)]):
                ok, message = PickPlaceNode._run_task(
                    node, "purple_block", .045, pose, False, op="place",
                    destination="green bin", footprint=(.043, .093))
            self.assertEqual(node._plan_task.call_count, expected)
            self.assertEqual(ok, expected == 2)
            last = node._plan_task.call_args.args[2].pose.position
            self.assertAlmostEqual(last.z, .178)
            self.assertAlmostEqual(last.y, .330 if ok else .395)
