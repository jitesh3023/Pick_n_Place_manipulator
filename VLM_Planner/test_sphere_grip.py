import unittest

from planner import check_sphere_grip


class SphereGripTest(unittest.TestCase):
    def test_empty_or_fully_closed(self):
        for angle in (0, .339, .6893):
            with self.assertRaises(RuntimeError):
                check_sphere_grip(dict(moveit_attached=["orange_sphere"], knuckle_rad=angle))

    def test_loaded_or_other_object(self):
        for name, angle in (("orange_ball", .269), ("orange_sphere", .294), ("red_cube", .465)):
            check_sphere_grip(dict(moveit_attached=[name], knuckle_rad=angle))
