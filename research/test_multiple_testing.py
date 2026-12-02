import unittest
from research.multiple_testing import holm


class HolmTest(unittest.TestCase):
    def test_order_and_monotonicity(self):
        values = dict(c=.9, b=.011, a=.01)
        self.assertEqual(holm(values), dict(a=.03, b=.03, c=.9))

    def test_missing_comparisons_keep_their_place_in_family(self):
        self.assertEqual(holm(dict(a=.01, b=None)), dict(a=.02, b=None))

    def test_invalid_inputs(self):
        for value in (-.1, 1.1, float("nan")):
            with self.assertRaises(ValueError):
                holm(dict(a=value))
