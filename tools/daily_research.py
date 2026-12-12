"""Offline Binance daily replay. Each symbol has .daily and .later JSON kline files.
Start timestamps 1688169600000 and 1767225600000 ms, limit 1000, interval 1d.
"""
import json
from datetime import datetime, timezone, timedelta, date
from pathlib import Path
from math import isfinite

SYMS = 'BTC ETH SOL ADA DOT SUI'.split()


def read(symbol):
    d = {}
    for ext in ('.daily','.later'):
        for row in json.loads(Path(symbol+ext).read_text()):
            t = datetime.fromtimestamp(row[0]/1000,timezone.utc)
            if t.date() >= date(2026,12,1):
                continue
            o,h,l,c = map(float,row[1:5])
            if row[0]%86400000 or not all(map(isfinite,(o,h,l,c))) or not 0<l<=min(o,c)<=max(o,c)<=h:
                raise ValueError('bad bar')
            if d.setdefault(t.date(),(o,h,l,c)) != (o,h,l,c):
                raise ValueError('conflict')
    start = date(2023,7,1)
    return [d[start+timedelta(days=i)] for i in range((date(2026,12,1)-start).days)]


def replay(data, year, rule, slip):
    start = (date(year,1,1)-date(2023,7,1)).days
    end = min(len(data[SYMS[0]]),start+(date(year+1,1,1)-date(year,1,1)).days)
    cash = peak = 100.
    dd = units = trades = 0
    pos = None
    buy = (1+slip)*1.0009
    sell = (1-slip)*.9991
    for i in range(start,end):
        pick = pos
        if (i-start)%7 == 0:
            ranks = {}
            for k,rows in data.items():
                c = rows[i-1][3]
                if rule == 'trend':
                    ok = c > sum(x[3] for x in rows[i-50:i])/50
                elif rule == 'breakout':
                    ok = c >= max(x[1] for x in rows[i-21:i-1]) if k != pos else c > min(x[2] for x in rows[i-11:i-1])
                elif rule == 'momentum':
                    ok = c > rows[i-61][3]
                else:
                    raise ValueError(rule)
                if ok:
                    ranks[k] = c/rows[i-31][3]-1
            pick = max(ranks,key=ranks.get,default=None)
        if pos != pick:
            if pos:
                cash += units*data[pos][i][0]*sell
            pos = pick
            if pos:
                units = cash*.25/(data[pos][i][0]*buy)
                cash *= .75
                trades += 1
        eq = cash + (units*data[pos][i][3]*sell if pos else 0)
        peak = max(peak,eq)
        dd = max(dd,1-eq/peak)
    return round(eq-100,4), trades, round(dd*100,4)


if __name__ == '__main__':
    data = {s:read(s) for s in SYMS}
    for r in ['trend','breakout','momentum']:
        for y in [2024,2025,2026]:
            print(r,y,replay(data,y,r,.0005),replay(data,y,r,.001))
