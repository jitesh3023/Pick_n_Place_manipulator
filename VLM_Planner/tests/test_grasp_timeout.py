"""Run with the grasp node's ROS and Python environment."""
import unittest
from unittest.mock import Mock, patch

import numpy as np
from grasp_validation import Validator


class TimeoutTests(unittest.TestCase):
    def setUp(self):
        self.validator = Validator.__new__(Validator)
        self.validator.node = Mock()
        self.validator.prepare = Mock()
        self.validator.ik = Mock()
        self.validator.executor = Mock()
        self.validator.names = ['joint']
        self.validator.current = np.zeros(1)

    @patch("grasp_validation.required_opening", return_value=.060)
    def test_table_collision_rescreens_at_full_opening(self, opening):
        v = self.validator
        v.set_opening = Mock(side_effect=[.25, 0.])
        v.check = Mock(side_effect=["collision 25 mm before TCP", (1., .03)])
        accepted = v.rank([(np.eye(4), .9)], float("inf"), np.zeros((50, 3)))
        self.assertEqual(len(accepted), 1)
        self.assertEqual(v.check.call_count, 2)
        v.set_opening.assert_called_with(.085)
        self.assertEqual(v.pregrasp_angle, 0.)

    def test_table_box_requires_exact_cloud_header(self):
        from moveit_msgs.msg import CollisionObject
        from shape_msgs.msg import SolidPrimitive
        from std_msgs.msg import Header
        v = self.validator
        v.scene = Mock()
        box = CollisionObject(primitives=[SolidPrimitive(type=SolidPrimitive.BOX)])
        box.header.frame_id = "world"
        box.header.stamp.sec = 12
        v.boxes = [box]
        header = Header(frame_id="world")
        header.stamp.sec = 13
        with self.assertRaisesRegex(RuntimeError, "No matching"):
            v.add_target_box(header, 0.)
        v.scene.apply_collision_object.assert_not_called()
        v.add_target_box(box.header, float("inf"))
        v.scene.apply_collision_object.assert_called_once_with(box)

    def test_timeout_discards_only_failed_pose(self):
        v = self.validator
        future = v.ik.call_async.return_value
        future.done.return_value = False
        original = v.check
        v.check = Mock(side_effect=lambda pose, end:
                       original(pose, end) if pose is failed else (1., .03))
        failed, valid = np.eye(4), np.eye(4)
        result = v.rank([(failed, .99), (valid, .8)], float('inf'))
        future.cancel.assert_called_once()
        self.assertEqual(len(result), 1)
        self.assertIs(result[0][0], valid)

    @patch('grasp_validation.monotonic', side_effect=[0., 31.])
    def test_deadline_keeps_only_completed_grasps(self, clock):
        v = self.validator
        v.check = Mock(return_value=(1., .03))
        result = v.rank([('complete', .7), ('late', .99)], 30.)
        self.assertEqual([pose for pose, _ in result], ['complete'])
        v.check.assert_called_once()

    def test_deadline_during_approach_rejects_pose(self):
        v = self.validator
        self.assertEqual(v.check(np.eye(4), 0.), 'screening deadline')
        v.ik.call_async.assert_not_called()


class CloudRejectionTests(unittest.TestCase):
    def test_rejected_cloud_returns_matching_empty_selection(self):
        from grasp_preview import GraspPreview
        from sensor_msgs_py.point_cloud2 import create_cloud_xyz32
        from std_msgs.msg import Header
        header = Header(frame_id="world")
        header.stamp.sec = 123
        cloud = create_cloud_xyz32(header, [[.31, .29, .05]] * 310 + [[.38, .17, .60]] * 7)
        node = Mock()
        GraspPreview.on_cloud(node, cloud)
        node.predict.assert_not_called()
        node.selected.publish.assert_called_once()
        response = node.selected.publish.call_args.args[0]
        self.assertEqual(response.header, header)
        self.assertEqual(len(response.poses), 0)
