import unittest

from reposition import propose_shift


def box(x, y, area="green bin"):
    return area, [x-.025, y-.025, .01], [x+.025, y+.025, .089]


class RepositionTests(unittest.TestCase):
    def test_opposite_corners(self):
        groups = [box(.655, .428), box(.421, .429)]
        for i, sign in enumerate((-1, 1)):
            delta, before, after = propose_shift(groups, i)
            self.assertGreater(sign*delta[0], 0)
            self.assertLess(delta[1], 0)
            self.assertLessEqual(sum(delta**2), .025**2+1e-10)
            self.assertGreaterEqual(after, before+5)

    def test_trapped_between_walls_and_neighbours(self):
        self.assertIsNone(propose_shift([box(.679, .449), box(.623, .449),
                                          box(.679, .393)], 0))

    def test_skip_open_space_table_and_wall_contact(self):
        for group in (box(.55, .37), box(.655, .428, "table"), box(.685, .428)):
            self.assertIsNone(propose_shift([group], 0))
