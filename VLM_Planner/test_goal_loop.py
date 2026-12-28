import unittest
from unittest.mock import Mock, patch

from goal_loop import run_goal
from transfer import MissingObject


def item(x, area="table"):
    return (area, [x, -.2, .02], [x+.05, -.15, .05])


A, B = item(.3), item(.6)
BIN = ("green bin", [.4, .3, .02], [.45, .35, .06])


def scene(groups, stamp):
    return groups, [["object"] for _ in groups], stamp


class GoalLoopTests(unittest.TestCase):
    def setUp(self):
        self.confirm = self.enterContext(patch("builtins.input", return_value="y"))
        for name in ("observe_scene", "transfer_one", "depth_scan"):
            self.__dict__[name] = self.enterContext(patch("goal_loop." + name))
        self.goal = dict(task="transfer_all", source="table", destination="green bin")
        self.infer = Mock(return_value='{"id":"D1"}')

    def run_goal(self, execute=True):
        return run_goal(None, self.goal, "mtc", execute, self.infer, None)

    def test_miss_skipped_across_reordered_bin_scans(self):
        from verification import MissedPick
        self.goal.update(source="green bin", destination="table")
        other = item(.6, "green bin")
        self.observe_scene.side_effect = [scene([BIN, other], 1), scene([other, BIN], 3),
                                          scene([BIN, A], 5)]
        self.depth_scan.return_value = ([other, BIN], 4)
        self.transfer_one.side_effect = [MissedPick("orange sphere", 2), True]
        self.assertEqual(run_goal(None, self.goal, "graspgenx", True, self.infer, None), 1)
        self.assertEqual(self.transfer_one.call_count, 2)
        self.confirm.assert_called_once()

    def test_screening_fallback_only_before_motion(self):
        from transfer import NoGrasp
        self.observe_scene.return_value = scene([A, B], 1)
        self.infer.side_effect = ['{"id":"D1"}', '{"id":"D2"}']
        self.transfer_one.side_effect = [NoGrasp("blocked"), False]
        run_goal(None, self.goal, "graspgenx", True, self.infer, None)
        self.assertEqual([c.args[1]["id"] for c in self.transfer_one.call_args_list], ["D1", "D2"])
        self.confirm.assert_called_once()

    def test_blocked_observation_needs_unchanged_scene(self):
        from transfer import ObservationBlocked
        self.observe_scene.return_value = scene([A, B], 1)
        self.depth_scan.return_value = ([B, A], 2)
        self.infer.side_effect = ['{"id":"D1"}', '{"id":"D2"}']
        self.transfer_one.side_effect = [ObservationBlocked("home"), False]
        run_goal(None, self.goal, "graspgenx", True, self.infer, None)
        self.assertEqual(self.transfer_one.call_count, 2)
        self.confirm.assert_called_once()
        self.infer.side_effect = ['{"id":"D1"}']
        self.depth_scan.return_value = ([B], 2)
        self.transfer_one.side_effect = ObservationBlocked("home")
        with self.assertRaisesRegex(RuntimeError, "disappeared"):
            run_goal(None, self.goal, "graspgenx", True, self.infer, None)

    @patch("push_strategies.screen_path")
    def test_bin_preview_runs_strategies_without_motion_prompt(self, screen):
        goal = dict(task="transfer_all", source="green bin", destination="table")
        self.observe_scene.return_value = scene([BIN], 1)
        screen.side_effect = lambda groups, i, delta, mode: (
            "86 local waypoints passed static checks" if mode == "top-drag" else "collision")
        run_goal(None, goal, "graspgenx", False, self.infer, None)
        self.assertEqual(list(dict.fromkeys(c.args[3] for c in screen.call_args_list)),
                         ["open", "closed", "single+", "single-", "top-drag"])
        self.confirm.assert_not_called()
        self.assertFalse(self.transfer_one.call_args.args[-1])

    @patch("goal_loop.recover", return_value=None)
    def test_recovery_after_blocked_observation_uses_new_ids(self, show):
        from transfer import ObservationBlocked
        goal = dict(task="transfer_all", source="green bin", destination="table")
        self.observe_scene.return_value = scene([BIN, A], 1)
        self.depth_scan.return_value = ([A, BIN], 2)
        self.transfer_one.side_effect = ObservationBlocked("home")
        with self.assertRaisesRegex(RuntimeError, "Goal incomplete"):
            run_goal(None, goal, "graspgenx", True, self.infer, None)
        show.assert_called_once_with(None, [A, BIN], [(1, "object")], 2)
        self.transfer_one.assert_called_once()

    @patch("goal_loop.recover")
    def test_one_push_and_retry_verified_id(self, recover):
        from transfer import ObservationBlocked
        goal = dict(task="transfer_all", source="green bin", destination="table")
        self.observe_scene.side_effect = [scene([BIN, A], 1), scene([A, B], 6)]
        self.depth_scan.side_effect = [([BIN, A], 2), ([B, A], 7)]
        self.transfer_one.side_effect = [ObservationBlocked("home"), True]
        recover.return_value = ([A, BIN], 1, 5, "object")
        self.assertEqual(run_goal(None, goal, "graspgenx", True, self.infer, None), 1)
        self.assertEqual(self.transfer_one.call_args.args[1]["id"], "D2")
        self.confirm.assert_called_once()
        recover.assert_called_once()

    @patch("goal_loop.recover")
    def test_retry_blocked_cannot_push_same_label_again(self, recover):
        from transfer import ObservationBlocked
        goal = dict(task="transfer_all", source="green bin", destination="table")
        self.observe_scene.return_value = scene([BIN], 1)
        self.depth_scan.side_effect = [([BIN], 2), ([BIN], 6)]
        self.transfer_one.side_effect = ObservationBlocked("home")
        recover.return_value = ([BIN], 0, 5, "object")
        with self.assertRaisesRegex(RuntimeError, "Goal incomplete"):
            run_goal(None, goal, "graspgenx", True, self.infer, None)
        recover.assert_called_once()
        self.assertEqual(self.transfer_one.call_count, 2)
        self.confirm.assert_called_once()

    def test_two_transfers_with_new_ids(self):
        self.observe_scene.side_effect = [scene([B, A], 1), scene([A, BIN], 2), scene([BIN], 3)]
        self.transfer_one.return_value = True
        self.depth_scan.return_value = ([BIN], 4)
        self.assertEqual(self.run_goal(), 2)
        self.confirm.assert_called_once()
        self.assertEqual(self.transfer_one.call_count, 2)
        self.assertEqual(self.infer.call_count, 2)
        self.assertEqual(self.transfer_one.call_args.args[2][0], A)

    def test_preview_cancel_and_unverified_stop(self):
        self.observe_scene.return_value = scene([A, B], 1)
        for execute, result in [(False, True), (True, None), (True, False)]:
            self.transfer_one.reset_mock()
            self.transfer_one.return_value = result
            self.assertEqual(self.run_goal(execute), 0)
            self.transfer_one.assert_called_once()
            self.assertEqual(self.transfer_one.call_args.args[-1], execute)

    def test_stale_missing_or_no_progress(self):
        for after in (scene([B], 1), scene([], 2), scene([A, B], 2)):
            self.transfer_one.reset_mock()
            self.observe_scene.side_effect = [scene([A, B], 1), after]
            self.transfer_one.return_value = True
            with self.assertRaises(RuntimeError):
                self.run_goal()
            self.transfer_one.assert_called_once()

    def test_decline_and_new_goal_require_fresh_approval(self):
        self.observe_scene.return_value = scene([A], 1)
        self.confirm.side_effect = ["y", "", "n"]
        self.transfer_one.return_value = False
        for _ in range(3):
            self.assertEqual(self.run_goal(), 0)
        self.assertEqual(self.confirm.call_count, 3)
        self.transfer_one.assert_called_once()

    def test_no_prompt_in_preview_or_empty_scene(self):
        self.observe_scene.side_effect = [scene([A], 1), scene([], 2)]
        self.depth_scan.return_value = ([], 3)
        self.run_goal(False)
        self.run_goal()
        self.confirm.assert_not_called()

    def test_missing_first_continues_once_without_new_approval(self):
        self.observe_scene.side_effect = [scene([A, B], 1), scene([B], 2), scene([BIN], 4)]
        self.depth_scan.side_effect = [([B], 3), ([BIN], 5)]
        self.transfer_one.side_effect = [MissingObject("ball"), True]
        with patch("builtins.print") as report:
            self.assertEqual(self.run_goal(), 1)
        report.assert_any_call("Goal incomplete. Missing or unverified:", "ball")
        self.assertEqual(self.transfer_one.call_count, 2)
        self.confirm.assert_called_once()

    def test_missing_stops_on_unexpected_destination_or_stale_scan(self):
        for after, later in [([B, BIN], 3), ([B], 2), ([A, B], 3)]:
            self.transfer_one.reset_mock()
            self.observe_scene.side_effect = [scene([A, B], 1), scene([B], 2)]
            self.depth_scan.return_value = (after, later)
            self.transfer_one.return_value = MissingObject("ball")
            with self.assertRaises(RuntimeError):
                self.run_goal()
            self.transfer_one.assert_called_once()

    def test_reverse(self):
        self.goal.update(source="green bin", destination="table")
        self.observe_scene.side_effect = [scene([BIN], 1), scene([A], 2)]
        self.transfer_one.return_value = True
        self.depth_scan.return_value = ([A], 3)
        self.assertEqual(self.run_goal(), 1)
        self.assertEqual(self.transfer_one.call_args.args[1]["destination"], "table")

    def test_unnamed_and_inconsistent_empty(self):
        self.observe_scene.return_value = ([A], [[]], 1)
        self.assertEqual(self.run_goal(), 0)
        self.observe_scene.return_value = scene([], 2)
        self.depth_scan.return_value = ([A], 3)
        with self.assertRaises(RuntimeError):
            self.run_goal()
        self.transfer_one.assert_not_called()

    def test_no_retry_after_error(self):
        self.observe_scene.return_value = scene([A], 1)
        self.transfer_one.side_effect = RuntimeError("timeout")
        with self.assertRaises(RuntimeError):
            self.run_goal()
        self.transfer_one.assert_called_once()


class AliasTests(unittest.TestCase):
    def test_alternates_require_observed_description_and_matching_size(self):
        from goal_loop import alternate_queries
        queries = alternate_queries("table", [A, BIN], [
            ("black square with red square", None, None),
            ("blue rectangular block", None, None),
            ("black rectangular block", None, None)])
        self.assertEqual(queries, ["red cube", "blue cube"])
        self.assertEqual(alternate_queries("table", [A], []), [])


class FallbackTests(unittest.TestCase):
    def test_only_explicit_no_motion_failures(self):
        from transfer import no_motion_failure
        self.assertTrue(no_motion_failure("No valid GraspGenX pose for part after 3 detections. No motion requested."))
        self.assertTrue(no_motion_failure("GraspGenX part -> table: no complete plan returned (planning budget 90s). No movement requested. Check /tmp/pick-task.log for rejected paths."))
        for message in ("controller timed out", "Placement unverified", "No matching cloud response",
                        "GraspGenX part -> table: execution failed"):
            self.assertFalse(no_motion_failure(message))
