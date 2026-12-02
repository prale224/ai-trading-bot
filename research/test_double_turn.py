import unittest
from research.closed_features import HOUR
from research.double_turn import detect


class DoubleTurnTest(unittest.TestCase):
    def test_confirmed_and_mirrored(self):
        prices = [100]*17+[102, 105, 103, 101, 105, 103, 100]
        for pattern, closes in (("double_top", prices), ("double_bottom", [210-p for p in prices])):
            rows = [dict(start=i*HOUR, close=c) for i,c in enumerate(closes)]
            self.assertTrue(detect(rows+[dict(start=24*HOUR)], 24*HOUR, pattern))
            rows[-1]["close"] = closes[-2]
            self.assertFalse(detect(rows, 24*HOUR, pattern))

    def test_gap(self):
        with self.assertRaises(ValueError):
            detect([], 24*HOUR, "double_top")
