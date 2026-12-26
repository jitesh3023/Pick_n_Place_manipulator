from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from pick_place import KNUCKLE, PickPlaceNode


class PauseTests(unittest.TestCase):
    def setUp(self):
        self.node = Mock()
        self.approach = SimpleNamespace(joint_names=["elbow"], points=[SimpleNamespace(positions=[1.])])
        self.good = ([], {"elbow": 1.004, KNUCKLE: .0012})

    def check(self):
        PickPlaceNode._check_pause(self.node, self.approach, 0.)
        self.node._execute.assert_not_called()

    @patch("pick_place.time.sleep")
    def test_settling(self, sleep):
        self.node._learned_hand.side_effect = [([], {"elbow": .96, KNUCKLE: 0.}), self.good, self.good]
        self.check()
        self.assertEqual(self.node._learned_hand.call_count, 3)
        self.node._execute.assert_not_called()

    def test_timeout(self):
        for joint in ("elbow", KNUCKLE):
            self.node._learned_hand.return_value = ([], {**self.good[1], joint: .5})
            with patch("pick_place.time.monotonic", side_effect=[0., 2.1]):
                with self.assertRaisesRegex(RuntimeError, joint):
                    self.check()

    def test_invalid_state_stops_immediately(self):
        for state in ((["cube"], {}), ([], {}), ([], {"elbow": float("nan")})):
            self.node._learned_hand.return_value = state
            with self.assertRaises(RuntimeError):
                self.check()
