import json
import unittest
from unittest.mock import Mock

from planner import preview_goal


class GoalTests(unittest.TestCase):
    def test_both_directions(self):
        for source, dest in [("table", "green bin"), ("green bin", "table")]:
            goal = dict(task="transfer_all", source=source, destination=dest)
            infer = Mock(return_value=json.dumps(goal))
            self.assertEqual(preview_goal("empty the " + source, infer), goal)

    def test_single_continues_to_existing_planner(self):
        infer = Mock(return_value='{"task":"single"}')
        self.assertIsNone(preview_goal("pick up the blue cube", infer))

    def test_unsupported_results_do_not_fall_through(self):
        for raw in ('{"task":"clarify"}', '{"task":"single","tool":"hold"}',
                    '{"task":"transfer_all","source":"table","destination":"table"}'):
            with self.assertRaises(ValueError):
                preview_goal("move some objects", Mock(return_value=raw))
