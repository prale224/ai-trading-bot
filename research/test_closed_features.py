import unittest
from research.closed_features import HOUR, features


class ClosedFeaturesTest(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(start=i*HOUR, close=100, volume=0) for i in range(24)]

    def test_flat_and_unknown_relative_volume(self):
        self.assertEqual(features(self.rows, 24*HOUR), dict(momentum_12h=0,
                         hourly_log_volatility=0, volume_ratio=None, above_sma24=False))

    def test_future_excluded(self):
        self.assertEqual(features(self.rows, 24*HOUR),
                         features(self.rows + [dict(start=24*HOUR)], 24*HOUR))

    def test_gap_and_duplicate(self):
        for rows in (self.rows[:-1], self.rows + self.rows[:1]):
            with self.assertRaises(ValueError):
                features(rows, 24*HOUR)
