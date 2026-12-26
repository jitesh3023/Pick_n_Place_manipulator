import math
import unittest
from types import SimpleNamespace as Data

from inventory import location


class InventoryTests(unittest.TestCase):
    def locate(self, x, y, bottom, yaw=0.):
        pose = Data(position=Data(x=x, y=y, z=bottom+.0225),
                    orientation=Data(z=math.sin(yaw/2), w=math.cos(yaw/2)))
        return location(pose, Data(x=.095, y=.045, z=.045))

    def test_table_and_bin(self):
        self.assertEqual(self.locate(.5, -.2, 0), "table")
        self.assertEqual(self.locate(.55, .37, .01), "green bin")

    def test_rotated_footprint_must_clear_wall(self):
        self.assertEqual(self.locate(.68, .37, .01), "unknown")
        self.assertEqual(self.locate(.68, .37, .01, math.pi/2), "green bin")

    def test_uncertain_location(self):
        self.assertEqual(self.locate(.55, .37, .10), "unknown")
        self.assertEqual(self.locate(.55, .24, 0), "unknown")
        self.assertEqual(self.locate(1.2, .1, 0), "unknown")


class DiscoveryTests(unittest.TestCase):
    def test_unlisted_objects_from_image(self):
        from inventory import discover
        from unittest.mock import Mock
        image = object()
        infer = Mock(return_value='{"objects":["White mug","striped pouch"]}')
        self.assertEqual(discover(image, infer), ["white mug", "striped pouch"])
        self.assertIs(infer.call_args.args[0], image)

    def test_empty_image_has_no_default_objects(self):
        from inventory import discover
        self.assertEqual(discover(None, lambda *_: '{"objects":[]}'), [])

    def test_malformed_or_action_output_rejected(self):
        from inventory import discover
        for raw in ('{"tool":"hold"}', '{"objects":"mug"}', '{"objects":["skill:open"]}', 'invalid'):
            with self.assertRaises(ValueError):
                discover(None, lambda *_: raw)


class FusionTests(unittest.TestCase):
    def setUp(self):
        self.group = ("table", [.475, -.225, .04], [.525, -.175, .05])
        self.pose = Data(position=Data(x=.5, y=-.2, z=.025), orientation=Data(z=0., w=1.))
        self.size = Data(x=.05, y=.05, z=.05)

    def test_two_names_one_cluster(self):
        from inventory import fuse
        names = ["yellow sphere", "yellow circular object"]
        labels, unresolved = fuse([self.group], [(n, self.pose, self.size) for n in names])
        self.assertEqual(labels, [names])
        self.assertFalse(unresolved)

    def test_unconfirmed_and_unnamed(self):
        from inventory import fuse
        labels, unresolved = fuse([self.group], [("black block", None, None)])
        self.assertEqual(labels, [[]])
        self.assertIn("black block", unresolved[0])

    def test_ambiguous_split(self):
        from inventory import fuse
        groups = [("table", [.475,-.225,0], [.499,-.175,.05]),
                  ("table", [.501,-.225,0], [.525,-.175,.05])]
        labels, unresolved = fuse(groups, [("block", self.pose, self.size)])
        self.assertEqual(labels, [[], []])
        self.assertIn("ambiguous", unresolved[0])

    def test_wrong_region_height_or_position(self):
        from inventory import fuse
        _, lo, hi = self.group
        groups = [("green bin", lo, hi), ("table", lo, [.525,-.175,.09]),
                  ("table", [.6,-.225,0], [.65,-.175,.05])]
        labels, unresolved = fuse(groups, [("block", self.pose, self.size)])
        self.assertEqual(labels, [[], [], []])
        self.assertIn("no depth match", unresolved[0])

    def test_edge_fit_requires_unique_close_depth_support(self):
        from inventory import fuse
        pose = Data(position=Data(x=.444, y=.431745, z=.0325),
                    orientation=Data(z=.681452, w=.731863))
        size = Data(x=.101614, y=.044825, z=.045)
        hit = ("green bin", [.4182, .3796, .02], [.4687, .4745, .055])
        detection = [("block", pose, size)]
        self.assertEqual(location(pose, size), "unknown")
        self.assertEqual(fuse([hit], detection)[0], [["block"]])
        for groups in ([hit, hit], [("green bin", [.418, .401, .02], [.469, .456, .055])],
                       [("green bin", hit[1], [.469, .481, .055])]):
            self.assertFalse(any(fuse(groups, detection)[0]))
        pose.position.y += .004
        self.assertFalse(any(fuse([hit], detection)[0]))
