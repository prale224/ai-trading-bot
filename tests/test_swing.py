import unittest
from yarvis_fast_scalp import swing_study, replay


def rows():
    return [dict(stamp=1700000000000+5000*j,quotes={'ABC-EUR':[p,p+.01,1,200000]})
            for j,p in enumerate([100]*6+[100.5,100.5,101.5,100.8]+[100.8]*30)]


class TestPaper(unittest.TestCase):
    def test_bad_spread_is_still_loss(self):
        q=rows()
        q[8]['quotes']['ABC-EUR']=[96,102,600,0]
        r=replay(q,'momentum',0,q[-1]['stamp']+1)
        self.assertEqual(r['invalid_trades'],0)
        self.assertLess(r['net_eur'], -1)
        a=swing_study(q,q[-1]['stamp'])['early']['results']['fast_trail']
        self.assertEqual(a['wide_exits'],1)
        self.assertLess(a['realized_eur'],-1)

    def test_trailing_and_split(self):
        q=rows()
        r=swing_study(q,q[-1]['stamp'])
        self.assertEqual(r['early']['results']['fast_trail']['trails'],1)
        self.assertEqual(r['late']['results']['fast_trail']['closed'],0)
        self.assertFalse(r['execution_allowed'])
        self.assertEqual(swing_study(q,q[20]['stamp']),swing_study(q[:21],q[20]['stamp']))

    def test_gap(self):
        q=rows()
        q[8]['gap']=True
        a=swing_study(q,q[-1]['stamp'])['early']['results']['fast_trail']
        self.assertEqual((a['closed'],a['invalid']),(0,1))

    def test_rebound(self):
        q=[dict(stamp=1700000000000+5000*j,quotes={'ABC-EUR':[p,p+.01,1,200000]})
           for j,p in enumerate([100]*119+[98,98.4,98.5,97]+[97]*90)]
        a=swing_study(q,q[-1]['stamp'])['early']['results']['rebound']
        self.assertEqual(a['stops'],1)
