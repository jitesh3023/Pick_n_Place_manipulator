import unittest
from planner import validate, PICK


class TestPlanner(unittest.TestCase):
    def test_allowed(self):
        self.assertEqual(validate('{"action":"move","direction":"right","mm":100}'),
                         ("right", .1))
        self.assertEqual(validate('{"action":"pick"}'), ("pick", PICK))

    def test_rejected(self):
        for raw in ['{"action":"pick","execute":true}', '[]', 'not JSON',
                    '{"action":"unsupported"}', '{"action":"move","direction":"forward","mm":5}']:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                validate(raw)
        for value in ["true", "-10", "0", "201", "NaN", "null"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate('{"action":"move","direction":"up","mm":' + value + '}')

    def test_ambiguous(self):
        with self.assertRaisesRegex(ValueError, "distance and reference frame"):
            validate('{"action":"clarify"}')

    def test_invented_distance_or_frame(self):
        from planner import checked_action
        raw = '{"action":"move","direction":"right","mm":100}'
        for text in ("go right", "go right in camera view", "go right 10 cm",
                     "move 2 cm right on screen", "go 10 cm left on screen"):
            with self.assertRaises(ValueError):
                checked_action(text, raw)
        self.assertEqual(checked_action("ten centimetres right in camera view", raw), ("right", .1))

class TestDirectMove(unittest.TestCase):
    def test_camera_word_order(self):
        from planner import direct_move
        for text in ("go right 5 cm in camera view", "5 cm right in camera view",
                     "move 50mm right in camera view"):
            self.assertEqual(direct_move(text), ("right", .05))
        self.assertEqual(direct_move("go right 20 cm in camera view"), ("right", .2))
        self.assertIsNone(direct_move("slide left by 4 cm on screen"))

    def test_missing_and_out_of_bounds(self):
        from planner import direct_move
        for text in ("go right 20 cm", "go right", "go right 21 cm in camera view"):
            with self.assertRaises(ValueError):
                direct_move(text)
