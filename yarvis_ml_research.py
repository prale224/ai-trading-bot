"""Small supervised quote classifier. Offline research only; no order access.
Fixed features, fixed threshold, chronological purged split. Not an LLM.
"""
import math
from statistics import median
from yarvis_research import STABLE, PROTECTED

EXCLUDED=set(STABLE)|set(PROTECTED)|{"BTC","XRP","XPR"}
COST=.0014
TARGET=.005
FEATURES=("ret_1m","ret_3m","ret_5m","ret_10m","abs_return_median_10m","spread_fraction")
THRESHOLD=.60

def quote(r):
    try:return all(math.isfinite(r[k]) and r[k]>0 for k in ("bid","ask","mid")) and r["bid"]<=r["ask"]
    except (TypeError,KeyError):return False

def examples(samples):
    # At most one observation window per 10 minutes; label uses next quote
    # after signal, then a five-minute hold. No overlapping time windows
    # of execution/labels; symbols in one window remain correlated.
    out=[];next_signal=0
    for i in range(10,len(samples)-6):
        stamp,now=samples[i]
        if stamp<next_signal:continue
        seq=samples[i-10:i+7]
        if any(not 45000<=b[0]-a[0]<=90000 for a,b in zip(seq,seq[1:])):continue
        entry=samples[i+1];exit=samples[i+6]
        if not 270000<=exit[0]-entry[0]<=330000:continue
        next_signal=stamp+600000
        pool=[]
        for symbol,r in now.items():
            if not symbol.endswith("-EUR") or symbol.split("-")[0] in EXCLUDED or not quote(r) or r.get("excluded_from_strategy") or r.get("volume_estimated"):continue
            if (r.get("quote_volume_24h") or 0)<100000 or r.get("spread_bps") is None or not 0<=r["spread_bps"]<=20:continue
            pool.append((symbol,r))
        for symbol,r in sorted(pool,key=lambda p:(-p[1]["quote_volume_24h"],p[0]))[:6]:
            past=[m.get(symbol) for _,m in samples[i-10:i+1]]
            if not all(quote(x) for x in past):continue
            a=entry[1].get(symbol);b=exit[1].get(symbol)
            if not quote(a) or not quote(b):continue
            ps=[x["mid"] for x in past]
            x=[ps[-1]/ps[-1-j]-1 for j in (1,3,5,10)]+[median(abs(v/u-1) for u,v in zip(ps,ps[1:])),r["spread_bps"]/10000]
            net=b["bid"]*(1-COST)/(a["ask"]*(1+COST))-1
            if not all(math.isfinite(v) for v in x+[net]):continue
            out.append(dict(stamp=stamp,feature_start=samples[i-10][0],end=exit[0],symbol=symbol,x=x,y=int(net>=TARGET),net=net))
    return out

def sigmoid(x):
    return 1/(1+math.exp(-max(-40,min(40,x))))

def train(rows):
    n=len(rows);d=len(FEATURES)
    means=[sum(r["x"][j] for r in rows)/n for j in range(d)]
    scales=[max(1e-6,math.sqrt(sum((r["x"][j]-means[j])**2 for r in rows)/n)) for j in range(d)]
    def standard(x):return [max(-6,min(6,(a-b)/s)) for a,b,s in zip(x,means,scales)]
    zs=[standard(r["x"]) for r in rows];ys=[r["y"] for r in rows]
    w=[0.]*d;bias=0.
    for _ in range(150):
        g=[0.]*d;gb=0.
        for z,y in zip(zs,ys):
            e=sigmoid(bias+sum(a*b for a,b in zip(w,z)))-y
            gb+=e
            for j in range(d):g[j]+=e*z[j]
        bias-=.1*gb/n
        for j in range(d):w[j]-=.1*(g[j]/n+.05*w[j])
    return lambda x:sigmoid(bias+sum(a*b for a,b in zip(w,standard(x))))

def evaluate(rows,predict):
    # Select at most one pair per decision window, not all overlapping rows.
    best={}
    baseline={}
    for r in rows:
        prob=predict(r["x"])
        if r["stamp"] not in baseline:baseline[r["stamp"]]=r
        if prob>=THRESHOLD and (r["stamp"] not in best or prob>best[r["stamp"]][0]):
            best[r["stamp"]]=(prob,r)
    def metrics(values):
        n=len(values);profits=sum(max(0,r["net"]) for r in values);losses=-sum(min(0,r["net"]) for r in values)
        return dict(decisions=n,mean_net_pct=round(100*(profits-losses)/n,6) if n else None,
                    win_rate_pct=round(100*sum(r["net"]>0 for r in values)/n,2) if n else None,
                    target_hits=sum(r["y"] for r in values),profit_factor=round(profits/losses,4) if losses>0 else None)
    return dict(model=metrics([r for _,r in best.values()]),liquidity_first_baseline=metrics(list(baseline.values())),
                candidate_rows=len(rows),base_rate_pct=round(100*sum(r["y"] for r in rows)/len(rows),2) if rows else None)

def study(samples):
    report=dict(mode="RESEARCH_ONLY",model="regularized_logistic_regression",target_net_pct=100*TARGET,probability_threshold=THRESHOLD,
                features=list(FEATURES),note="Fixed supervised experiment; minute quotes, modeled costs, next snapshot entry and 5-minute exit. Select at most one pair per 10-minute window. No actual fills or calibrated probability guarantee. No orders; not an approved strategy.")
    if len(samples)<240:return {**report,"status":"INSUFFICIENT_HISTORY"}
    a=samples[len(samples)//2][0];b=samples[3*len(samples)//4][0]
    rows=examples(samples)
    dev=[r for r in rows if r["end"]<a]
    val=[r for r in rows if r["feature_start"]>=a and r["end"]<b]
    hold=[r for r in rows if r["feature_start"]>=b]
    report["split_rows"]=[len(dev),len(val),len(hold)]
    report["split_windows"]=[len({r["stamp"] for r in s}) for s in (dev,val,hold)]
    if len(dev)<80 or sum(r["y"] for r in dev)<10 or sum(not r["y"] for r in dev)<10 or min(report["split_windows"])<10:
        return {**report,"status":"INSUFFICIENT_INDEPENDENT_WINDOWS_OR_CLASSES"}
    predict=train(dev)
    report["validation"]=evaluate(val,predict)
    m=report["validation"]["model"]
    report["status"]="VALIDATION_REJECTED"
    if m["decisions"]<10 or (m["mean_net_pct"] or 0)<=0 or (m["profit_factor"] is not None and m["profit_factor"]<1.2):
        return report
    report["holdout"]=evaluate(hold,predict)
    m=report["holdout"]["model"]
    report["status"]="FURTHER_PAPER_RESEARCH_ONLY" if m["decisions"]>=10 and (m["mean_net_pct"] or 0)>0 and (m["profit_factor"] is None or m["profit_factor"]>=1.2) else "HOLDOUT_REJECTED"
    return report

def self_test():
    assert study([])["status"]=="INSUFFICIENT_HISTORY"
    data=[{"x":[float(i)]*len(FEATURES),"y":int(i>0)} for i in range(-20,21)]
    p=train(data)
    assert p([10.]*len(FEATURES))>p([-10.]*len(FEATURES))
    def row(price,symbol):
        return dict(symbol=symbol,bid=price*.999,ask=price*1.001,mid=price,spread_bps=20,quote_volume_24h=200000)
    s=[(100000000+i*60000,{"ABC-EUR":row(100+i*.2,"ABC-EUR"),"XRP-EUR":row(100+i,"XRP-EUR")}) for i in range(40)]
    rows=examples(s)
    assert rows and all(r["symbol"]=="ABC-EUR" for r in rows)
    assert all(r["end"]<q["stamp"] for r,q in zip(rows,rows[1:]))
    assert rows[0]["x"]==examples(s[:17])[0]["x"]
