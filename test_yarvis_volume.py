import unittest
from yarvis_volume import signals, H, factor, portfolio
from yarvis_daily import daily, rank


class TestVolume(unittest.TestCase):
    def setUp(self):
        self.bars = {i*H:[100,100,100] for i in range(60)}
        self.bars[24*H]=[100,102,300]
        self.bars[25*H]=[103,102,100]
        self.bars[29*H]=[104,102,100]

    def rows(self,split=45):
        return list(signals('AAA-EUR',self.bars,split*H,60*H))

    def test_past_denominator(self):
        first = self.rows()[0]
        self.assertEqual(first['rvol'],3)
        self.assertAlmostEqual(first['gross'],104/103)
        self.assertLess(factor(1,.001),1)

    def test_holdout(self):
        self.assertFalse(any(x['t']==24*H for x in self.rows(27)))

    def test_no_fill(self):
        self.bars[25*H][2]=0
        self.assertIsNone(self.rows()[0]['gross'])

    def test_time_slot(self):
        a = self.rows()[0]
        b = dict(a, t=a['t']+H, turnover=1e6)
        self.assertEqual(portfolio([a,b]),[a])

    def test_no_future_rank(self):
        u={'A-EUR':self.bars,'B-EUR':{i*H:[100,100,100] for i in range(60)}}
        before = rank(u,25*H)
        self.bars[49*H]=[30,30,1e9]
        self.assertEqual(before,rank(u,25*H))
        self.assertEqual(daily(u,25*H,50*H,'leader')[0]['pair'],'A-EUR')
