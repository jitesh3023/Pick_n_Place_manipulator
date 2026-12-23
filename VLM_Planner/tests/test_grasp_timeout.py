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
