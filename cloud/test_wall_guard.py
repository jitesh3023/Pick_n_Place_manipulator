import unittest
from wall_guard import ContactGuard, TIPS, ROBOT


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.guard = ContactGuard()
        self.guard.step(.01)

    def touch(self, force=1., link=sorted(TIPS)[0], side="left", x=.39, z=.04, depth=.0001):
        self.guard.contact(link, side, (x, .37, z), (1., 0., 0.), (force*.01, 0., 0.), -depth)

    def test_light_touch_and_release(self):
        for _ in range(8):
            self.touch()
            self.guard.step(.01)
        for _ in range(6):
            self.guard.step(.01)
        self.touch()
        self.assertFalse(self.guard.reason)
        self.assertAlmostEqual(self.guard.elapsed, .01)

    def test_isaac_bin_contact(self):
        self.guard = ContactGuard(allow_gripper_contact=True)
        self.guard.step(.01)
        for part in ("base_link", "left_finger_link", "right_finger_tip_link"):
            self.touch(link=ROBOT+"robotiq_85_"+part, side="right")
        self.assertFalse(self.guard.reason)
        self.touch(link=ROBOT+"wrist_3_link")
        self.assertTrue(self.guard.reason)

    def test_forbidden_contacts(self):
        for event in (dict(link=ROBOT+"wrist_3_link"), dict(side="floor"),
                      dict(z=.095), dict(x=.38), dict(force=float("nan")),
                      dict(depth=.0006), dict(force=2.1)):
            self.setUp()
            self.touch(**event)
            self.assertTrue(self.guard.reason, event)

    def test_aggregate_force_and_latch(self):
        self.touch(force=1.1)
        self.touch(force=1.1)
        message = self.guard.reason
        self.assertIn("2.20 N", message)
        self.guard.step(.01)
        self.touch()
        self.assertEqual(self.guard.reason, message)

    def test_duration(self):
        for _ in range(11):
            self.touch()
            self.guard.step(.01)
        self.assertIn("0.110 s", self.guard.reason)


class PushGuardTests(unittest.TestCase):
    def test_limits(self):
        from wall_guard import PushGuard
        for link, pos, force, depth in ((ROBOT+"wrist", .44, 1., .0001),
                                       (sorted(TIPS)[0], .6, 1., .0001),
                                       (sorted(TIPS)[0], .44, 6.01, .0001),
                                       (sorted(TIPS)[0], .44, 1., .002)):
            guard = ContactGuard()
            guard.step(.01)
            push = PushGuard(guard)
            push.token = "test"
            push.bounds = [[.40, .3, .01], [.48, .4, .06]]
            push.contact(sorted(TIPS)[0], "target", (.44, .35, .05), (.01, 0., 0.), -.0001)
            self.assertFalse(guard.reason)
            self.assertEqual(push.peak, 1.)
            push.contact(link, "target", (pos, .35, .05), (force*.01, 0., 0.), -depth)
            self.assertTrue(guard.reason)

    def test_seven_newton_boundary(self):
        from wall_guard import PushGuard
        guard = ContactGuard()
        guard.step(1/64)
        push = PushGuard(guard)
        push.token = "test"
        push.bounds = [[.40, .3, .01], [.48, .4, .06]]
        for force in (5.47, 1.53):
            push.contact(sorted(TIPS)[0], "target", (.44, .35, .05),
                         (force/64, 0., 0.), -.0001)
        self.assertAlmostEqual(push.peak, 7.)
        self.assertFalse(guard.reason)
        push.contact(sorted(TIPS)[1], "target", (.44, .35, .05), (.01/64, 0., 0.), -.0001)
        self.assertIn("7.01 N", guard.reason)
