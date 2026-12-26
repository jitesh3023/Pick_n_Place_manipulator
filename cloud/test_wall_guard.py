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
