from types import SimpleNamespace
import unittest
from motion import check_start


class TestStart(unittest.TestCase):
    def test_read_by_joint_name(self):
        names = list("abcdef")
        check_start(names, range(6), SimpleNamespace(name=names[::-1], position=range(5,-1,-1)))

    def test_mismatch(self):
        names = list("abcdef")
        for positions in ([0]*5, [0]*5+[.02], [0]*5+[float("nan")]):
            with self.assertRaises(RuntimeError):
                check_start(names, [0]*6, SimpleNamespace(name=names, position=positions))
