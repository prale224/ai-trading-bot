"""Compare rolling 24h turnover, not actual interval trade volume."""
from collections import deque
from statistics import median
import math
import unittest
from yarvis_snapshot_radar import Radar

class VolumeRadar(Radar):
    def __init__(self):
        super().__init__()
        self.turnover = {}

    def scan(self, pairs, tickers, now_ms):
        report = super().scan(pairs, tickers, now_ms)
        if report.get('error') or report.get('radar_error'):
            self.turnover.clear()
            return report
        ts = tickers['metadata']['timestamp']
        for s in list(self.turnover):
            if s not in report['radar']:
                del self.turnover[s]
        for s, row in report['radar'].items():
            row['relative_volume_reason'] = 'NO_INTERVAL_TRADE_DATA'
            row['relative_turnover_24h'] = None
            row['depth_reason'] = 'NO_ORDER_BOOK'
            if row['reason'] != 'SNAPSHOT_PRESENT':
                self.turnover.pop(s, None)
                continue
            h = self.turnover.setdefault(s, deque())
            while h and h[0][0] < ts-900000:
                h.popleft()
            # One observation per minute, excluding the current minute.
            bucket = ts // 60000
            prior = [v for t,v in h if t // 60000 < bucket]
            if len(prior) >= 5:
                baseline = median(prior)
                if baseline > 0:
                    ratio = row['quote_volume_24h']/baseline
                    if math.isfinite(ratio):
                        row['relative_turnover_24h'] = ratio
            if h and h[-1][0] // 60000 == bucket:
                h.pop()
            h.append((ts,row['quote_volume_24h']))
        return report

class Tests(unittest.TestCase):
    def test_turnover_not_interval_volume(self):
        radar = VolumeRadar()
        pairs = {f'A{i}/EUR':dict(base=f'A{i}',quote='EUR',status='active') for i in range(501)}
        def scan(t,v,missing=False):
            rows=[] if missing else [dict(symbol='A500/EUR',region='EEA',bid=1,ask=1,last_price=1,quote_volume_24h=v)]
            return radar.scan(pairs,dict(metadata=dict(timestamp=t),data=rows),t)
        for t in range(0,300000,60000):
            scan(t,100)
        report=scan(300000,200)
        row=report['radar']['A500-EUR']
        self.assertEqual(len(report['radar']),501)
        self.assertEqual(row['relative_turnover_24h'],2)
        self.assertIsNone(row['relative_volume'])
        self.assertIsNone(row['depth'])
        self.assertFalse(report['execution_allowed'])
        scan(360000,0,True)
        self.assertIsNone(scan(420000,200)['radar']['A500-EUR']['relative_turnover_24h'])

if __name__ == '__main__':
    unittest.main()
