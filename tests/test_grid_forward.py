import unittest
import tempfile
from yarvis_forward_grid import PaperGrid


class ForwardGridTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = d.name+"/test.json"
        self.grid = PaperGrid(self.path)
        self.t = 100000

    def tick(self, bid, ask=None, delta=5000):
        self.t += delta
        quotes = {s:dict(bid=bid, ask=ask or bid) for s in ("ETH-EUR","XRP-EUR","XPR-EUR")}
        r = self.grid.tick(quotes, self.t, self.t)
        self.assertEqual(list(r["pairs"]), ["ETH-EUR"])
        return r["pairs"]["ETH-EUR"]

    def test_roundtrip_restart(self):
        self.tick(100)
        self.assertEqual(self.tick(99.5)["open_lots"], 1)
        self.grid = PaperGrid(self.path)
        self.assertEqual(self.tick(100, delta=0)["cycles"], 0)
        r = self.tick(100)
        self.assertEqual(r["cycles"], 1)
        self.assertAlmostEqual(r["net_eur"], 5*(100*.9986/(99.5*1.0014)-1), places=5)

    def test_stop(self):
        self.tick(100)
        for i in range(1,6):
            self.assertEqual(self.tick(100-i*.5)["open_lots"], i)
        r = self.tick(96)
        self.assertEqual(r["stopped_lots"], 5)
        self.assertLess(r["net_eur"], 0)
        self.assertEqual(self.tick(95)["status"], "COOLDOWN")

    def test_gap_and_spread(self):
        self.tick(100)
        self.assertEqual(self.tick(99,99.5)["open_lots"],0)
        self.assertEqual(self.tick(98,delta=20000)["open_lots"],0)

    def test_stale(self):
        self.tick(100)
        self.tick(99.5)
        r = self.grid.tick({},self.t+1,self.t+30000)
        self.assertIsNone(r["pairs"]["ETH-EUR"]["net_eur"])

    def test_reset_flat_only(self):
        self.tick(100)
        self.tick(101)
        self.assertEqual(self.tick(102)["anchor"],102)
