import unittest
from unittest.mock import patch

from verification import check_observation, verify_placement


TABLE = ("table", [.25, -.345, .03], [.345, -.3, .045])
BIN = ("green bin", [.421, .381, .02], [.469, .474, .055])


class VerificationTests(unittest.TestCase):
    @patch("verification.time.sleep")
    @patch("verification.observe")
    def test_stable_miss(self, observe, sleep):
        from verification import MissedPick
        observe.side_effect = [(BIN, 1., [BIN]), (BIN, 1.5, [BIN])]
        self.assertEqual(verify_placement(None, "orange sphere", "table", [BIN], 0),
                         MissedPick("orange sphere", 1.5))

    def test_reverse(self):
        check_observation(TABLE, [TABLE], "table", [BIN], 0)

    def test_missed_placement(self):
        with self.assertRaisesRegex(ValueError, "expected green bin"):
            check_observation(TABLE, [TABLE], "green bin", [TABLE], 0)

    def test_already_occupied(self):
        with self.assertRaisesRegex(ValueError, "already"):
            check_observation(BIN, [BIN], "green bin", [TABLE, BIN], 0)

    def test_original_still_present(self):
        with self.assertRaisesRegex(ValueError, "pickup location"):
            check_observation(BIN, [BIN, TABLE], "green bin", [TABLE], 0)

    def test_wrong_height(self):
        other = ("green bin", BIN[1], [.469, .474, .09])
        with self.assertRaisesRegex(ValueError, "dimensions"):
            check_observation(other, [other], "green bin", [TABLE], 0)

    @patch("verification.time.sleep")
    @patch("verification.observe")
    def test_two_distinct_stable_frames(self, observe, sleep):
        observe.side_effect = [(BIN, 1., [BIN]), (BIN, 1.5, [BIN])]
        self.assertTrue(verify_placement(None, "purple block", "green bin", [TABLE], 0))

    @patch("verification.time.sleep")
    @patch("verification.observe")
    def test_stale_or_moving(self, observe, sleep):
        moved = ("green bin", [.451, .381, .02], [.499, .474, .055])
        for hit, stamp in [(BIN, 1.), (moved, 2.)]:
            observe.side_effect = [(BIN, 1., [BIN]), (hit, stamp, [hit])]
            with self.assertRaises(ValueError):
                verify_placement(None, "purple block", "green bin", [TABLE], 0)
