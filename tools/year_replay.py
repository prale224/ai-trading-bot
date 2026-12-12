"""Research only. Run python -m tools.year_replay from the archive directory.
Expects Binance spot monthly 15m zip files Dec 2024 through Dec 2025
and Revolut EEA 2216-bar SYMBOL.long.csv ending 2026-12-12 18 UTC exclusive.
Dependencies of ml_replay plus lightgbm==4.6.0.
"""
import csv
import io
import json
import math
import zipfile
from datetime import datetime, timezone, timedelta
import numpy as np
from lightgbm import LGBMClassifier
from tools import strategy_builder as sb, ml_replay as ml

RULES = {
    'ADA': ['false_break-20-60-45-1.5-0.015'],
    'DOT': ['band_return-20-50-45-1-0.015', 'band_return-20-50-45-1.5-0.015',
            'band_return-20-50-45-1.5-0.02', 'vwap_reclaim-24-96-50-1-0.02',
            'vwap_reclaim-24-96-50-1.5-0.02'],
    'SUI': ['band_return-20-50-45-1-0.02', 'vwap_reclaim-24-96-50-1.5-0.02']
}


def archive(symbol):
    rows = []
    t = datetime(2024, 12, 1, tzinfo=timezone.utc)
    for month in ['2024-12'] + [f'2025-{m:02}' for m in range(1,13)]:
        base = f'{symbol}USDT-15m-{month}'
        with zipfile.ZipFile(base+'.zip') as z, z.open(base+'.csv') as stream:
            for x in csv.reader(io.TextIOWrapper(stream)):
                scale = 1000 if month == '2024-12' else 1000000
                o,h,l,c,v = map(float,x[1:6])
                if int(x[0]) != int(t.timestamp())*scale or not (
                    all(map(math.isfinite,(o,h,l,c,v))) and v >= 0
                    and 0 < l <= min(o,c) <= max(o,c) <= h):
                    raise ValueError((symbol,t,x))
                rows.append((t,o,h,l,c,v))
                t += timedelta(minutes=15)
    if t != datetime(2026,1,1,tzinfo=timezone.utc):
        raise ValueError('incomplete year')
    return rows


def predict(rows):
    x = ml.matrix(rows)
    probs = []
    first = 31*96
    for month in range(1,13):
        start = next(i for i in range(first,len(rows)) if rows[i][0].month == month)
        end = next((i for i in range(start,len(rows)) if rows[i][0].month != month),len(rows))
        idx = range(start-28*96-1, start-ml.HORIZON)
        target = [int(ml.trade(rows,i+1,start,ml.SLIP)[-1] > 0) for i in idx]
        model = LGBMClassifier(n_estimators=60, learning_rate=.05, num_leaves=7,
                               min_child_samples=40, n_jobs=1, random_state=42, verbosity=-1)
        model.fit(np.array([x[i] for i in idx]),target)
        probs.extend(model.booster_.predict(np.array([x[i-1] for i in range(start,end)]),
                                            num_threads=1).tolist())
    if len(probs) != 365*96:
        raise ValueError('wrong forecast length')
    return {str(k): [ml.simulate(rows,first,len(rows),probs,k,v) for v in (.0005,.001)]
            for k in (.45,.55,.65)}


def run(symbol):
    spot = archive(symbol)
    eur = sb.load_csv(symbol+'.long.csv')
    if len(eur)!=2216 or eur[-1][0]!=datetime(2026,12,12,17,45,tzinfo=timezone.utc):
        raise ValueError('wrong EEA window')
    rules = {s['name']:s for s in sb.generate()}
    out = {}
    for key,rows,start,end in [('EUR_prior',eur,200,872),('USDT_year',spot,31*96,len(spot))]:
        f = sb.features(rows,{20,50,24,96,60})
        out[key] = {name:[sb.backtest(rows,f,rules[name],start,end,friction=v)
                          for v in (.0005,.001)] for name in RULES[symbol]}
    if symbol == 'SUI':
        out['EUR_continuous'] = [sb.backtest(eur,sb.features(eur,{20,50}),rules[RULES[symbol][0]],200,len(eur),friction=v) for v in (.0005,.001)]
    out['USDT_LightGBM'] = predict(spot)
    return out


if __name__ == '__main__':
    print(json.dumps({s:run(s) for s in RULES},indent=2))
