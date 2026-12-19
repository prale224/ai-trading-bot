import unittest
from yarvis_lead_lag import study, START, ETH


def rows(change=1):
    for i in range(52):
        def q(p):
            return [p,p,0,500000]
        yield dict(stamp=START+5000*i, quotes={
            ETH:q(100+(change if i>=12 else 0)),
            "SOL-EUR":q(100 if i<13 else 101 if i<49 else 102),
            "XRP-EUR":q(100)})


class LeadLag(unittest.TestCase):
    def run_case(self, data, name="eth_up"):
        return study(data,START+255000)["forward"][name]

    def test_paired_latency(self):
        r=self.run_case(rows())
        self.assertEqual(r["closed"],1)
        self.assertAlmostEqual(r["follower"]["net"],25*(102*.9986/(101*1.0014)-1),5)
        self.assertLess(r["eth"]["net"],0)

    def test_down(self):
        self.assertEqual(self.run_case(rows(-1),"eth_down")["closed"],1)

    def test_gap(self):
        r=list(rows())
        r[17]["gap"]=True
        self.assertEqual(self.run_case(r)["invalid"],1)
        self.assertEqual(self.run_case(r)["closed"],0)

    def test_wide_entry(self):
        r=list(rows())
        r[13]["quotes"]["SOL-EUR"][1]=105
        self.assertEqual(self.run_case(r)["canceled"],1)

    def test_cutoff(self):
        r=study(rows(),START+65000)
        self.assertEqual(r["replay"]["eth_up"]["signals"],0)
        self.assertLess(r["forward"]["eth_up"]["follower"]["marked"],0)
        self.assertEqual(r["forward"]["eth_up"]["closed"],0)
