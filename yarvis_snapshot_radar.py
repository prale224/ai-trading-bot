"""Research-only rolling snapshot radar; no execution interface."""
from collections import deque
import math
from yarvis_eea_reconcile import reconcile, symbol
import unittest

def matches_symbol(declared, expected):
    try:
        return symbol(declared) == expected
    except (ValueError, TypeError):
        return False

def relative_volume(payload, ts):
    """Last closed 5m volume / mean of previous 12 contiguous closed bars."""
    try:
        meta = payload['metadata']
        if meta['region'] != 'EEA':
            return None, 'WRONG_REGION'
        stamp = meta['timestamp']
        if type(stamp) is not int or not 0 <= ts-stamp <= 15000:
            return None, 'STALE_CANDLES'
        # Only bars closed when the provider generated the payload are eligible.
        end = ts // 300000 * 300000
        if stamp < end:
            return None, 'CANDLES_BEFORE_WINDOW_CLOSE'
        expected = set(range(end-13*300000, end, 300000))
        bars = {}
        for row in payload['data']:
            start = row['start']
            if type(start) is not int:
                return None, 'INVALID_CANDLES'
            if start not in expected:
                continue
            if start in bars or isinstance(row['volume'], bool):
                return None, 'INVALID_CANDLES'
            v = float(row['volume'])
            if not math.isfinite(v) or v < 0:
                return None, 'INVALID_CANDLES'
            bars[start] = v
        if set(bars) != expected:
            return None, 'MISSING_CANDLES'
        baseline = math.fsum(bars[t]/12 for t in expected if t != end-300000)
        if baseline <= 0:
            return None, 'ZERO_BASELINE'
        ratio = bars[end-300000]/baseline
        return (ratio, 'AVAILABLE') if math.isfinite(ratio) else (None, 'INVALID_CANDLES')
    except (KeyError, TypeError, ValueError, OverflowError):
        return None, 'INVALID_CANDLES'

def book_depth(payload, ts):
    """Visible quote notional within 1% of each best price; not executable liquidity."""
    try:
        meta = payload['metadata']
        if meta['region'] != 'EEA':
            return None, 'WRONG_REGION'
        stamp = meta['timestamp']
        if type(stamp) is not int or not 0 <= ts-stamp <= 15000:
            return None, 'STALE_BOOK'
        sides = {}
        for side in ('bids', 'asks'):
            levels = []
            for row in payload['data'][side]:
                if isinstance(row['price'], bool) or isinstance(row['quantity'], bool):
                    return None, 'INVALID_BOOK'
                p, q = float(row['price']), float(row['quantity'])
                if not math.isfinite(p) or not math.isfinite(q) or p <= 0 or q <= 0:
                    return None, 'INVALID_BOOK'
                levels.append((p,q))
            if not levels or len({p for p,q in levels}) != len(levels):
                return None, 'INVALID_BOOK'
            sides[side] = levels
        bid = max(p for p,q in sides['bids'])
        ask = min(p for p,q in sides['asks'])
        if bid >= ask:
            return None, 'INVALID_BOOK'
        depth = dict(bid_quote=math.fsum(p*q for p,q in sides['bids'] if p/bid >= .99),
                     ask_quote=math.fsum(p*q for p,q in sides['asks'] if p/ask <= 1.01),
                     age_ms=ts-stamp)
        if not all(math.isfinite(v) for v in depth.values()):
            return None, 'INVALID_BOOK'
        return depth, 'AVAILABLE'
    except (KeyError, TypeError, ValueError, OverflowError):
        return None, 'INVALID_BOOK'

class Radar:
    def __init__(self):
        self.history = {}
        self.last_ts = -1

    def scan(self, pairs, tickers, now_ms, candles=None, books=None):
        report = reconcile(pairs, tickers, now_ms)
        report['radar'] = {}
        report['enrichment_coverage'] = {'relative_volume': 0.0, 'depth': 0.0}
        report['window_coverage'] = {1: 0.0, 5: 0.0, 15: 0.0}
        if report.get('error'):
            self.history.clear()
            self.volume_history = {}
            report['continuity_reset'] = 'INVALID_SNAPSHOT'
            report['radar_coverage'] = 0.0
            for s in report.get('inventory', []):
                report['radar'][s] = dict(reason='INVALID_SNAPSHOT', alarms=[], changes_pct={},
                    relative_volume=None, relative_volume_reason='NO_VALID_SNAPSHOT',
                    depth=None, depth_reason='NO_VALID_SNAPSHOT',
                    protected=bool(set(s.split('-')) & {'XRP','XPR'}))
            return report
        ts = tickers['metadata']['timestamp']
        # Stale transport must not advance the replay watermark.
        if report['snapshot_age_ms'] > 15000:
            self.history.clear()
            self.volume_history = {}
            report['continuity_reset'] = 'STALE_SNAPSHOT'
            report['radar_coverage'] = 0.0
            for s in report['inventory']:
                report['radar'][s] = dict(reason=report['analytical_reasons'][s], alarms=[], changes_pct={},
                    relative_volume=None, relative_volume_reason='NO_VALID_SNAPSHOT',
                    depth=None, depth_reason='NO_VALID_SNAPSHOT',
                    protected=bool(set(s.split('-')) & {'XRP','XPR'}))
            return report
        if ts <= self.last_ts:
            report['radar_error'] = 'NON_MONOTONIC_SNAPSHOT'
            # Transport coverage is not usable radar coverage on a replay.
            report['radar_coverage'] = 0.0
            for s in report['inventory']:
                report['radar'][s] = dict(reason='NON_MONOTONIC_SNAPSHOT', alarms=[], changes_pct={},
                    relative_volume=None, relative_volume_reason='NO_VALID_SNAPSHOT',
                    depth=None, depth_reason='NO_VALID_SNAPSHOT',
                    protected=bool(set(s.split('-')) & {'XRP','XPR'}))
            return report
        # A transport gap longer than the baseline tolerance invalidates continuity.
        if self.last_ts >= 0 and ts - self.last_ts > 75000:
            self.history.clear()
            self.volume_history = {}
            report['continuity_reset'] = 'TRANSPORT_GAP'
        self.last_ts = ts
        report['radar_coverage'] = report['analytical_coverage']
        rows = {symbol(r['symbol']): r for r in tickers['data'] if r['region'] == 'EEA'}
        inventory = set(report['inventory'])
        for s in list(self.history):
            if s not in inventory:
                del self.history[s]
        volumes = getattr(self, 'volume_history', {})
        self.volume_history = volumes
        for old in list(volumes):
            if old not in inventory or ts-volumes[old][0] > 75000:
                del volumes[old]
        # Prune histories even when an instrument has no usable quote this cycle.
        for s, h in list(self.history.items()):
            while h and h[0][0] < ts-915000:
                h.popleft()
            if not h:
                del self.history[s]
        for s in report['inventory']:
            reason = report['analytical_reasons'][s]
            result = dict(reason=reason, alarms=[], changes_pct={}, relative_volume=None,
                          depth=None, protected=bool(set(s.split('-')) & {'XRP','XPR'}))
            report['radar'][s] = result
            if reason != 'SNAPSHOT_PRESENT':
                self.history.pop(s, None)
                volumes.pop(s, None)
                result['relative_volume_reason'] = 'NO_VALID_SNAPSHOT'
                result['depth_reason'] = 'NO_VALID_SNAPSHOT'
                continue
            result['relative_volume_reason'] = 'INTERVAL_VOLUME_NOT_PROVIDED'
            row = rows[s]
            bid, ask = float(row['bid']), float(row['ask'])
            mid = bid + (ask-bid)/2
            # Compare prices only across uninterrupted usable observations.
            # Missing quotes invalidate the baseline rather than hiding a feed gap.
            result['spread_bps'] = ((ask-bid)/ask)/((1+bid/ask)/2)*10000
            result['baseline_reasons'] = {}
            result['quote_volume_24h'] = float(row['quote_volume_24h'])
            # Rolling 24h turnover is not interval volume; expose only a proxy.
            result['volume_proxy_kind'] = 'ROLLING_24H_TURNOVER_RATIO'
            result['snapshot_age_ms'] = now_ms-ts
            previous = volumes.get(s)
            current = result['quote_volume_24h']
            result['turnover_ratio'] = (current/previous[1] if previous and previous[1] > 0 and 0 < ts-previous[0] <= 75000 else None)
            if result['turnover_ratio'] is not None and not math.isfinite(result['turnover_ratio']):
                result['turnover_ratio'] = None
                result['turnover_ratio_reason'] = 'NONFINITE_RATIO'
            else:
                result['turnover_ratio_reason'] = 'AVAILABLE' if result['turnover_ratio'] is not None else 'NO_VALID_BASELINE'
            volumes[s] = (ts,current)
            # Enrichment must never be attributed to another instrument.
            if candles is not None and not isinstance(candles, dict):
                result['relative_volume_reason'] = 'INVALID_CANDLES_CONTAINER'
            elif candles is not None and s in candles:
                payload = candles[s]
                meta = payload.get('metadata') if isinstance(payload, dict) else None
                declared = meta.get('symbol') if isinstance(meta, dict) else None
                if isinstance(meta, dict) and declared is None:
                    result['relative_volume_reason'] = 'MISSING_SYMBOL'
                elif declared is not None and not matches_symbol(declared, s):
                    result['relative_volume_reason'] = 'WRONG_SYMBOL'
                else:
                    result['relative_volume'], result['relative_volume_reason'] = relative_volume(payload, now_ms)
            result['depth_reason'] = 'ORDER_BOOK_NOT_PROVIDED'
            if books is not None and not isinstance(books, dict):
                result['depth_reason'] = 'INVALID_BOOK_CONTAINER'
            elif books is not None and s in books:
                payload = books[s]
                meta = payload.get('metadata') if isinstance(payload, dict) else None
                declared = meta.get('symbol') if isinstance(meta, dict) else None
                if isinstance(meta, dict) and declared is None:
                    result['depth_reason'] = 'MISSING_SYMBOL'
                elif declared is not None and not matches_symbol(declared, s):
                    result['depth_reason'] = 'WRONG_SYMBOL'
                else:
                    result['depth'], result['depth_reason'] = book_depth(payload, now_ms)
            h = self.history.setdefault(s, deque())
            while h and h[0][0] < ts-915000:
                h.popleft()
            for minutes in (1,5,15):
                target = ts-minutes*60000
                base = next((p for t,p in reversed(h) if t <= target), None)
                baseline_ts = next((t for t,p in reversed(h) if t <= target), None)
                change = None if base is None or target-baseline_ts > 15000 else (mid/base-1)*100
                if change is not None and not math.isfinite(change):
                    change = None
                result['changes_pct'][minutes] = change
                result['baseline_reasons'][minutes] = (
                    'AVAILABLE' if change is not None else
                    'NO_BASELINE' if base is None else
                    'STALE_BASELINE' if target-baseline_ts > 15000 else
                    'NONFINITE_CHANGE')
                if change is not None:
                    for threshold in (1,3,5):
                        if abs(change)+1e-9 >= threshold:
                            result['alarms'].append((minutes, threshold, 'UP' if change > 0 else 'DOWN'))
            h.append((ts,mid))
        # A fresh quote alone does not establish a usable return window.
        report['window_coverage'] = {
            minutes: sum(row['changes_pct'].get(minutes) is not None
                         for row in report['radar'].values()) / max(1, len(inventory))
            for minutes in (1, 5, 15)
        }
        report['enrichment_coverage'] = {
            field: sum(row[field] is not None for row in report['radar'].values()) / max(1, len(inventory))
            for field in ('relative_volume', 'depth')
        }
        return report

class Tests(unittest.TestCase):
    def test_missing_pairs_expire_history(self):
        radar = Radar()
        pairs = {f'A{i}/EUR': dict(base=f'A{i}', quote='EUR', status='active') for i in range(600)}
        row = dict(symbol='A599/EUR', region='EEA', bid=100, ask=100,
                   last_price=100, quote_volume_24h=100)
        radar.scan(pairs, dict(metadata=dict(timestamp=0), data=[row]), 0)
        report = radar.scan(pairs, dict(metadata=dict(timestamp=916000), data=[]), 916000)
        self.assertNotIn('A599-EUR', radar.history)
        self.assertEqual(len(report['radar']), 600)
        self.assertEqual(report['radar']['A599-EUR']['reason'], 'MISSING_TICKER')
        self.assertFalse(report['execution_allowed'])

    def test_missing_quote_breaks_baseline(self):
        radar = Radar()
        pairs = {'A/EUR': dict(base='A', quote='EUR', status='active')}
        row = dict(symbol='A/EUR', region='EEA', bid=100, ask=100,
                   last_price=100, quote_volume_24h=100)
        radar.scan(pairs, dict(metadata=dict(timestamp=0), data=[row]), 0)
        radar.scan(pairs, dict(metadata=dict(timestamp=30000), data=[]), 30000)
        row.update(bid=106, ask=106, last_price=106)
        result = radar.scan(pairs, dict(metadata=dict(timestamp=60000), data=[row]), 60000)
        self.assertEqual(result['radar']['A-EUR']['alarms'], [])
        self.assertIsNone(result['radar']['A-EUR']['turnover_ratio'])
        self.assertFalse(result['execution_allowed'])

    def test_empty_inventory(self):
        report = Radar().scan({}, dict(metadata=dict(timestamp=100), data=[]), 100)
        self.assertEqual(report['window_coverage'], {1: 0, 5: 0, 15: 0})
        self.assertEqual(report['enrichment_coverage'], {'relative_volume': 0, 'depth': 0})
        self.assertFalse(report['execution_allowed'])

    def test_enrichment_coverage(self):
        ts = 4200000
        pairs = {f'A{i}/EUR': dict(base=f'A{i}', quote='EUR', status='active') for i in range(600)}
        row = dict(symbol='A599/EUR', region='EEA', bid=100, ask=101,
                   last_price=100, quote_volume_24h=100)
        candles = dict(metadata=dict(region='EEA', timestamp=ts),
                       data=[dict(start=t, volume=10) for t in range(300000, ts, 300000)])
        candles['metadata']['symbol'] = 'A599/EUR'
        radar = Radar()
        snapshot = dict(metadata=dict(timestamp=ts), data=[row])
        report = radar.scan(pairs, snapshot, ts, {'A599-EUR': candles})
        self.assertEqual(report['enrichment_coverage'], {'relative_volume': 1/600, 'depth': 0})
        self.assertEqual(radar.scan(pairs, snapshot, ts)['enrichment_coverage'],
                         {'relative_volume': 0, 'depth': 0})
        self.assertFalse(report['execution_allowed'])

    def test_enrichment_clock_is_observation_time(self):
        ts = 4200000
        pairs = {'B/GBP': dict(base='B', quote='GBP', status='active')}
        row = dict(symbol='B/GBP', region='EEA', bid=100, ask=101,
                   last_price=100, quote_volume_24h=100)
        candles = dict(metadata=dict(region='EEA', timestamp=ts+1000),
                       data=[dict(start=t, volume=10) for t in range(300000, ts, 300000)])
        book = dict(metadata=dict(region='EEA', timestamp=ts+1000),
                    data=dict(bids=[dict(price=100, quantity=2)],
                              asks=[dict(price=101, quantity=3)]))
        candles['metadata']['symbol'] = book['metadata']['symbol'] = 'B/GBP'
        report = Radar().scan(pairs, dict(metadata=dict(timestamp=ts), data=[row]),
                              ts+2000, {'B-GBP': candles}, {'B-GBP': book})
        result = report['radar']['B-GBP']
        self.assertEqual(result['relative_volume'], 1)
        self.assertEqual(result['depth']['age_ms'], 1000)
        self.assertFalse(report['execution_allowed'])
        book['metadata']['timestamp'] = ts+3000
        # A fresh radar isolates future-dated enrichment from replay rejection.
        report = Radar().scan(pairs, dict(metadata=dict(timestamp=ts), data=[row]),
                              ts+2000, books={'B-GBP': book})
        self.assertEqual(report['radar']['B-GBP']['depth_reason'], 'STALE_BOOK')
        self.assertIsNone(report['radar']['B-GBP']['depth'])
        self.assertEqual(report['enrichment_coverage']['depth'], 0)
        self.assertFalse(report['execution_allowed'])

    def test_visible_depth(self):
        ts = 100000
        payload = dict(metadata=dict(region='EEA', timestamp=ts),
                       data=dict(bids=[dict(price=100, quantity=2), dict(price=90, quantity=9)],
                                 asks=[dict(price=101, quantity=3)]))
        self.assertEqual(book_depth(payload, ts), (dict(bid_quote=200, ask_quote=303, age_ms=0), 'AVAILABLE'))
        self.assertEqual(book_depth(payload, ts+16000), (None, 'STALE_BOOK'))
        pairs = {'B/GBP': dict(base='B', quote='GBP', status='active')}
        row = dict(symbol='B/GBP', region='EEA', bid=100, ask=101,
                   last_price=100, quote_volume_24h=100)
        report = Radar().scan(pairs, dict(metadata=dict(timestamp=ts), data=[row]),
                              ts, books={'B-GBP': dict(payload, metadata=dict(payload['metadata'], symbol='B/GBP'))})
        self.assertEqual(report['radar']['B-GBP']['depth']['ask_quote'], 303)
        self.assertFalse(report['execution_allowed'])
        payload['metadata']['region'] = 'UK'
        self.assertEqual(book_depth(payload, ts), (None, 'WRONG_REGION'))

    def test_closed_interval_volume(self):
        ts = 4200000
        payload = dict(metadata=dict(region='EEA', timestamp=ts),
                       data=[dict(start=t, volume=10) for t in range(300000, ts, 300000)])
        payload['data'][-1]['volume'] = 40
        payload['data'].append(dict(start=ts, volume=99999))
        self.assertEqual(relative_volume(payload, ts), (4, 'AVAILABLE'))
        pairs = {'B/GBP': dict(base='B', quote='GBP', status='active')}
        row = dict(symbol='B/GBP', region='EEA', bid=100, ask=100,
                   last_price=100, quote_volume_24h=100)
        report = Radar().scan(pairs, dict(metadata=dict(timestamp=ts), data=[row]),
                              ts, {'B-GBP': dict(payload, metadata=dict(payload['metadata'], symbol='B/GBP'))})
        self.assertEqual(report['radar']['B-GBP']['relative_volume'], 4)
        self.assertFalse(report['execution_allowed'])
        payload['data'].pop(0)
        self.assertEqual(relative_volume(payload, ts), (None, 'MISSING_CANDLES'))
        self.assertEqual(relative_volume(payload, ts+20000), (None, 'STALE_CANDLES'))

    def test_wide_and_moves(self):
        pairs = {f'A{i}/EUR':dict(base=f'A{i}',quote='EUR',status='active') for i in range(501)}
        pairs['XRP/USD']=dict(base='XRP',quote='USD',status='active')
        radar=Radar()
        def scan(t, a, b):
            rows=[dict(symbol=s,region='EEA',bid=p,ask=p,last_price=p,quote_volume_24h=100) for s,p in [('A0/EUR',a),('A500/EUR',b),('XRP/USD',100)]]
            return radar.scan(pairs,dict(metadata=dict(timestamp=t),data=rows),t)
        for t in range(0,900000,10000):
            scan(t,100,100)
        r=scan(900000,106,94)
        self.assertEqual(len(r['radar']),502)
        self.assertEqual(r['radar']['A0-EUR']['turnover_ratio'],1)
        self.assertEqual(r['radar']['A0-EUR']['snapshot_age_ms'],0)
        self.assertIsNone(r['radar']['A0-EUR']['relative_volume'])
        self.assertEqual(r['radar']['A0-EUR']['relative_volume_reason'], 'INTERVAL_VOLUME_NOT_PROVIDED')
        self.assertEqual(r['radar']['A1-EUR']['relative_volume_reason'], 'NO_VALID_SNAPSHOT')
        self.assertEqual(r['radar']['A1-EUR']['depth_reason'], 'NO_VALID_SNAPSHOT')
        self.assertEqual(r['radar']['A0-EUR']['depth_reason'],'ORDER_BOOK_NOT_PROVIDED')
        self.assertEqual(len(r['radar']['A0-EUR']['alarms']),9)
        self.assertIn((15,5,'DOWN'),r['radar']['A500-EUR']['alarms'])
        self.assertEqual(r['radar']['A1-EUR']['reason'],'MISSING_TICKER')
        self.assertTrue(r['radar']['XRP-USD']['protected'])
        self.assertFalse(r['execution_allowed'])
        replay = scan(900000,106,94)
        self.assertEqual(replay['radar_error'],'NON_MONOTONIC_SNAPSHOT')
        self.assertEqual(len(replay['radar']),502)
        self.assertEqual(replay['radar_coverage'], 0)
        self.assertEqual(r['radar_coverage'], 3/502)
        self.assertEqual(r['window_coverage'], {1: 3/502, 5: 3/502, 15: 3/502})
        self.assertEqual(replay['window_coverage'], {1: 0, 5: 0, 15: 0})
        self.assertTrue(all(v['reason'] == 'NON_MONOTONIC_SNAPSHOT' and not v['alarms'] for v in replay['radar'].values()))
        self.assertTrue(replay['radar']['XRP-USD']['protected'])
        self.assertFalse(replay['execution_allowed'])
        self.assertEqual(radar.last_ts,900000)

    def test_invalid_cycle_breaks_baseline(self):
        radar = Radar()
        pairs = {'A/EUR': dict(base='A', quote='EUR', status='active')}
        def scan(t, price):
            row = dict(symbol='A/EUR', region='EEA', bid=price, ask=price,
                       last_price=price, quote_volume_24h=100)
            return radar.scan(pairs, dict(metadata=dict(timestamp=t), data=[row]), t)
        first = scan(0, 100)
        self.assertEqual(first['window_coverage'], {1: 0, 5: 0, 15: 0})
        self.assertIn('error', radar.scan(pairs, {}, 30000))
        self.assertFalse(radar.history)
        result = scan(60000, 104)
        self.assertEqual(result['radar']['A-EUR']['alarms'], [])
        self.assertEqual(result['window_coverage'], {1: 0, 5: 0, 15: 0})
        self.assertFalse(result['execution_allowed'])

    def test_invalid_snapshot_reports_entire_inventory(self):
        radar = Radar()
        pairs = {f'A{i}/GBP': dict(base=f'A{i}', quote='GBP', status='active') for i in range(600)}
        pairs['XPR/USDC'] = dict(base='XPR', quote='USDC', status='active')
        report = radar.scan(pairs, {}, 100)
        self.assertEqual(len(report['radar']), 601)
        self.assertEqual(report['radar_coverage'], 0)
        self.assertTrue(report['radar']['XPR-USDC']['protected'])
        self.assertTrue(all(r['reason'] == 'INVALID_SNAPSHOT' and not r['alarms']
                            for r in report['radar'].values()))
        self.assertEqual(radar.last_ts, -1)
        self.assertFalse(report['execution_allowed'])

    def test_stale_cycle_clears_baseline_not_watermark(self):
        radar = Radar()
        pairs = {'A/EUR': dict(base='A', quote='EUR', status='active')}
        row = dict(symbol='A/EUR', region='EEA', bid=100, ask=100,
                   last_price=100, quote_volume_24h=100)
        radar.scan(pairs, dict(metadata=dict(timestamp=0), data=[row]), 0)
        stale = radar.scan(pairs, dict(metadata=dict(timestamp=60000), data=[row]), 80000)
        self.assertEqual(stale['radar']['A-EUR']['reason'], 'STALE_SNAPSHOT')
        self.assertEqual(stale['radar_coverage'], 0)
        self.assertEqual(radar.last_ts, 0)
        self.assertFalse(radar.history)
        self.assertFalse(radar.volume_history)
        recovered = radar.scan(pairs, dict(metadata=dict(timestamp=80000), data=[row]), 80000)
        self.assertEqual(recovered['radar']['A-EUR']['alarms'], [])
        self.assertFalse(stale['execution_allowed'])

    def test_baseline_gap_reasons(self):
        radar = Radar()
        pairs = {'B/GBP': dict(base='B', quote='GBP', status='active')}
        def scan(t):
            row = dict(symbol='B/GBP', region='EEA', bid=100, ask=100,
                       last_price=100, quote_volume_24h=100)
            return radar.scan(pairs, dict(metadata=dict(timestamp=t), data=[row]), t)['radar']['B-GBP']
        self.assertEqual(scan(0)['baseline_reasons'][1], 'NO_BASELINE')
        result = scan(80000)
        self.assertEqual(result['baseline_reasons'][1], 'NO_BASELINE')
        self.assertEqual(result['alarms'], [])
        self.assertEqual(scan(140000)['baseline_reasons'][1], 'AVAILABLE')

    def test_transport_gap_resets_all_pairs(self):
        radar = Radar()
        pairs = {f'A{i}/EUR': dict(base=f'A{i}', quote='EUR', status='active') for i in range(600)}
        def scan(t, p):
            rows = [dict(symbol=s, region='EEA', bid=p, ask=p, last_price=p,
                         quote_volume_24h=100) for s in pairs]
            return radar.scan(pairs, dict(metadata=dict(timestamp=t), data=rows), t)
        scan(0, 100)
        scan(60000, 100)
        result = scan(360000, 106)
        self.assertEqual(result['continuity_reset'], 'TRANSPORT_GAP')
        self.assertEqual(len(result['radar']), 600)
        self.assertTrue(all(not r['alarms'] for r in result['radar'].values()))
        self.assertEqual(result['window_coverage'], {1: 0, 5: 0, 15: 0})
        self.assertFalse(result['execution_allowed'])

    def test_turnover_proxy_overflow(self):
        radar = Radar()
        pairs = {'B/GBP': dict(base='B', quote='GBP', status='active')}
        def scan(t, v):
            row = dict(symbol='B/GBP', region='EEA', bid=100, ask=100,
                       last_price=100, quote_volume_24h=v)
            return radar.scan(pairs, dict(metadata=dict(timestamp=t), data=[row]), t)
        scan(0, 5e-324)
        result = scan(10000, 1e308)
        row = result['radar']['B-GBP']
        self.assertIsNone(row['turnover_ratio'])
        self.assertEqual(row['turnover_ratio_reason'], 'NONFINITE_RATIO')
        self.assertFalse(result['execution_allowed'])
        import json
        json.dumps(result, allow_nan=False)

    def test_subnormal_spread_is_bounded(self):
        radar = Radar()
        pairs = {'A/EUR': dict(base='A', quote='EUR', status='active')}
        row = dict(symbol='A/EUR', region='EEA', bid=5e-324, ask=1e-323,
                   last_price=5e-324, quote_volume_24h=100)
        result = radar.scan(pairs, dict(metadata=dict(timestamp=0), data=[row]), 0)
        self.assertAlmostEqual(result['radar']['A-EUR']['spread_bps'], 6666.666666666667)
        self.assertFalse(result['execution_allowed'])

    def test_extreme_positive_prices(self):
        radar = Radar()
        pairs = {'A/EUR': dict(base='A', quote='EUR', status='active')}
        def scan(t, p):
            row = dict(symbol='A/EUR', region='EEA', bid=p, ask=p,
                       last_price=p, quote_volume_24h=100)
            return radar.scan(pairs, dict(metadata=dict(timestamp=t), data=[row]), t)
        scan(0, 5e-324)
        result = scan(60000, 1e308)['radar']['A-EUR']
        self.assertIsNone(result['changes_pct'][1])
        self.assertEqual(result['alarms'], [])
        self.assertEqual(result['spread_bps'], 0)

    def test_wrong_enrichment_symbol(self):
        ts = 4200000
        pairs = {'B/GBP': dict(base='B', quote='GBP', status='active')}
        row = dict(symbol='B/GBP', region='EEA', bid=100, ask=101,
                   last_price=100, quote_volume_24h=100)
        meta = dict(region='EEA', timestamp=ts, symbol='C/GBP')
        candles = dict(metadata=meta, data=[dict(start=t, volume=10)
                       for t in range(300000, ts, 300000)])
        book = dict(metadata=meta, data=dict(bids=[dict(price=100, quantity=2)],
                                            asks=[dict(price=101, quantity=3)]))
        report = Radar().scan(pairs, dict(metadata=dict(timestamp=ts), data=[row]),
                              ts, {'B-GBP': candles}, {'B-GBP': book})
        result = report['radar']['B-GBP']
        self.assertEqual(result['relative_volume_reason'], 'WRONG_SYMBOL')
        self.assertEqual(result['depth_reason'], 'WRONG_SYMBOL')
        self.assertEqual(report['enrichment_coverage'], {'relative_volume': 0, 'depth': 0})
        self.assertFalse(report['execution_allowed'])

    def test_malformed_enrichment_does_not_abort_market(self):
        ts = 4200000
        pairs = {f'A{i}/EUR': dict(base=f'A{i}', quote='EUR', status='active') for i in range(600)}
        rows = [dict(symbol=s, region='EEA', bid=100, ask=101,
                     last_price=100, quote_volume_24h=100) for s in pairs]
        bad = dict(metadata=None, data=[])
        report = Radar().scan(pairs, dict(metadata=dict(timestamp=ts), data=rows),
                              ts, {'A0-EUR': bad}, {'A0-EUR': bad})
        self.assertEqual(len(report['radar']), 600)
        self.assertEqual(report['radar']['A0-EUR']['relative_volume_reason'], 'INVALID_CANDLES')
        self.assertEqual(report['radar']['A0-EUR']['depth_reason'], 'INVALID_BOOK')
        self.assertEqual(report['radar_coverage'], 1)
        self.assertFalse(report['execution_allowed'])

    def test_stale_replay_breaks_continuity(self):
        radar = Radar()
        pairs = {'A/EUR': dict(base='A', quote='EUR', status='active'),
                 'B/USDC': dict(base='B', quote='USDC', status='active')}
        def scan(t, now, price):
            rows = [dict(symbol=s, region='EEA', bid=price, ask=price,
                         last_price=price, quote_volume_24h=100) for s in pairs]
            return radar.scan(pairs, dict(metadata=dict(timestamp=t), data=rows), now)
        scan(0, 0, 100)
        stale = scan(0, 20000, 100)
        self.assertEqual(stale['continuity_reset'], 'STALE_SNAPSHOT')
        self.assertEqual(radar.last_ts, 0)
        self.assertFalse(radar.history)
        recovered = scan(60000, 60000, 106)
        self.assertTrue(all(not row['alarms'] for row in recovered['radar'].values()))
        self.assertEqual(recovered['window_coverage'][1], 0)
        self.assertFalse(recovered['execution_allowed'])

    def test_invalid_enrichment_symbol_isolated(self):
        ts = 4200000
        pairs = {f'A{i}/EUR': dict(base=f'A{i}', quote='EUR', status='active') for i in range(600)}
        pairs['XPR/USDC'] = dict(base='XPR', quote='USDC', status='active')
        rows = [dict(symbol=s, region='EEA', bid=100, ask=101,
                     last_price=100, quote_volume_24h=100) for s in pairs]
        radar = Radar()
        radar.scan(pairs, dict(metadata=dict(timestamp=ts-60000), data=rows), ts-60000)
        for row in rows:
            row.update(bid=106, ask=107.06, last_price=106)
        bad = dict(metadata=dict(region='EEA', timestamp=ts, symbol=[]), data=[])
        report = radar.scan(pairs, dict(metadata=dict(timestamp=ts), data=rows),
                            ts, {'A0-EUR': bad}, {'A0-EUR': bad})
        self.assertEqual(len(report['radar']), 601)
        self.assertEqual(report['radar']['A0-EUR']['relative_volume_reason'], 'WRONG_SYMBOL')
        self.assertEqual(report['radar']['A0-EUR']['depth_reason'], 'WRONG_SYMBOL')
        self.assertIn((1, 5, 'UP'), report['radar']['A599-EUR']['alarms'])
        self.assertTrue(report['radar']['XPR-USDC']['protected'])
        self.assertEqual(report['radar_coverage'], 1)
        self.assertFalse(report['execution_allowed'])

    def test_invalid_enrichment_containers(self):
        pairs = {f'A{i}/EUR': dict(base=f'A{i}', quote='EUR', status='active') for i in range(600)}
        pairs['XRP/USDC'] = dict(base='XRP', quote='USDC', status='active')
        radar = Radar()
        def scan(t, price, candles=None, books=None):
            rows = [dict(symbol=s, region='EEA', bid=price, ask=price,
                         last_price=price, quote_volume_24h=100) for s in pairs]
            return radar.scan(pairs, dict(metadata=dict(timestamp=t), data=rows),
                              t, candles, books)
        scan(0, 100)
        report = scan(60000, 106, 42, ['A0-EUR'])
        self.assertEqual(len(report['radar']), 601)
        self.assertEqual(report['radar_coverage'], 1)
        self.assertEqual(report['enrichment_coverage'], {'relative_volume': 0, 'depth': 0})
        for row in report['radar'].values():
            self.assertEqual(row['relative_volume_reason'], 'INVALID_CANDLES_CONTAINER')
            self.assertEqual(row['depth_reason'], 'INVALID_BOOK_CONTAINER')
            self.assertIn((1, 5, 'UP'), row['alarms'])
        self.assertTrue(report['radar']['XRP-USDC']['protected'])
        self.assertFalse(report['execution_allowed'])

    def test_candles_fetched_before_close_not_final(self):
        ts = 4200000
        payload = dict(metadata=dict(region='EEA', timestamp=ts-1000),
                       data=[dict(start=t, volume=10) for t in range(300000, ts, 300000)])
        self.assertEqual(relative_volume(payload, ts), (None, 'CANDLES_BEFORE_WINDOW_CLOSE'))
        payload['metadata']['timestamp'] = ts
        self.assertEqual(relative_volume(payload, ts), (1, 'AVAILABLE'))

    def test_missing_enrichment_symbol(self):
        ts = 4200000
        pairs = {'A/EUR': dict(base='A', quote='EUR', status='active'),
                 'XRP/USDC': dict(base='XRP', quote='USDC', status='active')}
        rows = [dict(symbol=s, region='EEA', bid=100, ask=101,
                     last_price=100, quote_volume_24h=100) for s in pairs]
        meta = dict(region='EEA', timestamp=ts)
        candles = dict(metadata=meta, data=[dict(start=t, volume=10)
                       for t in range(300000, ts, 300000)])
        book = dict(metadata=meta, data=dict(bids=[dict(price=100, quantity=2)],
                                            asks=[dict(price=101, quantity=3)]))
        report = Radar().scan(pairs, dict(metadata=dict(timestamp=ts), data=rows),
                              ts, {'A-EUR': candles}, {'A-EUR': book})
        self.assertEqual(report['radar']['A-EUR']['relative_volume_reason'], 'MISSING_SYMBOL')
        self.assertEqual(report['radar']['A-EUR']['depth_reason'], 'MISSING_SYMBOL')
        self.assertEqual(report['enrichment_coverage'], {'relative_volume': 0, 'depth': 0})
        self.assertEqual(report['radar_coverage'], 1)
        self.assertTrue(report['radar']['XRP-USDC']['protected'])
        self.assertFalse(report['execution_allowed'])

if __name__ == '__main__':
    unittest.main()
