"""Research only: fixed Berlin-time session hypotheses on hourly UTC OHLC data.
Input CSV: symbol,timestamp,open,close (ISO timestamps with timezone).
No orders. Costs are round-trip basis points; missing hours are rejected.
"""
import csv, json, math, statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
BERLIN = ZoneInfo("Europe/Berlin")
WINDOWS = {"evening_short": (18,22,-1), "overnight_long": (22,8,1),
           "morning_long": (8,12,1), "afternoon_long": (15,18,1)}
def study(rows, cost_bps=28):
    if not math.isfinite(cost_bps) or cost_bps < 0: raise ValueError("invalid cost")
    series=defaultdict(dict)
    for r in rows:
        t=datetime.fromisoformat(r["timestamp"].replace("Z","+00:00"))
        if t.tzinfo is None: raise ValueError("timezone required")
        t=t.astimezone(timezone.utc)
        p=float(r["open"])
        if t.minute or t.second or t.microsecond or not math.isfinite(p) or p<=0: raise ValueError("invalid hourly open")
        if t in series[r["symbol"]]: raise ValueError("duplicate hour")
        series[r["symbol"]][t]=p
    output=[]
    for symbol, prices in sorted(series.items()):
        dates=sorted({t.astimezone(BERLIN).date() for t in prices})
        if len(dates)<2: continue
        split=dates[int(len(dates)*.7)]
        for name,(a,b,side) in WINDOWS.items():
            samples=[]
            for d in dates:
                start=datetime.combine(d,datetime.min.time(),BERLIN)+timedelta(hours=a)
                end=datetime.combine(d+timedelta(days=int(b<=a)),datetime.min.time(),BERLIN)+timedelta(hours=b)
                start,end=start.astimezone(timezone.utc),end.astimezone(timezone.utc)
                hours=int((end-start).total_seconds()/3600)
                if not all(start+timedelta(hours=i) in prices for i in range(hours+1)): continue
                gross=side*(prices[end]/prices[start]-1)*100
                samples.append((d,gross,gross-cost_bps/100))
            for period,subset in [("development",[x for x in samples if x[0]<split-timedelta(days=1)]),("holdout",[x for x in samples if x[0]>=split])]:
                net=[x[2] for x in subset]
                output.append(dict(symbol=symbol,window=name,period=period,n=len(net),mean_net_pct=statistics.mean(net) if net else None,win_rate=sum(x>0 for x in net)/len(net) if net else None,stress_mean_pct=statistics.mean(net)-.10 if net else None,status="RESEARCH_ONLY"))
    return output
def self_test():
    start=datetime(2025,1,1,tzinfo=timezone.utc)
    rows=[dict(symbol="TEST",timestamp=(start+timedelta(hours=i)).isoformat(),open=100+i*.01) for i in range(24*20)]
    out=study(rows,0)
    assert any(x["window"]=="morning_long" and x["mean_net_pct"]>0 for x in out if x["n"])
    assert any(x["window"]=="evening_short" and x["mean_net_pct"]<0 for x in out if x["n"])
if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("csv",nargs="?")
    p.add_argument("--cost-bps",type=float,default=28)
    p.add_argument("--self-test",action="store_true")
    a=p.parse_args()
    if a.self_test: self_test(); print("PASS")
    elif a.csv:
        with open(a.csv,newline="") as f: print(json.dumps(study(csv.DictReader(f),a.cost_bps),indent=2))
    else: p.error("CSV or --self-test required")
