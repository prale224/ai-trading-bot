"""Offline EUR spot adaptation of Connors RSI(2), hourly instead of daily."""
from yarvis_volume import H, read_bars, factor, PROTECTED, utc
from pathlib import Path
import json
from math import prod


def indicators(bars):
    out = {}
    closes = []
    gain = loss = 0
    for t,(op,c,v) in sorted(bars.items()):
        if t-H not in bars:
            closes = []
            gain = loss = 0
        if closes:
            delta = c-closes[-1]
            gain = (gain+max(delta,0))/2
            loss = (loss+max(-delta,0))/2
        closes.append(c)
        if len(closes)<200 or not v:
            continue
        rsi = 100*gain/(gain+loss) if gain+loss else 50
        turnover = sum(bars[t-j*H][1]*bars[t-j*H][2] for j in range(24))
        out[t] = (c>sum(closes[-200:])/200, rsi, c>sum(closes[-5:])/5, turnover)
    return out


def replay(data, signals, start, end, threshold, max_hours=None):
    position = None
    trades = []
    for t in range(start,end-H,H):
        if position:
            s,price,entered = position
            if not (max_hours and t+H-entered >= max_hours*H) and (t not in signals[s] or not signals[s][t][2]):
                continue
            bar = data[s].get(t+H)
            if not bar or not bar[2]:
                raise ValueError(('missing exit',s,utc(t)))
            trades.append(bar[0]/price)
            position = None
        else:
            pool = [(d[t][3],s) for s,d in signals.items()
                    if t in d and d[t][0] and d[t][1]<threshold and d[t][3]>=100000]
            if pool:
                _,s = max(pool)
                bar = data[s].get(t+H)
                if not bar or not bar[2]:
                    raise ValueError(('missing entry',s,utc(t)))
                position = s,bar[0],t+H
    if position:
        s,price,entered = position
        bar = data[s][end-H]
        if not bar[2]:
            raise ValueError('missing final mark')
        trades.append(bar[1]/price)
    return trades


if __name__=='__main__':
    end = json.loads(Path('tickers.json').read_text())['metadata']['timestamp']//H*H
    data = {p.stem:read_bars(p,end) for p in Path('hourly').glob('*-EUR.json')
            if p.stem.split('-')[0] not in PROTECTED | {'USDC','USDT'}}
    signals = {s:indicators(b) for s,b in data.items()}
    for limit in (None,4):
        print("Max hours",limit)
        for level in (5,10):
            for start,stop in [(end-672*H,end-336*H),(end-336*H,end)]:
                gross = replay(data,signals,start,stop,level,limit)
                net = sorted(factor(x,.001) for x in gross)
                print(level,utc(start),len(net),sum(x>1 for x in net),
                      'EUR',round(50*prod(net),2),'without best',round(50*prod(net[:-1]),2),
                      'stress',round(50*prod(factor(x,.003) for x in gross),2))
