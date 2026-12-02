import unittest
from datetime import datetime, timezone
from decimal import Decimal as D
from research.position_quotes import compare, PAIRS


class QuoteTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.rows = [dict(symbol=p,region="EEA",bid="99",ask="101",last_price="100",
                          low_24h="90",high_24h="120",volume_24h="4",quote_volume_24h="400") for p in PAIRS]
        self.previous = {r["symbol"]:dict(r) for r in self.rows}
        self.data = dict(data=self.rows,metadata=dict(timestamp=int(self.now.timestamp()*1000)))

    def run_quotes(self):
        return compare(self.data,self.now,self.previous,dict.fromkeys(PAIRS,"1"))

    def test_side_costs_and_alerts(self):
        self.rows[0].update(last_price="105",bid="98",ask="103")
        row=self.run_quotes()["pairs"][PAIRS[0]]
        self.assertTrue(row["price_alert"] and row["spread_alert"])
        self.assertEqual(row["modeled_roundtrip_pl"],98*D(".99975")*D(".9991")-101*D("1.00025")*D("1.0009"))

    def test_stale_and_missing(self):
        self.data["metadata"]["timestamp"]-=31000
        with self.assertRaises(ValueError):self.run_quotes()
        self.data["metadata"]["timestamp"]+=31000
        self.rows.pop()
        with self.assertRaises(ValueError):self.run_quotes()
