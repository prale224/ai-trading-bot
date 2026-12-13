"""Offline screen, no trading. Run after yarvis_history.py in the same folder.
Uses only hourly bars completed before the initial inventory snapshot.
No historical bid/ask or order book is inferred from today's quotes.
"""
from pathlib import Path
import json
import csv
from collections import defaultdict
from datetime import datetime, timezone
from statistics import mean, median
from math import isfinite, prod

H = 3600000
FEE = .0009
PROTECTED = {'XRP','XPR'}


def write(name, rows):
    with open(name, 'w', newline='', encoding='utf-8-sig') as f:
        out = csv.DictWriter(f, fieldnames=list(rows[0]))
        out.writeheader()
        out.writerows(rows)


def utc(t):
    return datetime.fromtimestamp(t/1000, timezone.utc).isoformat()


def read_bars(path, end):
    obj = json.loads(path.read_text())
    if obj['metadata']['region'] != 'EEA':
        raise ValueError(path)
    bars = {}
    for q in obj['data']:
        t = q['start']
        if t+H > min(end, obj['metadata']['timestamp']):
            continue
        prices = [float(q[k]) for k in ('open','close','volume')]
        if t % H or t in bars or min(prices[:2]) <= 0 or prices[2] < 0 or not all(map(isfinite,prices)):
            raise ValueError((path, t))
        bars[t] = prices
    return bars


def signals(symbol, bars, split, end):
    # Anchor signal at close t, use next open, hold 4 hours.
    for t in sorted(bars):
        if t+6*H > end or t < split < t+6*H:
            continue
        prior = [bars.get(t-i*H) for i in range(1,25)]
        if None in prior:
            continue
        op, close, vol = bars[t]
        move = close/prior[0][1]-1
        avg = sum(p[2] for p in prior)/24
        if not prior[0][2] or not avg or not vol or abs(move) < .01:
            continue
        rvol = vol/avg
        daily = sum(p[1]*p[2] for p in prior)
        entry = bars.get(t+H)
        exit_bar = bars.get(t+5*H)
        ok = (entry and exit_bar and entry[2]>0 and exit_bar[2]>0
              and all(t+i*H in bars for i in range(2,5)))
        yield dict(symbol=symbol, quote=symbol.split('-')[1], t=t,
                   sample='early' if t<split else 'late',
                   side='rise' if move>0 else 'dip',
                   volume_band='a_<1' if rvol<1 else 'b_1-2' if rvol<2 else 'c_2-5' if rvol<5 else 'd_5+',
                   rvol=rvol, turnover=daily,
                   daily_band='a_<10k' if daily<10000 else 'b_10k-100k' if daily<100000 else 'c_100k+',
                   gross=exit_bar[0]/entry[0] if ok else None)


def factor(gross, friction):
    return gross*(1-FEE)*(1-friction)/((1+FEE)*(1+friction))


def summarize(rows):
    valid = [r for r in rows if r['gross'] is not None]
    returns = [100*(factor(r['gross'], .001)-1) for r in valid]
    stress = [100*(factor(r['gross'], .003)-1) for r in valid]
    return dict(signals=len(rows), completed=len(valid), missing=len(rows)-len(valid),
                pairs=len({r['symbol'] for r in valid}),
                wins=sum(v>0 for v in returns),
                mean_pct=round(mean(returns),4) if returns else '',
                median_pct=round(median(returns),4) if returns else '',
                stressed_pct=round(mean(stress),4) if stress else '')


def grouped(events, keys):
    groups = defaultdict(list)
    for r in events:
        groups[tuple(r[k] for k in keys)].append(r)
    return [dict(zip(keys,key), **summarize(rows)) for key,rows in sorted(groups.items())]


def portfolio(events):
    # Fixed EUR-only test, no conversion assumption. Reserve a slot even for a missing fill.
    chosen = []
    free = 0
    for r in sorted(events,key=lambda x:(x['t'], -x['turnover'], x['symbol'])):
        if r['quote']!='EUR' or r['turnover']<100000 or r['rvol']<2 or r['t']<free:
            continue
        chosen.append(r)
        free = r['t']+5*H
    return chosen


def main():
    tick = json.loads(Path('tickers.json').read_text())
    end = tick['metadata']['timestamp']//H*H
    split = end-14*24*H
    inventory, events = [], []
    observed = {x['symbol']:x for x in tick['data'] if x['region']=='EEA'}
    config = json.loads(Path('pairs.json').read_text())
    for name, cfg in config.items():
        if cfg['status']=='active':
            observed.setdefault(name,dict(symbol=name,region='EEA'))
    for x in observed.values():
        if x['region']!='EEA':
            continue
        s = x['symbol'].replace('/','-')
        path = Path('hourly',s+'.json')
        bars = read_bars(path,end) if path.exists() else {}
        observe = s.split('-')[0] in PROTECTED
        bid, ask = float(x.get('bid') or 0), float(x.get('ask') or 0)
        inventory.append(dict(pair=s,hours=len(bars),active_hours=sum(v[2]>0 for v in bars.values()),
                              first_utc=utc(min(bars)) if bars else '',last_utc=utc(max(bars)) if bars else '',
                              observe_only=int(observe),volume24_quote=x.get('quote_volume_24h'),
                              spread_bps=round(20000*(ask-bid)/(ask+bid),2) if 0<bid<=ask else ''))
        if not observe:
            events.extend(signals(s,bars,split,end))
    write('inventory.csv', inventory)
    print('cutoff',utc(end),'split',utc(split),'symbols',len(inventory),'hours',sum(i['hours'] for i in inventory))
    if not events:
        return
    write('events.csv',events)
    for key in ('volume_band','daily_band'):
        write(key+'.csv',grouped(events,['quote','side',key,'sample']))
    write('rvol.csv',grouped(events,['side','volume_band','sample']))
    write('pairs.csv',grouped(events,['symbol','side','sample']))
    results = []
    for side in ('rise','dip'):
        for sample in ('early','late'):
            picks = portfolio([r for r in events if r['side']==side and r['sample']==sample])
            total = prod(factor(r['gross'],.001) for r in picks if r['gross'] is not None)
            results.append(dict(side=side,sample=sample,**summarize(picks),
                                completed_only_eur=round(50*total,2)))
    write('eur_portfolio.csv',results)


if __name__ == '__main__':
    main()
