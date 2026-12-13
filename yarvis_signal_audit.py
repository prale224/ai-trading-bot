"""Offline diagnostic only. Run after yarvis_volume.py. No order placement."""
import csv
from math import prod
from statistics import mean
from yarvis_volume import portfolio, factor, utc


def audit(rows):
    selected = portfolio(rows)
    skipped = [r for r in rows if r not in selected]
    def returns(items):
        return [factor(float(r['gross']),.001)-1 for r in items]
    def balance(values):
        return round(50*prod(1+r for r in values),2)
    if any(not r['gross'] for r in rows):
        raise ValueError('Incomplete outcomes')
    values = returns(selected)
    if not values:
        return {'signals':len(rows),'closed':0}
    result = dict(signals=len(rows), hours=len({r['t'] for r in rows}),
                  closed=len(values),wins=sum(v>0 for v in values),
                  final=balance(values),without_best=balance(sorted(values)[:-1]),
                  without_top3=balance(sorted(values)[:-3]) if len(values)>3 else None,
                  selected_pct=100*mean(values),
                  skipped_pct=100*mean(returns(skipped)) if skipped else None)
    # Leave out one UTC day at a time, keeping original positions fixed.
    days = [utc(r['t'])[:10] for r in rows]
    if len(set(days))>1:
        result['min_day_excluded_pct']=min((100*mean(v for v,d in zip(returns(rows),days) if d!=day),day)
                                           for day in set(days))
    return result


if __name__=='__main__':
    with open('events.csv',encoding='utf-8-sig') as f:
        rows=[dict(r,t=int(r['t']),turnover=float(r['turnover']),rvol=float(r['rvol']))
              for r in csv.DictReader(f) if r['quote']=='EUR' and r['side']=='dip'
              and float(r['turnover'])>=100000 and float(r['rvol'])>=2]
    for sample in ['early','late']:
        print(sample,audit([r for r in rows if r['sample']==sample]))
    # Equal weight among at most three highest-turnover simultaneous signals.
    for sample in ['early','late']:
        subset=[r for r in rows if r['sample']==sample]
        baskets=[]
        for pick in portfolio(subset):
            group=sorted((r for r in subset if r['t']==pick['t']),
                         key=lambda r:(-r['turnover'],r['symbol']))[:3]
            baskets.append(mean(factor(float(r['gross']),.001) for r in group))
        print(sample,'basket',round(50*prod(baskets),2))
