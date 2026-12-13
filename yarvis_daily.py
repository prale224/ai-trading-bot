"""Exploratory long-only variant inspired by doi:10.1016/j.irfa.2021.101908.
Rank by prior 24h return within the top 10 by estimated turnover for each quote.
No leverage, short positions, conversion between quotes or automatic orders.
"""
import json
from pathlib import Path
from yarvis_volume import H, read_bars, factor, PROTECTED, utc, write


def rank(universe,t):
    choices = []
    for s,bars in universe.items():
        prev = [bars.get(t-i*H) for i in range(1,26)]
        if None in prev or not prev[0][2] or not prev[-1][2]:
            continue
        turnover = sum(p[1]*p[2] for p in prev[:24])
        if turnover < 100000 or sum(p[2]>0 for p in prev[:24])<20:
            continue
        choices.append((turnover,prev[0][1]/prev[-1][1]-1,s))
    return sorted(choices,reverse=True)[:10]


def daily(universe,start,stop,style):
    result = []
    # Full entry and exit candles must belong to this window.
    for t in range(start,stop-24*H,24*H):
        pool = rank(universe,t)
        if len(pool)<2:
            continue
        choose = max if style=='leader' else min
        turnover,change,s = choose(pool,key=lambda item:item[1])
        if (style=='leader' and change<=0) or (style=='laggard' and change>=0):
            continue
        bars = universe[s]
        a,b = bars.get(t),bars.get(t+24*H)
        valid = a and b and a[2]>0 and b[2]>0
        result.append(dict(entry=utc(t),pair=s,prior_change_pct=change*100,
                           turnover=turnover,gross=b[0]/a[0] if valid else None))
    return result


def performance(rows,friction):
    balance = high = 1.
    dd = 0.
    for row in rows:
        if row['gross'] is None:
            continue
        balance *= factor(row['gross'],friction)
        high = max(balance,high)
        dd = max(dd,1-balance/high)
    return round(100*(balance-1),3),round(100*dd,3)


def main():
    tick = json.loads(Path('tickers.json').read_text())
    end = tick['metadata']['timestamp']//H*H
    split = end-336*H
    result, ledger = [], []
    for quote in ['EUR','USD','USDC']:
        universe = {}
        for x in tick['data']:
            if x['region']!='EEA':
                continue
            base,q = x['symbol'].split('/')
            if q!=quote or base in PROTECTED:
                continue
            name = base+'-'+q
            file = Path('hourly',name+'.json')
            if file.exists():
                universe[name] = read_bars(file,end)
        for style in ['leader','laggard']:
            for sample,start,stop in [('early',split-26*24*H,split),('late',split,end)]:
                rows = daily(universe,start,stop,style)
                valid = [r for r in rows if r['gross'] is not None]
                ret,dd = performance(rows,.001)
                result.append(dict(quote=quote,style=style,sample=sample,
                                   completed=len(valid),missing=len(rows)-len(valid),
                                   wins=sum(factor(r['gross'],.001)>1 for r in valid),
                                   net_pct=ret if valid else '',max_drawdown_pct=dd if valid else '',
                                   stressed_pct=performance(rows,.003)[0] if valid else ''))
                ledger.extend(dict(style=style,sample=sample,**r) for r in rows)
    write('daily.csv',result)
    if ledger:
        write('daily_events.csv',ledger)

if __name__=='__main__':
    main()
