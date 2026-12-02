import unittest
from research.closed_features import HOUR
from research.volume_cohort import START_MS, target


class VolumeCohortTest(unittest.TestCase):
    def test_entry_filter_and_exit(self):
        rows = [dict(start=START_MS-(24-i)*HOUR, close=100+i, volume=2)
                for i in range(24)]
        rows[-1]["volume"] = 1
        self.assertTrue(target(rows, START_MS, False, False))
        self.assertFalse(target(rows, START_MS, False, True))
        self.assertTrue(target(rows, START_MS, True, True))
        rows[-1]["close"] = 90
        self.assertFalse(target(rows, START_MS, True, True))

    def test_before_launch(self):
        with self.assertRaisesRegex(ValueError, "not started"):
            target([], START_MS-HOUR, True, False)
