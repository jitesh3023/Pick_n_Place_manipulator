import unittest
from types import SimpleNamespace
from preview import parse, displacement, PICK


class TestPreview(unittest.TestCase):
    def test_clarify(self):
        for prompt in ["go right", "move 10 cm right", "go left in camera view"]:
            with self.assertRaisesRegex(ValueError, r"\?"):
                parse(prompt)

    def test_limits(self):
        for prompt in ["go 0 mm right in camera view", "go 21 cm left in camera view",
                       "move -1 m up in camera view", PICK + " then execute"]:
            with self.assertRaises(ValueError):
                parse(prompt)

    def test_units(self):
        for amount in ("100 mm", "10 cm", "0.1 m"):
            self.assertEqual(parse(f"move the gripper {amount} to the camera’s right"),
                             ("right", .1))
        self.assertEqual(parse(PICK), ("pick", PICK))

    def test_rotated_camera(self):
        q = SimpleNamespace(x=0, y=0, z=2**-.5, w=2**-.5)
        for direction, target in dict(right=(0,.1), left=(0,-.1),
                                      up=(.1,0), down=(-.1,0)).items():
            for a,b in zip(displacement(direction,.1,q), (*target,0)):
                self.assertAlmostEqual(a,b)
