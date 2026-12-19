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
        self.assertEqual(self.study.groups['pressure']['wins'],1)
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
