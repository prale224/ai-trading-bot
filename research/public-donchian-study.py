"""Standalone public-market educational replication exercise.
Inspired by Zarattini/Pagani/Barbon, SFI working paper 25-80 (2025).
Simplified three fixed equal-weight BTC/USD sleeves; no leverage, no sizing
using personal funds, no trading APIs, signal alerts, or account access.
Frozen post-publication dates and rules. Historical counterfactual only.
"""
import argparse, datetime as dt, hashlib, json, math, statistics
import urllib.request, urllib.parse
from pathlib import Path

DAY=86400
def stamp(s):return int(dt.datetime.strptime(s,"%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp())
START=stamp("2025-11-01"); MID=stamp("2026-05-01"); END=stamp("2026-12-01")
WINDOWS=(5,20,60); WARM=max(WINDOWS)*DAY; COSTS=(.0025,.005)
STARTING=100.
SOURCE="Kraken public BTC/USD daily OHLC, no auth"

def read_public():
    query=urllib.parse.urlencode({"pair":"XBTUSD","interval":1440,"since":START-WARM})
    req=urllib.request.Request("https://api.kraken.com/0/public/OHLC?"+query,headers={"Accept":"application/json","User-Agent":"public-donchian-research/1"})
    with urllib.request.urlopen(req,timeout=25) as f:d=json.load(f)
    if d.get("error") or "XXBTZUSD" not in d.get("result",{}):raise ValueError("public source unavailable")
    raw=d["result"]["XXBTZUSD"];rows={}
    # Official endpoint supplies an unfinished final observation. Remove it.
    for r in raw[:-1]:
        t=int(r[0])
        if not START-WARM<=t<END:continue
        o,h,l,c,v=map(float,[r[1],r[2],r[3],r[4],r[6]])
        if t%DAY or not all(math.isfinite(x) for x in (o,h,l,c,v)) or not 0<l<=min(o,c)<=max(o,c)<=h or v<=0:raise ValueError("invalid public OHLC")
        b=(t,o,h,l,c,v)
        if t in rows and rows[t]!=b:raise ValueError("conflicting bar")
        rows[t]=b
    missing=[t for t in range(START-WARM,END,DAY) if t not in rows]
    if missing:raise ValueError("incomplete public dataset: "+str(len(missing))+" days")
    return rows

def decision(closes,active,old_stop):
    upper=max(closes);lower=min(closes);mid=(upper+lower)/2
    if active:
        # The previously established stop is evaluated first. The updated
        # midpoint is not retroactively used to cause an earlier exit.
        if closes[-1]<old_stop:return False,None
        return True,max(old_stop,mid)
    if closes[-1]==upper and upper>lower:return True,mid
    return False,None

def sleeve(rows,a,b,n,cost):
    cash=STARTING;qty=0.;stop=None;entries=0;exits=0;wins=0;entry=0.;fee=0.
    eq=[];lows=[];peak=STARTING;dd=0.
    # Start flat; daily close t-1 dictates theoretical action at open t.
    for t in range(a,b,DAY):
        closes=[rows[k][4] for k in range(t-n*DAY,t,DAY)]
        want,newstop=decision(closes,qty>0,stop)
        _,o,h,l,c,v=rows[t]
        if qty and not want:
            gross=qty*o;f=gross*cost;cash+=gross-f;fee+=f;qty=0.;exits+=1;wins+=cash>entry
        elif not qty and want:
            entry=cash;qty=cash/(o*(1+cost));fee+=qty*o*cost;cash=0.;entries+=1
        stop=newstop if qty else None
        low=cash+qty*l*(1-cost);value=cash+qty*c*(1-cost)
        dd=max(dd,1-low/peak);peak=max(peak,value);dd=max(dd,1-value/peak)
        eq.append(value);lows.append(low)
    if qty:
        # Close-of-window liquidation mark is explicitly modeled, never claimed fill.
        gross=qty*rows[b-DAY][4];f=gross*cost;cash+=gross-f;qty=0.;fee+=f;exits+=1;wins+=cash>entry
    return {"net_pct":round(cash-STARTING,6),"entries":entries,"closed_cycles":exits,"wins":wins,
            "marked_dd_pct":round(dd*100,6),"modeled_cost":round(fee,6),"equity":eq,"low_equity":lows}

def ensemble(rows,a,b,cost):
    ss=[sleeve(rows,a,b,n,cost) for n in WINDOWS]
    value=[statistics.fmean(s["equity"][i] for s in ss) for i in range((b-a)//DAY)]
    low=[statistics.fmean(s["low_equity"][i] for s in ss) for i in range(len(value))]
    peak=STARTING;dd=0.
    for v,l in zip(value,low):dd=max(dd,1-l/peak);peak=max(peak,v);dd=max(dd,1-v/peak)
    first=rows[a][1];last=rows[b-DAY][4]
    return {"net_pct":round(statistics.fmean(s["net_pct"] for s in ss),6),"max_adverse_drawdown_pct":round(dd*100,6),
        "hold_net_pct":round((last*(1-cost)/(first*(1+cost))-1)*100,6),
        "cash_pct":0,"closed_cycles":sum(s["closed_cycles"] for s in ss),
        "sleeves":{str(n):{k:v for k,v in s.items() if k not in ("equity","low_equity")} for n,s in zip(WINDOWS,ss)}}

def selftest():
    assert decision([1,2,3,4,5],False,None)==(True,3)
    assert decision([1,1,1,1,1],False,None)==(False,None)
    assert decision([1,2,3,4,2],True,3)==(False,None)
    assert decision([1,2,3,4,4],True,3)==(True,3)
    assert decision([1,2,6,7,8],True,3)==(True,4.5)
    a=START;r={t:(t,100,100,100,100,1) for t in range(a-WARM,a+DAY,DAY)}
    assert ensemble(r,a,a+DAY,.005)["net_pct"]==0
    r[a-DAY]=(a-DAY,100,105,100,105,1);r[a]=(a,105,107,105,107,1)
    assert ensemble(r,a,a+DAY,.0025)["net_pct"]>ensemble(r,a,a+DAY,.005)["net_pct"]
    print("7 deterministic educational simulation assertions passed")
def main():
    p=argparse.ArgumentParser();p.add_argument("--self-test",action="store_true");p.add_argument("--output");a=p.parse_args()
    if a.self_test:return selftest()
    if not a.output:p.error("--output required")
    rows=read_public()
    result={"source":SOURCE,"paper_reference":"SFI Working Paper 25-80; SSRN 5209907","paper_only":True,"real_orders":0,
        "data_days":len(rows),"data_sha256":hashlib.sha256(json.dumps(sorted(rows.values())).encode()).hexdigest(),
        "windows":WINDOWS,"model":"equal-weight independent long/cash sleeves, close signals next-open execution, ratcheting midpoint, no volatility sizing",
        "cost_assumptions_per_side":COSTS,"periods":[],"limitations":["Not exact paper replication. No account-specific fees or historical depth. All fills hypothetical.","One venue/pair; post-publication retrospective sample, not prospective or guaranteed. No current signal generated."]}
    for label,x,y in [("post_publication_1",START,MID),("post_publication_2",MID,END),("full",START,END)]:
        result["periods"].append({"label":label,"from":dt.datetime.fromtimestamp(x,dt.timezone.utc).date().isoformat(),
          "to_exclusive":dt.datetime.fromtimestamp(y,dt.timezone.utc).date().isoformat(),
          "base":ensemble(rows,x,y,COSTS[0]),"stress":ensemble(rows,x,y,COSTS[1])})
    Path(a.output).write_text(json.dumps(result,indent=2)+"\n")
    print("PUBLIC_DONCHIAN_RESULT="+json.dumps(result,separators=(",",":")),flush=True)
if __name__=="__main__":main()
