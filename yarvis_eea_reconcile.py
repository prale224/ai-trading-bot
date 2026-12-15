"""Pure research-only adapter for documented Revolut X EEA REST payloads."""
import re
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
        out.update(snapshot_age_ms=age, reasons=reasons,
                   quote_counts=dict(Counter(s.split('-')[1] for s in active)),
                   coverage=sum(v == 'SNAPSHOT_PRESENT' for v in reasons.values()) / len(active),
                   unexpected=sorted(set(rows)-set(active)),
                   inactive=sorted(set(inventory)-set(active)))
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        out.update(coverage=0, error=str(exc), reasons={s:'INVALID_SNAPSHOT' for s in out.get('inventory', [])})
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
    unittest.main()
