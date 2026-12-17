"""Pure research-only adapter for documented Revolut X EEA REST payloads."""
import re
import math
from collections import Counter

def symbol(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Z0-9]+[-/][A-Z0-9]+', value):
        raise ValueError('INVALID_SYMBOL')
    return value.replace('/', '-')

def reconcile(pairs, tickers, now_ms, max_age_ms=15000):
    """No entry decisions; snapshot freshness is not per-trade freshness."""
    out = dict(mode='RESEARCH_ONLY', execution_allowed=False, inventory_complete=False)
    try:
        if type(now_ms) is not int or type(max_age_ms) is not int or max_age_ms <= 0:
            raise ValueError('INVALID_CLOCK')
        inventory = {}
        for key, row in pairs.items():
            s = symbol(key)
            if s != symbol(row['base'] + '-' + row['quote']) or s in inventory:
                raise ValueError('INVALID_PAIR')
            if row['status'] not in ('active', 'inactive'):
                raise ValueError('INVALID_STATUS')
            inventory[s] = row['status']
        active = sorted(s for s in inventory if inventory[s] == 'active')
        if not active:
            raise ValueError('EMPTY_ACTIVE_INVENTORY')
        out.update(inventory=active, inventory_complete=True)
        ts = tickers['metadata']['timestamp']
        if type(ts) is not int or ts > now_ms:
            raise ValueError('INVALID_TIMESTAMP')
        age = now_ms - ts
        rows = {}
        for row in tickers['data']:
            if row['region'] != 'EEA':
                continue
            s = symbol(row['symbol'])
            if s in rows:
                raise ValueError('DUPLICATE_TICKER')
            rows[s] = row
        reasons = {s: ('MISSING_TICKER' if s not in rows else 'STALE_SNAPSHOT' if age > max_age_ms else 'SNAPSHOT_PRESENT') for s in active}
        def usable(row):
            try:
                keys = ('last_price', 'bid', 'ask', 'quote_volume_24h')
                if any(isinstance(row[k], bool) for k in keys):
                    return False
                price, bid, ask, volume = (float(row[k]) for k in keys)
                return all(map(math.isfinite, (price, bid, ask, volume))) and price > 0 and 0 < bid <= ask and volume >= 0
            except (KeyError, ValueError, TypeError, OverflowError):
                return False
        analytical_reasons = {s: ('INVALID_MARKET_FIELDS' if reason == 'SNAPSHOT_PRESENT' and not usable(rows[s]) else reason) for s, reason in reasons.items()}
        quote_coverage = {}
        for s in active:
            quote = s.split('-')[1]
            counts = quote_coverage.setdefault(quote, dict(total=0, fresh=0, usable=0))
            counts['total'] += 1
            counts['fresh'] += int(reasons[s] == 'SNAPSHOT_PRESENT')
            counts['usable'] += int(analytical_reasons[s] == 'SNAPSHOT_PRESENT')
        for counts in quote_coverage.values():
            counts['coverage'] = counts['fresh'] / counts['total']
            counts['analytical_coverage'] = counts['usable'] / counts['total']
        out.update(quote_coverage=quote_coverage,
                   analytical_reasons=analytical_reasons,
                   analytical_coverage=sum(v == 'SNAPSHOT_PRESENT' for v in analytical_reasons.values()) / len(active),
                   snapshot_age_ms=age, reasons=reasons,
                   quote_counts=dict(Counter(s.split('-')[1] for s in active)),
                   coverage=sum(v == 'SNAPSHOT_PRESENT' for v in reasons.values()) / len(active),
                   unexpected=sorted(set(rows)-set(active)),
                   inactive=sorted(set(inventory)-set(active)))
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        out.update(coverage=0, analytical_coverage=0, error=str(exc), reasons={s:'INVALID_SNAPSHOT' for s in out.get('inventory', [])})
    return out

if __name__ == '__main__':
    import unittest
    class Tests(unittest.TestCase):
        def test_wide(self):
            pairs = {f'A{i}/EUR':dict(base=f'A{i}',quote='EUR',status='active') for i in range(503)}
            pairs['XRP/USDC'] = dict(base='XRP',quote='USDC',status='active')
            result = reconcile(pairs,dict(metadata=dict(timestamp=100),data=[dict(symbol='A0/EUR',region='EEA'),dict(symbol='XRP/USDC',region='UK')]),100)
            self.assertEqual(len(result['inventory']),504)
            self.assertEqual(result['coverage'],1/504)
            self.assertEqual(result['reasons']['XRP-USDC'],'MISSING_TICKER')
            self.assertFalse(result['execution_allowed'])
        def test_stale(self):
            p={'A/USD':dict(base='A',quote='USD',status='active')}
            r=reconcile(p,dict(metadata=dict(timestamp=100),data=[dict(symbol='A/USD',region='EEA')]),20000)
            self.assertEqual(r['reasons']['A-USD'],'STALE_SNAPSHOT')
            self.assertEqual(r['coverage'],0)
        def test_bad(self):
            self.assertFalse(reconcile({}, {}, 100)['inventory_complete'])
        def test_analytical_coverage(self):
            p={f'{s}/EUR':dict(base=s,quote='EUR',status='active') for s in ('A','B','C','D','XRP')}
            good=dict(region='EEA',last_price='2',bid='1.9',ask='2.1',quote_volume_24h='0')
            rows=[dict(good,symbol='A/EUR'),dict(good,symbol='B/EUR',bid='3'),dict(good,symbol='C/EUR',last_price='NaN'),dict(symbol='D/EUR',region='EEA')]
            r=reconcile(p,dict(metadata=dict(timestamp=100),data=rows),100)
            self.assertEqual(r['coverage'],4/5)
            self.assertEqual(r['analytical_coverage'],1/5)
            self.assertEqual(r['analytical_reasons']['D-EUR'],'INVALID_MARKET_FIELDS')
            self.assertEqual(r['analytical_reasons']['XRP-EUR'],'MISSING_TICKER')
            self.assertFalse(r['execution_allowed'])
        def test_quote_coverage(self):
            p = {f'A{i}/EUR': dict(base=f'A{i}', quote='EUR', status='active') for i in range(600)}
            p['B/GBP'] = dict(base='B', quote='GBP', status='active')
            p['XPR/USDC'] = dict(base='XPR', quote='USDC', status='active')
            good = dict(region='EEA', last_price=2, bid=1.9, ask=2.1, quote_volume_24h=100)
            rows = [dict(good, symbol='A599/EUR'), dict(good, symbol='B/GBP', bid=3)]
            r = reconcile(p, dict(metadata=dict(timestamp=100), data=rows), 100)
            self.assertEqual(r['quote_coverage']['EUR']['total'], 600)
            self.assertEqual(r['quote_coverage']['EUR']['analytical_coverage'], 1/600)
            self.assertEqual(r['quote_coverage']['GBP']['coverage'], 1)
            self.assertEqual(r['quote_coverage']['GBP']['analytical_coverage'], 0)
            self.assertEqual(r['quote_coverage']['USDC']['coverage'], 0)
            self.assertFalse(r['execution_allowed'])
    unittest.main()
