import unittest
from unittest.mock import patch
import numpy as np
from push_feedback import recover, verify_shift


def block(x):
    return ("green bin", [x, .34, .03], [x+.045, .39, .055])


class Feedback(unittest.TestCase):
    def setUp(self):
        self.before = [block(.40), block(.59)]
        self.delta = np.array([.02, 0])

    def test_reordered(self):
        after = [block(.59), block(.42)]
        self.assertEqual(verify_shift(self.before, 0, self.delta, after[1], after), 1)

    def test_bad_progress(self):
        for after in ([block(.4), block(.59)], [block(.39), block(.59)],
                      [block(.42), block(.60)], [block(.42)], [block(.45), block(.59)]):
            with self.assertRaises(RuntimeError):
                verify_shift(self.before, 0, self.delta, after[0], after)

    @patch("push_feedback.time.sleep")
    @patch("push_feedback.observe")
    @patch("push_feedback.state", return_value={"knuckle_rad": 0., "moveit_attached": []})
    @patch("push_feedback.submit")
    @patch("push_feedback.first_feasible")
    def test_stale(self, choose, submit, state, observe, sleep):
        choose.return_value = ("top-drag", self.delta)
        after = [block(.42), block(.59)]
        observe.return_value = after[0], 2., after
        with self.assertRaisesRegex(RuntimeError, "stale"):
            recover(None, self.before, [(0, "block")], 1.)
        submit.assert_called_once()


    @patch("push_feedback.time.sleep")
    @patch("push_feedback.observe")
    @patch("push_feedback.state", return_value={"knuckle_rad": 0., "moveit_attached": []})
    @patch("push_feedback.submit")
    @patch("push_feedback.first_feasible")
    def test_verified_drag(self, choose, submit, state, observe, sleep):
        choose.return_value = ("top-drag", self.delta/2)
        first = [block(.41), block(.59)]
        second = [block(.59), block(.411)]
        observe.side_effect = [(first[0], 3., first), (second[1], 3.5, second)]
        result = recover(None, self.before, [(0, "block")], 1.)
        self.assertEqual(result, (second, 1, 3.5, "block"))
        submit.assert_called_once()
        self.assertFalse(submit.call_args.kwargs["plan_only"])


class TaskChecks(unittest.TestCase):
    def test_reject_stale_and_unflat_geometry(self):
        from push_task import reconstruct
        from depth_inventory import clusters
        from reposition import shift_options
        x, y = np.mgrid[.395:.705:.002, .265:.475:.002]
        z = np.where((x < .46) & (x > .41) & (y > .32) & (y < .42), .055, .010)
        world = np.column_stack([x.ravel(), y.ravel(), z.ravel()])
        groups = clusters(world)
        d = shift_options(groups, 0, short=True)[0][0]
        req = dict(bounds=groups[0][1:], mode="top-drag", delta=d)
        reconstruct(world, req)
        with self.assertRaisesRegex(ValueError, "clearance"):
            reconstruct(world, dict(req, delta=-d))
        with self.assertRaisesRegex(ValueError, "target changed"):
            reconstruct(world, dict(req, bounds=np.array(req["bounds"])+.01))
        world[(abs(world[:, 0]-.435)<.004) & (abs(world[:, 1]-.38)<.003), 2] -= .003
        with self.assertRaisesRegex(ValueError, "flat"):
            reconstruct(world, req)

    def test_monitor_rejects_wrong_or_stale_session(self):
        from push_task import Monitor
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import json
        import time
        with TemporaryDirectory() as root:
            monitor = Monitor(1, [])
            monitor.path = Path(root)/"sample.json"
            status = monitor.path.with_suffix(".status")
            for stamp, token in [(time.monotonic()-3, monitor.token), (time.monotonic(), "wrong")]:
                status.write_text(json.dumps([stamp, token, 1., .1]))
                self.assertFalse(monitor.ready())
                self.assertFalse(monitor.path.exists())
            status.write_text(json.dumps([time.monotonic(), monitor.token, 1., .1]))
            self.assertTrue(monitor.ready())
            self.assertEqual(monitor.peak, 1.)

    def test_latched_force_report_is_scoped_to_request(self):
        from push_task import Monitor
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import json
        with TemporaryDirectory() as root:
            monitor = Monitor(1, [])
            monitor.path = Path(root)/"sample.json"
            status = monitor.path.with_suffix(".status")
            status.write_text(json.dumps([0., monitor.token, 7.472, .1]))
            self.assertIn("7.47 N > 7.00 N", monitor.failure("timeout"))
            self.assertFalse(monitor.ready())
            status.write_text(json.dumps([0., "other", 7.472, .1]))
            self.assertIn("timeout", monitor.failure("timeout"))
