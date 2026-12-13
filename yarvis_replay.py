"""Offline research only. python yarvis_replay.py quotes.jsonl cutoff_utc [journal.json commits.json]
Input: one public research JSON payload per line. commits.json maps original SHA
to independently fetched GitHub created_at. Never writes to the journal.
"""
import json
import sys
from bisect import bisect_left, bisect_right
from datetime import datetime
from math import isfinite, prod


def ms(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("timezone required")
    return round(dt.timestamp()*1000)


def load(lines, cutoff):
    data = {}
    for line in lines:
        row = json.loads(line)
        t = row["as_of_ms"]
        if t > cutoff:
            continue
        if row["source"] != "REVOLUT_PUBLIC_EEA" or t in data:
            raise ValueError("unexpected source or duplicate snapshot")
        data[t] = {}
        for q in row["quotes"]:
            s = q["symbol"]
            if not s.endswith("-EUR") or s.split("-")[0] in {
                    "XRP", "XPR", "USDC", "USDT", "DAI", "EURC"}:
                continue
            if s in data[t] or not 0 < q["bid"] <= q["ask"] < float("inf"):
                raise ValueError("invalid or duplicate quote")
            data[t][s] = q
    return sorted(data), data


def audit(records, commits, times, data):
    links = {r["forecast_id"]: r for r in records if r["type"] == "forecast_commit"}
    for f in records:
        if f["type"] != "forecast" or f["decision"] != "ABSTAIN":
            continue
        key = f["id"]
        link = links.get(key, {})
        stamp = commits.get(link.get("commit_sha"))
        if not stamp or ms(stamp) != ms(link["commit_timestamp"]):
            yield key, "unverified_commit"
            continue
        t = ms(stamp)
        h = f["horizon_minutes"]
        short = h in (5, 15)
        limit = (2 if short else 10)*60000
        i = bisect_right(times, t)
        s = f["baseline_symbol"]
        if not 0 <= t-ms(f["snapshot_at"]) <= (120000 if short else 360000):
            yield key, "stale"
        elif i == 0 or i == len(times) or times[i]-t > limit:
            yield key, "entry_window"
        else:
            target = times[i]+60000*h
            j = bisect_left(times, target)
            if j == len(times) or times[j]-target > limit:
                yield key, "exit_window"
            elif any(s not in data[times[k]] or times[k]-times[k-1] > 360000
                     for k in range(i, j+1)):
                yield key, "coverage_gap"
            else:
                yield key, "cash_timing_ok"


def replay(times, data, sign, horizon, gated=False):
    # One position per strategy. Rank at signal, buy next snapshot.
    # Reserve the full window even if the quote disappears.
    free = missing = 0
    factors = []
    for i, t in enumerate(times[:-1]):
        if t < free:
            continue
        choices = [(sign*q["ret_15m_pct"], s) for s, q in data[t].items()
                   if q.get("ret_15m_pct") is not None and isfinite(q["ret_15m_pct"])]
        if gated:
            choices = [(move, s) for move, s in choices if move >= 2*100*(
                data[t][s]["ask"]*1.0014/(data[t][s]["bid"]*.9986)-1)]
        if not choices or max(choices)[0] <= 0:
            continue
        s = max(choices)[1]
        entry = times[i+1]
        target = entry+horizon*60000
        j = bisect_left(times, target)
        if j == len(times):
            break
        free = times[j]+1
        if times[j]-target > 600000 or any(
                times[k]-times[k-1] > 360000 or s not in data[times[k]]
                for k in range(i+1, j+1)):
            missing += 1
            continue
        factors.append(data[times[j]][s]["bid"]*.9986 /
                       (data[entry][s]["ask"]*1.0014))
    return dict(closed=len(factors), incomplete=missing, wins=sum(x > 1 for x in factors),
                completed_only_pct=round(100*(prod(factors)-1), 3) if factors else None)


if __name__ == "__main__":
    with open(sys.argv[1]) as stream:
        times, data = load(stream, ms(sys.argv[2]))
    print(len(times), len(set().union(*data.values())))
    if len(sys.argv) == 5:
        with open(sys.argv[3]) as journal, open(sys.argv[4]) as commits:
            for result in audit(json.load(journal)["records"], json.load(commits), times, data):
                print(*result)
    for sign in (1, -1):
        for h in (15, 60):
            for window in (times, times[:len(times)//2], times[len(times)//2:]):
                for gated in (False, True):
                    print(sign, h, len(window), gated, replay(window, data, sign, h, gated))
