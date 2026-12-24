import json
import unittest
from unittest.mock import Mock

from selection import gap_mm, select_next


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.goal = dict(task="transfer_all", source="table", destination="green bin")
        self.groups = [
            ("green bin", [.40, .30, .03], [.45, .35, .06]),
            ("table", [.30, -.2, .02], [.35, -.15, .05]),
            ("table", [.37, -.2, .02], [.42, -.15, .05]),
        ]
        self.labels = [["mug"], ["yellow sphere", "yellow circle"], []]

    def test_original_id_and_combined_names(self):
        infer = Mock(return_value='{"id":"D2"}')
        choice = select_next(self.goal, self.groups, self.labels, infer)
        self.assertEqual(choice["destination"], "green bin")
        self.assertEqual(choice["description"], "yellow sphere / yellow circle")
        self.assertEqual(choice["gap_mm"], 20)  # unnamed neighbor still counts
        self.assertEqual(list(json.loads(infer.call_args.args[1])["candidates"]), ["D2"])

    def test_reverse_and_wall_distance(self):
        self.goal.update(source="green bin", destination="table")
        choice = select_next(self.goal, self.groups, self.labels, Mock(return_value='{"id":"D1"}'))
        self.assertEqual(choice["gap_mm"], 10)
        self.assertEqual(choice["destination"], "table")

    def test_empty_or_unmatched_source(self):
        infer = Mock()
        self.assertIsNone(select_next(self.goal, self.groups, [[], [], []], infer))
        self.assertIsNone(select_next(self.goal, [], [], infer))
        infer.assert_not_called()

    def test_reject_wrong_source_unmatched_invented_or_extra_fields(self):
        for reply in ('{"id":"D1"}', '{"id":"D3"}', '{"id":"D9"}',
                      '{"id":"D2","tool":"hold"}', 'bad JSON'):
            with self.assertRaises(ValueError):
                select_next(self.goal, self.groups, self.labels, Mock(return_value=reply))

    def test_table_object_near_bin(self):
        self.assertEqual(gap_mm([("table", [.31,.3,.01], [.36,.35,.05])], 0), 20)
