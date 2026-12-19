import unittest
from yarvis_fast_scalp import Paired

class TestMatched(unittest.TestCase):
    def setUp(self):
        self.p = Paired()
        self.p.tick(0,{'A-EUR':[89,89,0]},False,(1,'A-EUR'))
        self.tick(5,100)

    def tick(self,t,b):
        self.p.tick(t*1000,{'A-EUR':[b,b,0]},False,None)

    def test_split(self):
        self.tick(10,101)
        self.tick(15,100.5)
        self.assertEqual(self.p.summary()['n'],0)
        self.tick(20,99)
        r=self.p.summary()
        self.assertEqual(r['fast']['gross_pct'],1)
        self.assertEqual(r['trail']['gross_pct'],.5)
        self.assertLess(r['fixed']['net_pct'],-1)

    def test_gap(self):
        self.tick(10,101)
        self.p.tick(30000,{},True,None)
        self.assertEqual(self.p.summary()['invalid'],1)
        self.assertFalse(self.p.done)

    def test_timeout(self):
        for t in range(10,1810,5):
            self.tick(t,100)
        self.assertLess(self.p.summary()['fixed']['net_pct'],0)
        self.assertEqual(self.p.summary()['n'],1)
