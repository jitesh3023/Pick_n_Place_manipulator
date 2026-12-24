import unittest
from unittest.mock import patch
import planner


class GraspMenuTest(unittest.TestCase):
    def test_selection(self):
        for choice, expected in [("", "mtc"), ("1", "mtc"), ("2", "graspgenx"),
                                 ("GraspGenX", "graspgenx"), ("exit", None)]:
            with patch("builtins.input", side_effect=["invalid", choice]):
                self.assertEqual(planner.choose_grasp(), expected)

    def test_no_silent_fallback(self):
        with self.assertRaisesRegex(ValueError, "destination"):
            planner.turn(None, None, "pick up the blue cube", "execute", None, [], "graspgenx")

    @patch("planner.state", return_value={"moveit_attached": [], "knuckle_rad": 0})
    @patch("builtins.input", return_value="n")
    def test_confirm_learned_transfer(self, confirm, state):
        with self.assertRaisesRegex(ValueError, "Cancelled GraspGenX"):
            planner.turn(None, None, "pick the blue cube and place it in the green bin",
                         "execute", None, [], "graspgenx")
        confirm.assert_called_once()


class RetrievalRoutingTest(unittest.TestCase):
    @patch("planner.state", return_value={"moveit_attached": [], "knuckle_rad": 0})
    @patch("builtins.input", return_value="n")
    def test_mtc_bin_source_uses_full_transfer(self, confirm, state):
        with self.assertRaisesRegex(ValueError, "Cancelled MTC execution"):
            planner.turn(None, None, "pick the pink cuboid from the green bin and place it on the table",
                         "execute", None, [], "mtc")
        confirm.assert_called_once()
