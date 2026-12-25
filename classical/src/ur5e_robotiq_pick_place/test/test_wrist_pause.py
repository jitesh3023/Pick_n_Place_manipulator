from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "VLM_Planner"))
from pick_place import PickPlaceNode, approach_index, KNUCKLE, PoseStamped, CollisionObject, SolidPrimitive


def stage(names, end):
    jt = NS(joint_names=names, points=[NS(positions=[0.]*len(names)), NS(positions=[end]*len(names))])
    return NS(trajectory=NS(joint_trajectory=jt))


class PauseTest(unittest.TestCase):
    def setUp(self):
        arm = [f"joint_{i}" for i in range(6)]
        self.plan = NS(sub_solution=[], sub_trajectory=[stage([KNUCKLE], .19), stage(arm, .1),
                        stage(arm, .2), stage([KNUCKLE], .7), stage(arm, .4)])
        self.target = CollisionObject()
        self.target.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[.05]*3)]
        self.node = Mock()
        self.node._execute.return_value = True, "ok"
        self.node._call.return_value = (NS(error_code=NS(val=1), pose_stamped=[PoseStamped()]), "")
        self.sample = self.enterContext(patch("wrist_refinement.capture_closeup"))
        self.sample.return_value = [.001, -.001]
        self.replan = Mock(return_value=None)

    def perform(self):
        self.assertEqual(approach_index(self.plan), 2)
        return PickPlaceNode._staged_transfer(self.node, self.plan, 2, self.target, .19, self.replan)

    def test_missing_wrist_keeps_every_original_step_once(self):
        self.sample.side_effect = ValueError("out of view")
        self.assertTrue(self.perform()[0])
        self.replan.assert_not_called()
        first, second = [call.args[0] for call in self.node._execute.call_args_list]
        self.assertEqual(first.sub_trajectory + second.sub_trajectory, self.plan.sub_trajectory)

    def test_rejected_replan_uses_original_approach(self):
        self.assertTrue(self.perform()[0])
        self.replan.assert_called_once()
        self.assertEqual(self.node._execute.call_args.args[0].sub_trajectory, self.plan.sub_trajectory[2:])

    def test_correction_is_horizontal_and_uses_only_new_plan(self):
        replacement = object()
        self.replan.return_value = True, replacement
        self.assertTrue(self.perform()[0])
        p = self.replan.call_args.args[0].pose.position
        self.assertEqual((p.x,p.y,p.z), (.001,-.001,0.))
        self.node._execute.assert_called_with(replacement)
        self.assertEqual(self.node._execute.call_count, 2)

    def test_never_retry_motion(self):
        self.node._execute.side_effect = [(True,"ok"), (False,"controller failed")]
        self.assertFalse(self.perform()[0])
        self.assertEqual(self.node._execute.call_count, 2)

    def test_failed_prefix_stops(self):
        self.node._execute.return_value = False, "timeout"
        self.assertFalse(self.perform()[0])
        self.node._execute.assert_called_once()
        self.sample.assert_not_called()
