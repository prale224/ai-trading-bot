"""Research only. Stream JSONL public snapshots via stdin.
Each snapshot has as_of_ms, quotes [{symbol,bid,ask,ret_15m_pct}].
CFDs require asset_class=CFD, explicit fee per side as fraction,
and all-in carry fraction for the next 15 min on the entry quote.
Use separate symbol identifiers for each contract and currency.
No leverage, orders or capital allocation. Results per observation.
"""
from collections import defaultdict
from math import isfinite
from statistics import mean
import json
import sys


def evaluate(rows, universe=(), crypto_fee=.0014, slip=0):
    data = defaultdict(dict)
    for symbol in universe:
        data[symbol]
    prior = None
    t = 0
    for row in sorted(rows, key=lambda x: x['as_of_ms']):
        stamp = row['as_of_ms']
        t += 1 if prior is None or 290000 <= stamp-prior <= 310000 else 5
        prior = stamp
        for q in row['quotes']:
            key = q['symbol']
            if t in data[key]:
                raise ValueError('duplicate symbol and time')
            data[key][t] = q
    results = {}
    for symbol, series in data.items():
        stats = {}
        for direction in (1, -1):
            returns = []
            missing = 0
            free = 0
            for t, q in sorted(series.items()):
                move = q.get('ret_15m_pct')
                if t < free or move is None or not isfinite(move) or direction*move <= 0:
                    continue
                free = t+4
                window = [series.get(i) for i in range(t, t+5)]
                if any(not x or not (0 < x['bid'] <= x['ask'] < float('inf'))
                       for x in window):
                    missing += 1
                    continue
                entry, exit_quote = window[1], window[4]
                kind = q.get('asset_class', 'CRYPTO' if symbol.endswith(('-EUR','-USD','-USDC')) else None)
                if any(x.get('asset_class', kind) != kind for x in window):
                    missing += 1
                    continue
                if kind == 'CFD':
                    costs = (entry.get('fee'), exit_quote.get('fee'), entry.get('carry_15m'))
                elif kind == 'CRYPTO':
                    costs = (crypto_fee, crypto_fee, 0)
                else:
                    missing += 1
                    continue
                if any(x is None or not isfinite(x) or x < 0 for x in costs):
                    missing += 1
                    continue
                buy, sell, carry = costs
                returns.append(100*(exit_quote['bid']*(1-sell-slip)/
                                    (entry['ask']*(1+buy+slip))-1-carry))
            stats['trend' if direction == 1 else 'dip'] = (returns, missing)
        results[symbol] = stats
    return results


def report(results):
    for rule in ('trend', 'dip'):
        pooled = []
        skipped = 0
        for symbol, stats in sorted(results.items()):
            values, missing = stats[rule]
            skipped += missing
            pooled.extend(values)
            print(rule, symbol, len(values), round(mean(values), 5) if values else None, missing)
        if pooled:
            print(rule, 'pooled N, mean %, wins, excluded', len(pooled),
                  round(mean(pooled), 5), sum(x > 0 for x in pooled), skipped)


if __name__ == '__main__':
    report(evaluate(json.loads(line) for line in sys.stdin if line.strip()))
