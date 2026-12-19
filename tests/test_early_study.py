import unittest
from unittest.mock import patch
from yarvis_early_study import EarlyStudy


class TestEarly(unittest.TestCase):
    def setUp(self):
        self.study = EarlyStudy()
        self.t = 1800000000000
        self.q = {'ETH-USD':dict(bid=100,ask=100.1,spread_bps=10)}

    def fetch(self, path, params, fast):
        meta = dict(region='EEA',timestamp=self.t)
        if path.startswith('candles/'):
            end = self.t//300000*300000
            data = [dict(start=end-i*300000,volume=2 if i==1 else 1) for i in range(1,14)]
        else:
            data = dict(bids=[dict(price=100,quantity=2)],asks=[dict(price=100.1,quantity=1)])
        return dict(metadata=meta,data=data)

    def advance(self, n=1):
        for _ in range(n):
            self.t += 5000
            with patch('yarvis_early_study.time.time',return_value=self.t/1000):
                self.study.tick(self.q,self.t,self.t,self.fetch)

    def test_forward(self):
        self.advance(13)
        self.assertTrue(self.study.pending)
        self.assertFalse(self.study.open)
        self.advance()
        self.q['ETH-USD'].update(bid=103,ask=103.1)
        self.advance()
        self.assertEqual(self.study.groups['pressure_v3']['wins'],1)
        self.assertFalse(self.study.report()['execution_allowed'])

    def test_public_book(self):
        def compact(path, params, fast):
            result = self.fetch(path, params, fast)
            if path.startswith('order-book/'):
                from datetime import datetime, timezone
                result['metadata']['timestamp'] = datetime.fromtimestamp(self.t/1000,timezone.utc).isoformat()
                for levels in result['data'].values():
                    for row in levels:
                        row.update(p=row.pop('price'), q=row.pop('quantity'))
            return result
        with patch('yarvis_early_study.time.time',return_value=self.t/1000):
            data = self.study.probe('ETH-USD',self.t,compact)
        self.assertEqual(data['order-book_value']['bid_quote'],200)

    def test_gap(self):
        self.advance(14)
        self.t += 16000
        self.advance()
        self.assertEqual(self.study.stats['gaps'],1)
        self.assertFalse(self.study.groups)

    def test_no_book(self):
        self.fetch = lambda *a: {}
        self.advance(14)
        self.assertFalse(self.study.open)
        self.assertEqual(self.study.stats['incomplete'],1)

    def test_protected(self):
        self.q = dict.fromkeys(['XPR-USD','XRP-EUR'],self.q['ETH-USD'])
        self.advance(14)
        self.assertFalse(self.study.history)

    def test_control_is_separate(self):
        original=self.fetch
        def quiet(path,params,fast):
            data=original(path,params,fast)
            if path.startswith('candles/'):
                data['data'][0]['volume']=0
            return data
        self.fetch=quiet
        self.advance(14)
        self.assertEqual(self.study.report()['open_by_group'],{'control_v3':1,'pressure_v3':0,'control':0,'pressure':0,'thin':0})
        self.advance(180)
        self.assertNotIn('pressure_v3',self.study.groups)
        self.assertEqual(self.study.groups['control_v3']['timeout'],1)
        self.assertLess(self.study.last_exit['control_v3']['net_pct'],0)

    def test_persistent_results_and_restart(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path=d+'/test.json'
            self.study=EarlyStudy(path)
            self.advance(14)
            self.study=EarlyStudy(path)
            self.q['ETH-USD'].update(bid=98,ask=98.1)
            self.advance()
            saved=EarlyStudy(path)
            self.assertEqual(saved.groups['pressure_v3']['stop'],1)
            self.assertEqual(saved.report()['groups']['pressure_v3']['profit_factor'],0)
            self.assertFalse(saved.open)
            self.assertEqual(saved.counts['pressure_v3_entries'],1)

    def test_restart_gap(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path=d+'/test.json'
            self.study=EarlyStudy(path)
            self.advance(14)
            self.study=EarlyStudy(path)
            self.t+=20000
            self.advance()
            self.assertFalse(self.study.groups)
            self.assertEqual(EarlyStudy(path).counts['pressure_v3_invalid'],1)

    def test_priority_uses_recent_activity(self):
        self.q['AAA-USD']=dict(self.q['ETH-USD'])
        for j in range(13):
            self.q['ETH-USD']['bid']=100+j*.005
            self.advance()
        self.assertEqual(self.study.priority['symbol'],'ETH-USD')
        self.assertEqual(self.study.priority['up_ticks'],12)
        self.advance(4)
        self.assertEqual(self.study.priority['symbol'],'AAA-USD')

    def test_thin_book_never_counts_as_pressure(self):
        original=self.fetch
        def thin(path,params,fast):
            data=original(path,params,fast)
            if path.startswith('order-book/'):
                data['data']['asks'][0]['quantity']=.01
            return data
        self.fetch=thin
        self.advance(14)
        self.assertEqual(self.study.report()['open_by_group']['thin'],1)
        self.assertEqual(self.study.report()['open_by_group']['pressure_v3'],0)

    def test_gap_exit_is_separate_and_priced_once(self):
        self.advance(14)
        q=self.q
        self.q={}
        self.advance(2)
        self.assertEqual(self.study.report()['awaiting_quote'],1)
        self.q=q
        q['ETH-USD'].update(bid=95,ask=96,spread_bps=105)
        self.advance(2)
        self.assertFalse(self.study.groups)
        row=self.study.report()['gap_exit_only']['pressure_v3']
        self.assertEqual(row['n'],1)
        self.assertLess(row['total_pct'],-5)
        self.assertFalse(self.study.unpriced)
