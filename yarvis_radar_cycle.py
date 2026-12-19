"""Research-only cycle boundary; no network or order interface."""
from yarvis_snapshot_radar import Radar
import unittest
from copy import deepcopy

class Cycle:
    def __init__(self):
        self.radar = Radar()

    def scan(self, pairs, tickers, now_ms, candles=None, books=None):
        try:
            candidate = deepcopy(self.radar)
            report = candidate.scan(pairs, tickers, now_ms, candles=candles, books=books)
        except Exception as exc:
            # Preserve the replay watermark but invalidate price continuity.
            self.radar.history.clear()
            self.radar.volume_history = {}
            return dict(mode='RESEARCH_ONLY', execution_allowed=False,
                        cycle_valid=False, error='SCAN_EXCEPTION',
                        error_type=type(exc).__name__, inventory=None,
                        radar={}, coverage=None, analytical_coverage=None)

        failure = report.get('error') or report.get('radar_error') or (
            'STALE_SNAPSHOT' if report.get('continuity_reset') == 'STALE_SNAPSHOT' else None)
        if not failure or report.get('continuity_reset') in ('INVALID_SNAPSHOT', 'STALE_SNAPSHOT'):
            self.radar = candidate
        if failure and failure != 'NON_MONOTONIC_SNAPSHOT':
            self.radar.history.clear()
            self.radar.volume_history = {}
        for s in report.get('inventory', []):
            row = report.setdefault('radar', {}).setdefault(s, {})
            if failure:
                row.update(reason='INVALID_CYCLE', alarms=[], changes_pct={},
                           relative_volume=None, depth=None, turnover_ratio=None,
                           relative_volume_reason='INVALID_CYCLE', depth_reason='INVALID_CYCLE',
                           turnover_ratio_reason='INVALID_CYCLE', baseline_reasons={})
            row.update(protected=bool(set(s.split('-')) & {'XRP','XPR'}),
                       execution_allowed=False)
        report['execution_allowed'] = False
        report['mode'] = 'RESEARCH_ONLY'
        report['cycle_valid'] = not bool(failure)
        if failure:
            report['analytical_coverage'] = 0
            report['coverage'] = 0
            report['radar_coverage'] = 0
            report['window_coverage'] = {1: 0, 5: 0, 15: 0}
            report['enrichment_coverage'] = {'relative_volume': 0, 'depth': 0}
        return report

class Tests(unittest.TestCase):
    def test_invalid_cycle_zeroes_all_coverage(self):
        from unittest.mock import patch
        cycle = Cycle()
        fake = dict(error='INVALID', inventory=['XRP-EUR'], radar={'XRP-EUR': dict(relative_volume=4, depth={'bid_quote': 100}, turnover_ratio=2)},
                    radar_coverage=1, window_coverage={1: 1, 5: 1, 15: 1},
                    enrichment_coverage={'relative_volume': 1, 'depth': 1})
        with patch.object(Radar, 'scan', return_value=fake):
            result = cycle.scan({}, {}, 100)
        self.assertEqual(result['radar_coverage'], 0)
        self.assertEqual(result['window_coverage'], {1: 0, 5: 0, 15: 0})
        self.assertEqual(result['enrichment_coverage'], {'relative_volume': 0, 'depth': 0})
        self.assertIsNone(result['radar']['XRP-EUR']['relative_volume'])
        self.assertIsNone(result['radar']['XRP-EUR']['depth'])
        self.assertIsNone(result['radar']['XRP-EUR']['turnover_ratio'])
        self.assertTrue(result['radar']['XRP-EUR']['protected'])
        self.assertFalse(result['execution_allowed'])

    def test_unclassified_failure_breaks_continuity(self):
        from unittest.mock import patch
        cycle = Cycle()
        pairs = {'A/EUR': dict(base='A', quote='EUR', status='active'),
                 'B/USDC': dict(base='B', quote='USDC', status='active')}
        def scan(t, price):
            rows = [dict(symbol=s, region='EEA', bid=price, ask=price,
                         last_price=price, quote_volume_24h=100) for s in pairs]
            return cycle.scan(pairs, dict(metadata=dict(timestamp=t), data=rows), t)
        scan(0, 100)
        with patch.object(Radar, 'scan', return_value=dict(error='UNKNOWN', inventory=[])):
            self.assertFalse(scan(30000, 100)['cycle_valid'])
        self.assertEqual(cycle.radar.last_ts, 0)
        result = scan(60000, 106)
        self.assertTrue(all(not row['alarms'] for row in result['radar'].values()))
        self.assertFalse(result['execution_allowed'])

    def test_exception_preserves_state_and_fails_closed(self):
        from unittest.mock import patch
        cycle = Cycle()
        original = cycle.radar
        with patch.object(Radar, 'scan', side_effect=ValueError('bad batch')):
            result = cycle.scan({}, {}, 100000)
        self.assertIs(cycle.radar, original)
        self.assertFalse(result['cycle_valid'])
        self.assertFalse(result['execution_allowed'])
        self.assertIsNone(result['coverage'])
        self.assertEqual(result['error'], 'SCAN_EXCEPTION')

    def test_exception_breaks_price_continuity(self):
        from unittest.mock import patch
        cycle = Cycle()
        pairs = {'A/EUR': dict(base='A', quote='EUR', status='active'),
                 'XRP/USDC': dict(base='XRP', quote='USDC', status='active')}
        def scan(t, price):
            rows = [dict(symbol=s, region='EEA', bid=price, ask=price,
                         last_price=price, quote_volume_24h=100) for s in pairs]
            return cycle.scan(pairs, dict(metadata=dict(timestamp=t), data=rows), t)
        scan(0, 100)
        with patch.object(Radar, 'scan', side_effect=ValueError('bad batch')):
            self.assertFalse(scan(30000, 100)['cycle_valid'])
        self.assertEqual(cycle.radar.last_ts, 0)
        result = scan(60000, 106)
        self.assertTrue(all(not row['alarms'] for row in result['radar'].values()))
        self.assertTrue(result['radar']['XRP-USDC']['protected'])
        self.assertFalse(result['execution_allowed'])

    def test_stale_cycle_breaks_continuity(self):
        cycle = Cycle()
        pairs = {'A/EUR': dict(base='A', quote='EUR', status='active')}
        def scan(t, now, price):
            row = dict(symbol='A/EUR', region='EEA', bid=price, ask=price,
                       last_price=price, quote_volume_24h=100)
            return cycle.scan(pairs, dict(metadata=dict(timestamp=t), data=[row]), now)
        scan(0, 0, 100)
        self.assertFalse(scan(0, 20000, 100)['cycle_valid'])
        self.assertEqual(scan(60000, 60000, 106)['radar']['A-EUR']['alarms'], [])

    def test_recovery_and_inventory(self):
        pairs = {f'A{i}/EUR':dict(base=f'A{i}',quote='EUR',status='active') for i in range(600)}
        pairs['XPR/USDC'] = dict(base='XPR',quote='USDC',status='active')
        cycle = Cycle()
        def scan(t, price):
            return cycle.scan(pairs, dict(metadata=dict(timestamp=t),data=[
                dict(symbol='A599/EUR',region='EEA',bid=price,ask=price,last_price=price,quote_volume_24h=100)]),t)
        self.assertEqual(len(scan(100000,100)['radar']),601)
        self.assertFalse(scan(100000,100)['cycle_valid'])
        self.assertFalse(scan(50000,106)['cycle_valid'])
        r=scan(160000,106)
        self.assertTrue(r['cycle_valid'])
        self.assertIn((1,5,'UP'),r['radar']['A599-EUR']['alarms'])
        self.assertTrue(r['radar']['XPR-USDC']['protected'])
        self.assertFalse(r['execution_allowed'])
        self.assertIn((1,5,'DOWN'),scan(220000,99)['radar']['A599-EUR']['alarms'])

if __name__ == '__main__':
    unittest.main()
