import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from wrist_refinement import estimate, visible_top


class WristTests(unittest.TestCase):
    def setUp(self):
        x, y = np.mgrid[-.025:.026:.0025, -.025:.026:.0025]
        self.face = np.column_stack((x.ravel(), y.ravel(), np.full(x.size, .07)))
        self.bounds = [0., 0., .07, .05, .05]

    def frames(self, shift, movement=0.):
        for t in (1., 1.06, 1.12):
            tf = SimpleNamespace(translation=SimpleNamespace(x=(t-1)*movement, y=0., z=.5),
                                 rotation=SimpleNamespace(x=0., y=0., z=0., w=1.))
            yield t, 0., tf, self.face, self.face + [shift, 0., 0.]

    def test_stationary_pair(self):
        a, b = estimate(self.frames(.003), self.bounds)
        np.testing.assert_allclose(b-a, [.003, 0, 0], atol=1e-7)

    def test_disagreement_and_motion(self):
        with self.assertRaisesRegex(ValueError, "disagree"):
            estimate(self.frames(.009), self.bounds)
        with self.assertRaisesRegex(ValueError, "moving"):
            estimate(self.frames(.001, .05), self.bounds)
        with self.assertRaisesRegex(ValueError, "fresh"):
            estimate([], self.bounds)

    def test_occluded_or_split(self):
        for cloud in (self.face[:120], self.face[abs(self.face[:, 0]) > .014],
                      np.vstack([self.face, self.face + [0., 0., .04]])):
            with self.assertRaises(ValueError):
                visible_top(cloud, self.bounds)

    @patch("wrist_refinement.preview_wrist")
    @patch("transfer.submit")
    def test_goal_preview(self, submit, wrist):
        from transfer import transfer_one
        transfer_one(None, dict(id="D1", destination="green bin"),
                     [("table", [.2, .1, 0], [.25, .15, .05])], [["red cube"]], "graspgenx", False)
        wrist.assert_called_once()
        self.assertTrue(submit.call_args.kwargs["plan_only"])

    def test_closeup_does_not_need_overhead_during_pause(self):
        from wrist_refinement import closeup_shift
        def closeup(shift):
            return ((stamp, tf, wrist) for stamp, _, tf, _, wrist in self.frames(shift))
        np.testing.assert_allclose(closeup_shift(closeup(.004), self.bounds), [.002, 0.], atol=1e-7)
        with self.assertRaises(ValueError):
            closeup_shift(closeup(.008), self.bounds)
        with self.assertRaises(ValueError):
            closeup_shift([], self.bounds)

    def test_closeup_can_settle_but_must_have_new_stable_window(self):
        from wrist_refinement import closeup_shift
        frames = [(t, tf, cloud) for t, _, tf, _, cloud in self.frames(.002, .1)]
        with self.assertRaisesRegex(ValueError, "moving"):
            closeup_shift(frames, self.bounds)
        frames.extend((t+.3, tf, cloud) for t, _, tf, _, cloud in self.frames(.002))
        np.testing.assert_allclose(closeup_shift(frames, self.bounds), [.001, 0.], atol=1e-7)

    def test_mask_uses_actual_fingertip_plane(self):
        from wrist_refinement import beyond_fingertips
        tcp = SimpleNamespace(translation=SimpleNamespace(x=0., y=0., z=.15),
                              rotation=SimpleNamespace(x=1., y=0., z=0., w=0.))
        points = np.array([[0., 0., .19], [0., 0., .15], [0., 0., .07]])
        np.testing.assert_allclose(beyond_fingertips(points, tcp), points[-1:])
