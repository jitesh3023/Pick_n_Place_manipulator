import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from geometry_msgs.msg import PoseStamped, Vector3

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from pick_place import retrieval_bin, table_spot_reserved
from moveit_msgs.msg import CollisionObject
from shape_msgs.msg import SolidPrimitive


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.block = SimpleNamespace(pose=PoseStamped(), size=Vector3(x=.045, y=.095, z=.045))
        pos = self.block.pose.pose.position
        pos.x, pos.y, pos.z = .55, .37, .0325

    def test_tracked_sphere_reserves_depth_clear_table_spot(self):
        obj = CollisionObject(id="orange_sphere")
        obj.header.frame_id = "world"
        obj.pose.position.x, obj.pose.position.y = .50, -.20
        obj.primitives = [SolidPrimitive(type=SolidPrimitive.SPHERE, dimensions=[.03])]
        scene = {obj.id: obj}
        self.assertTrue(table_spot_reserved(scene, "red_cube", .50, -.20))
        self.assertFalse(table_spot_reserved(scene, "red_cube", .32, -.25))
        self.assertFalse(table_spot_reserved(scene, obj.id, .50, -.20))

    def test_protect_neighbors_without_filling_bin(self):
        points = np.array([[.55, .37, .055]]*110 + [[.65, .42, .06]])
        obj = retrieval_bin(points, self.block)
        self.assertEqual(len(obj.primitives), 6)  # floor, four walls, one neighbor
        self.assertLess(obj.primitives[0].dimensions[2], .01)
        self.assertAlmostEqual(obj.primitive_poses[-1].position.x, .65, delta=.006)

    def test_no_bin_data(self):
        with self.assertRaises(ValueError):
            retrieval_bin(np.zeros((200, 3)), self.block)


class FilteredDepthTests(unittest.TestCase):
    def test_raw_table_coverage(self):
        from pick_place import validate_table_depth
        points = np.array([[x, y, 0.] for x in np.linspace(.1, .8, 30)
                           for y in np.linspace(-.4, .4, 30)])
        validate_table_depth(points, 0.)
        for bad in (points[:0], points * .01, points + [0, 0, .1], np.full_like(points, np.nan)):
            with self.assertRaises(RuntimeError):
                validate_table_depth(bad, 0.)


class ObstructionTests(unittest.TestCase):
    def test_wrist_is_not_bin_contents(self):
        target = SimpleNamespace(pose=PoseStamped(), size=Vector3(x=.045, y=.095, z=.045))
        with self.assertRaisesRegex(ValueError, "Move the arm home"):
            retrieval_bin(np.array([[.55, .37, .01]]*150 + [[.50, .33, .61]]), target)


class CuboidGraspTests(unittest.TestCase):
    def test_long_axis_offsets(self):
        from pick_place import cuboid_grasps
        from shape_msgs.msg import SolidPrimitive
        block = SimpleNamespace(header=PoseStamped().header, pose=PoseStamped().pose)
        block.primitives = [SolidPrimitive(dimensions=[.095, .045, .045])]
        poses = list(cuboid_grasps(block))
        xs = [p.pose.position.x for p in poses]
        self.assertTrue(min(xs) < 0 < max(xs))
        self.assertLess(max(xs), .0475)
        self.assertTrue(all(abs(p.pose.position.y) < 1e-6 for p in poses))
        self.assertAlmostEqual(abs(poses[0].pose.orientation.z), 2**-.5)


class SelectionGuardTests(unittest.TestCase):
    def test_moved_or_different_object(self):
        from pick_place import matches_selection
        result = SimpleNamespace(pose=PoseStamped(), size=Vector3(x=.05, y=.05, z=.05))
        pos = result.pose.pose.position
        pos.x, pos.y, pos.z = .5, -.2, .025
        expected = [.5, -.2, .05, .05, .05]
        self.assertTrue(matches_selection(result, expected))
        pos.x += .04
        self.assertFalse(matches_selection(result, expected))
        pos.x = .5
        result.size.x = .095
        self.assertFalse(matches_selection(result, expected))


class BinBallTests(unittest.TestCase):
    def test_tilted_grasps_preserve_center_and_level_jaws(self):
        from pick_place import bin_ball_grasps
        seed = PoseStamped()
        seed.pose.position.x, seed.pose.position.y = .651, .424
        poses = list(bin_ball_grasps(seed))
        self.assertTrue(poses)
        for tcp in poses:
            self.assertEqual(tcp.pose.position, seed.pose.position)
            q = tcp.pose.orientation
            self.assertAlmostEqual(q.x*q.x + q.y*q.y + q.z*q.z + q.w*q.w, 1.)
            self.assertAlmostEqual(2*(q.x*q.z - q.w*q.y), 0.)
            self.assertLess(1 - 2*(q.x*q.x + q.y*q.y), -.9)


class ReleaseTests(unittest.TestCase):
    def test_open_dwell_with_time_carry(self):
        from pick_place import add_release_pause
        from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
        trajectory = JointTrajectory(joint_names=["robotiq_85_left_knuckle_joint"])
        point = JointTrajectoryPoint(positions=[.0], velocities=[.0])
        point.time_from_start.nanosec = 800000000
        trajectory.points.append(point)
        sub = SimpleNamespace(trajectory=SimpleNamespace(joint_trajectory=trajectory))
        add_release_pause(SimpleNamespace(sub_trajectory=[sub]))
        self.assertEqual(len(trajectory.points), 2)
        last = trajectory.points[-1]
        self.assertEqual((last.time_from_start.sec, last.time_from_start.nanosec), (1,400000000))
        self.assertEqual(last.positions, point.positions)
