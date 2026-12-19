import unittest
from yarvis_fast_scalp import Rotation, net_return

class RotationTest(unittest.TestCase):
    def setUp(self):
        self.r=Rotation()
        h={s+'-EUR':[(0,100),(600000,p)] for s,p in [('AAA',101),('BBB',99),('CCC',100),('XRP',120),('XPR',70)]}
        self.r.tick(600000,{},False,h)
        self.tape={'AAA-EUR':[101.9,102,10],'BBB-EUR':[98,98,0]}
        self.r.tick(605000,self.tape,False,{})

    def test_fill_and_exit(self):
        self.assertEqual(self.r.books['leader']['pos'],('AAA-EUR',102))
        self.assertEqual(self.r.books['laggard']['pos'],('BBB-EUR',98))
        self.r.tick(1200000,{'AAA-EUR':[104,105,95],'BBB-EUR':[97,97,0]},False,{})
        self.assertAlmostEqual(self.r.summary()['leader']['net_eur'],25*net_return(102,104),5)
        self.assertEqual(self.r.summary()['laggard']['wins'],0)

    def test_gap(self):
        self.r.tick(630000,self.tape,True,{})
        self.assertEqual(self.r.summary()['leader']['invalid'],1)
        self.assertEqual(self.r.summary()['leader']['closed'],0)

    def test_stop(self):
        self.r.tick(610000,{'AAA-EUR':[100,100,0]},False,{})
        self.assertEqual(self.r.summary()['leader']['closed'],1)
        self.assertEqual(self.r.summary()['laggard']['invalid'],1)
