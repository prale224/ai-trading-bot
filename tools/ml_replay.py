"""Offline YARVIS research. Python 3.11+, scikit-learn 1.8.0.
python -m tools.ml_replay ADA.long.csv ETH.long.csv
Use 200 warmup + 21 days of consecutive 15m UTC OHLCV bars per CSV.
No model persistence, trading credentials, order API or network calls.
"""
import argparse
import json
from pathlib import Path
from sklearn.ensemble import RandomForestClassifier, ExtraTreesClassifier, GradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from tools.strategy_builder import load_csv, features, WARM

WEEK = 672
HORIZON = 8
FEE = .0009
SLIP = .0005


def models():
    return {
        "logit": make_pipeline(StandardScaler(), LogisticRegression(C=.1, max_iter=500)),
        "forest": RandomForestClassifier(n_estimators=80, min_samples_leaf=15, random_state=42),
        "extra": ExtraTreesClassifier(n_estimators=80, min_samples_leaf=15, random_state=42),
        "boost": GradientBoostingClassifier(n_estimators=40, max_depth=2, learning_rate=.05, random_state=42)
    }


def matrix(rows):
    ema, indicators = features(rows, (12, 48))
    result = {}
    for i in range(WARM-1, len(rows)):
        _, o, h, l, c, _ = rows[i]
        result[i] = [c/rows[i-n][4]-1 for n in (1, 4, 12, 24, 96)] + [
            c/ema[12][i]-1, c/ema[48][i]-1, (h-l)/c, (c-o)/o, *indicators[i]]
    return result


def trade(rows, start, end, slip):
    entry = rows[start][1]*(1+slip)
    stop, target = entry*.99, entry*1.015
    marks = []
    for j in range(start, min(start+HORIZON, end)):
        _, o, h, l, c, _ = rows[j]
        if o <= stop or o >= target:
            price = o
        elif l <= stop:
            price = stop
        elif h >= target:
            price = target
        else:
            price = c
            if j+1 < min(start+HORIZON, end):
                marks.append(price)
                continue
        marks.append(price)
        break
    return [p*(1-slip)*(1-FEE)/(entry*(1+FEE))-1 for p in marks]


def simulate(rows, start, end, probs, threshold, slip):
    equity = peak = 100.
    dd = count = wins = 0
    i = start
    while i < end:
        if probs[i-start] < threshold or rows[i-1][5] <= 0:
            i += 1
            continue
        marks = trade(rows, i, end, slip)
        for ret in marks:
            mark = equity*(1+.25*ret)
            peak = max(peak, mark)
            dd = max(dd, 1-mark/peak)
        equity = mark
        count += 1
        wins += marks[-1] > 0
        i += len(marks)
    return dict(net_pct=round(equity-100, 5), trades=count, wins=wins,
                max_drawdown_pct=round(dd*100, 5))


def forecast(rows, x, start):
    # The last label ends on start-1. The first prediction enters on start.
    idx = range(start-WEEK-1, start-HORIZON)
    train = [x[i] for i in idx]
    labels = [int(trade(rows, i+1, start, SLIP)[-1] > 0) for i in idx]
    if len(set(labels)) != 2:
        raise ValueError("Both classes required")
    test = [x[i-1] for i in range(start, start+WEEK)]
    return {name: model.fit(train, labels).predict_proba(test)[:, 1]
            for name, model in models().items()}


def evaluate(rows):
    if len(rows) < WARM+3*WEEK:
        raise ValueError("Insufficient data")
    rows = rows[-(WARM+3*WEEK):]
    x = matrix(rows)
    results = {}
    for start in (WARM+WEEK, WARM+2*WEEK):
        forecasts = forecast(rows, x, start)
        for name, probs in forecasts.items():
            for threshold in (.45, .55, .65):
                key = f"{name}-{threshold}"
                week = [simulate(rows, start, start+WEEK, probs, threshold, s)
                        for s in (SLIP, 2*SLIP)]
                results.setdefault(key, []).append(week)
    return {k:dict(weeks=v, passed=all(d['trades'] >= 10 and d['net_pct'] > 0
            and d['max_drawdown_pct'] <= 5 for pair in v for d in pair))
            for k, v in results.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+")
    output = {}
    for path in parser.parse_args().files:
        rows = load_csv(path)
        output[Path(path).name] = dict(first_test=rows[-2*WEEK][0].isoformat(),
            last_bar=rows[-1][0].isoformat(), results=evaluate(rows))
    print(json.dumps(dict(mode="RESEARCH_ONLY", instruments=output), indent=2))
