import json
import unittest
from unittest.mock import patch

from transfer import transfer_one, transfer_query


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.choice = {"id": "D1", "destination": "green bin"}
        self.groups = [("table", [.25, -.345, .03], [.345, -.3, .045])]
        self.labels = [["purple rectangle"]]

    def run_one(self, execute, grasp="mtc"):
        transfer_one(None, self.choice, self.groups, self.labels, grasp, execute)

    @patch("transfer.submit")
    def test_preview(self, submit):
        self.run_one(False)
        submit.assert_called_once()
        self.assertTrue(submit.call_args.kwargs["plan_only"])
        payload = json.loads(submit.call_args.args[1].removeprefix("inventory_transfer "))
        self.assertEqual(payload["name"], "purple block")
        self.assertEqual(payload["grasp"], "mtc")
        self.assertAlmostEqual(payload["bounds"][0], .2975)

    @patch("transfer.state", return_value={"moveit_attached": [], "knuckle_rad": .001})
    @patch("transfer.submit")
    @patch("transfer.verify_placement")
    def test_confirmed_reverse(self, verify, submit, state):
        self.choice["destination"] = "table"
        self.groups = [("green bin", [.45,.33,.03], [.545,.375,.055])]
        self.run_one(True, "graspgenx")
        submit.assert_called_once()
        self.assertFalse(submit.call_args.kwargs["plan_only"])
        self.assertIn("graspgenx", submit.call_args.args[1])
        self.assertEqual(state.call_count, 2)
        verify.assert_called_once_with(None, "purple block", "table", self.groups, 0)

    @patch("transfer.state", return_value={"moveit_attached": [], "knuckle_rad": .001})
    @patch("transfer.submit", side_effect=RuntimeError("timeout"))
    def test_no_retry(self, submit, state):
        with self.assertRaises(RuntimeError):
            self.run_one(True)
        submit.assert_called_once()

    def test_resolve_aliases(self):
        bounds = [.673,.077,.079,.054,.052]
        self.assertEqual(transfer_query(["yellow sphere","yellow circle"],bounds,"table"),
                         "yellow cylinder")
        self.assertEqual(transfer_query(["striped pouch"], bounds, "table"), "striped pouch")
        with self.assertRaises(ValueError):
            transfer_query(["yellow sphere","red block"],bounds,"table")

    @patch("transfer.state", return_value={"moveit_attached": [], "knuckle_rad": .001})
    @patch("transfer.submit")
    @patch("transfer.verify_placement")
    def test_missing_rechecks_vision_only(self, verify, submit, state):
        from transfer import MissingObject, MissingDetection
        verify.side_effect = MissingDetection("not visible")
        result = transfer_one(None, self.choice, self.groups, self.labels, "mtc", True)
        self.assertEqual(result, MissingObject("purple block"))
        self.assertEqual(verify.call_count, 2)
        submit.assert_called_once()
