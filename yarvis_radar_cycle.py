"""Research-only cycle boundary; no network or order interface."""
from yarvis_snapshot_radar import Radar
import unittest
from copy import deepcopy

class Cycle:
    def __init__(self):
        self.radar = Radar()

    def scan(self, pairs, tickers, now_ms):
        candidate = deepcopy(self.radar)
        try:
            report = candidate.scan(pairs, tickers, now_ms)
        except Exception as exc:
            # Never publish partial state or allow execution after a failed scan.
            return dict(mode='RESEARCH_ONLY', execution_allowed=False,
                        cycle_valid=False, error='SCAN_EXCEPTION',
                        error_type=type(exc).__name__, inventory=None,
                        radar={}, coverage=None, analytical_coverage=None)

        failure = report.get('error') or report.get('radar_error')
        if not failure:
            self.radar = candidate
        for s in report.get('inventory', []):
            row = report.setdefault('radar', {}).setdefault(s, {})
            if failure:
                row.update(reason='INVALID_CYCLE', alarms=[], changes_pct={})
            row.update(protected=bool(set(s.split('-')) & {'XRP','XPR'}),
                       execution_allowed=False)
        report['execution_allowed'] = False
        report['mode'] = 'RESEARCH_ONLY'
        report['cycle_valid'] = not bool(failure)
        if failure:
            report['analytical_coverage'] = 0
            report['coverage'] = 0
        return report

class Tests(unittest.TestCase):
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
