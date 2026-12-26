from pathlib import Path
import os
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from pick_place import active_guard, PickPlaceNode, ExecuteTaskSolution


class GuardSessionTests(unittest.TestCase):
    def test_missing_paused_and_stale(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "guard"
            self.assertIsNone(active_guard(path))
            for state, age in (("active", 3), ("stopped", 0), ("starting", 0), ("active", -5)):
                path.write_text(f"{state} {os.getpid()} {time.monotonic()-age}")
                self.assertIsNone(active_guard(path))
            path.write_text(f"active {os.getpid()} {time.monotonic()}")
            self.assertEqual(active_guard(path), os.getpid())

    def test_guard_loss_before_send(self):
        node = Mock(guard_session=42)
        with patch("pick_place.active_guard", return_value=None):
            ok, _ = PickPlaceNode._execute(node, ExecuteTaskSolution.Goal().solution)
        self.assertFalse(ok)
        node.execute_client.send_goal_async.assert_not_called()

    def test_guard_loss_cancels_active_goal(self):
        node = Mock(guard_session=42)
        future = node.execute_client.send_goal_async.return_value
        future.add_done_callback.side_effect = lambda callback: callback(future)
        with patch("pick_place.active_guard", side_effect=[42, None]):
            ok, _ = PickPlaceNode._execute(node, ExecuteTaskSolution.Goal().solution)
        self.assertFalse(ok)
        future.result.return_value.cancel_goal_async.assert_called_once()
