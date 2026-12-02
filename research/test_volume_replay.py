import unittest
from decimal import Decimal as D
from research.volume_replay import replay, HOUR, START_MS


class ReplayTest(unittest.TestCase):
    def test_first_sale_uses_previous_closes(self):
        rows = [dict(start=START_MS+i*HOUR, open=100, close=100, volume=1)
                for i in range(-24, 1)]
        rows[-1]["close"] = 200
        result = replay("BTC-EUR", rows, START_MS+HOUR)
        net = D(100) * D(".99975") * D(".9991")
        for name in ("momentum", "volume"):
            self.assertEqual(result[name]["equity"], net)
            self.assertEqual(result[name]["drawdown"], 100-net)
            self.assertEqual(result[name]["orders"], 1)
        self.assertEqual(result["hold"]["equity"], 200)
        self.assertEqual(result["eur"]["net"], 0)
        with self.assertRaisesRegex(ValueError, "grid"):
            replay("BTC-EUR", rows[1:], START_MS+HOUR)
