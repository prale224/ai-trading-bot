"""Research only. Compare leader and laggard within each quote, with one day embargo."""
import csv
from datetime import datetime, timedelta
from math import prod
from yarvis_volume import factor

DAY = timedelta(days=1)


def rotate(rows, quote, start, days, lookback):
    trades = {(r['style'],datetime.fromisoformat(r['entry'])):r
              for r in rows if r['pair'].endswith('-'+quote)}
    chosen = []
    for i in range(days):
        t = start+i*DAY
        scores = {}
        for style in ('leader','laggard'):
            history = [float(r['gross']) for (s,d),r in trades.items()
                       if s==style and t-(lookback+1)*DAY<=d<t-DAY and r['gross']]
            if len(history)>=2:
                scores[style]=prod(factor(g,.001) for g in history)
        if not scores or max(scores.values())<=1:
            continue
        row=trades.get((max(scores,key=scores.get),t))
        if row:
            if not row['gross']:
                raise ValueError('Missing fill')
            chosen.append(row)
    return chosen


if __name__=='__main__':
    with open('daily_events.csv',encoding='utf-8-sig') as f:
        rows=list(csv.DictReader(f))
    late=min(datetime.fromisoformat(r['entry']) for r in rows if r['sample']=='late')
    for quote in ('EUR','USD','USDC'):
        for window in (3,7,14):
            picks=rotate(rows,quote,late,13,window)
            print(quote,window,len(picks),round(50*prod(factor(float(r['gross']),.001) for r in picks),2),
                  [r['pair'] for r in picks])
