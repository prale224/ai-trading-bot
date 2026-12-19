import unittest
from yarvis_grid import levels,replay_grid

class GridTest(unittest.TestCase):
    def play(self,*prices):
        rows=[dict(stamp=i*5000,quotes={s:[p,p,0,500000] for s in ('ETH-EUR','XRP-EUR','XPR-EUR')}) for i,p in enumerate(prices)]
        r=replay_grid(rows,rows[-1]['stamp'])
        self.assertEqual(list(r['pairs']),['ETH-EUR'])
        return r['pairs']['ETH-EUR']

    def test_roundtrip(self):
        r=self.play(100,99.6,101)
        self.assertEqual(r['cycles'],1)
        self.assertGreater(r['net'],0)

    def test_loss(self):
        r=self.play(100,95,90)
        self.assertEqual(r['open'],5)
        self.assertLess(r['net'],0)

    def test_no_fill(self):
        self.assertEqual(self.play(100,100)['net'],0)
        self.assertAlmostEqual(levels(100)[-1],102)
