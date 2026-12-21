import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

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
            self.assertEqual(list(obstacle.primitives[0].dimensions), [.24, .21, .095])
