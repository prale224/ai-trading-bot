"""Standalone public-market educational study, no exchange account integration.
Adapted from J. Risk Financial Manag. 2026, 19(9), 692 (session reversal).
The original uses long, short, cash. Here only long/cash, fixed published UTC
boundaries, independently scheduled test periods, realistic cost sensitivity.
Counterfactual OHLC mark/open fills; no live signals or order APIs.
"""
import argparse, datetime as dt, hashlib, json, math, statistics, time
from pathlib import Path
import urllib.parse, urllib.request, urllib.error
H=3600; D=24*H
PAIRS={"BTC-USD":8,"ETH-USD":5}
COSTS=(0,.0002,.001,.0025)
CAPITAL=100.
def date(s):return int(dt.datetime.strptime(s,"%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp())
START=date("2026-08-01"); MID=date("2026-10-01"); END=date("2026-12-01")
def iso(t):return dt.datetime.fromtimestamp(t,dt.timezone.utc).isoformat()
def source(pair):
    if pair not in PAIRS:raise ValueError("unsupported research pair")
    a=START+PAIRS[pair]*H-13*H;b=END+PAIRS[pair]*H
    out={}
    for t in range(a,b,240*H):
        e=min(t+240*H,b);query=urllib.parse.urlencode({"start":iso(t),"end":iso(e),"granularity":H})
        url="https://api.exchange.coinbase.com/products/"+pair+"/candles?"+query
        for attempt in range(3):
            try:
                req=urllib.request.Request(url,headers={"Accept":"application/json","User-Agent":"public-session-study/1"})
                with urllib.request.urlopen(req,timeout=20) as f:raw=json.load(f)
                break
            except urllib.error.HTTPError as ex:
                if ex.code!=429 or attempt==2:raise
                time.sleep(3)
        time.sleep(.35)
        if not isinstance(raw,list):raise ValueError("invalid public OHLC response")
        for r in raw:
            ts=int(r[0])
            if not t<=ts<e:continue
            lo,hi,o,c,v=map(float,r[1:6])
            if ts%H or not all(math.isfinite(x) for x in (o,hi,lo,c,v)) or not 0<lo<=min(o,c)<=max(o,c)<=hi or v<=0:raise ValueError("invalid source bar")
            bar=(ts,o,hi,lo,c,v)
            if ts in out and out[ts]!=bar:raise ValueError("conflicting duplicate")
            out[ts]=bar
    missing=[t for t in range(a,b,H) if t not in out]
    if missing:raise ValueError("missing "+str(len(missing))+" hours, first "+iso(missing[0]))
    return out

def wants(pair,night,prior):
    if pair=="ETH-USD" and night:return True
    return prior<0

def study(pair,rows,a,b,cost):
    cutoff=PAIRS[pair]*H;a+=cutoff;b+=cutoff
    if any(t not in rows for t in range(a-13*H,b,H)):raise ValueError("incomplete window")
    cash=CAPITAL;qty=0.;entry=0.;turns=0;cycles=0;wins=0;fees=0.;peak=cash;dd=0.;sessions=0;long_sessions=0
    # Signal is based on the fully completed previous 12h close-to-close
    # return; hypothetical execution uses the following recorded opening price.
    # No close-price lookahead or implied short trade.
    for t in range(a,b,12*H):
        prior=rows[t-H][4]/rows[t-13*H][4]-1
        night=(t-cutoff)%D==12*H
        desired=wants(pair,night,prior)
        o=rows[t][1]
        if qty and not desired:
            gross=qty*o;f=gross*cost;fees+=f;cash+=gross-f;qty=0.;turns+=1;cycles+=1;wins+=cash>entry
        elif not qty and desired:
            entry=cash;qty=cash/(o*(1+cost));fees+=qty*o*cost;cash=0.;turns+=1
        sessions+=1;long_sessions+=bool(qty)
        for h in range(t,t+12*H,H):
            lo,c=rows[h][3],rows[h][4]
            low=cash+qty*lo*(1-cost);eq=cash+qty*c*(1-cost)
            dd=max(dd,1-low/peak);peak=max(peak,eq);dd=max(dd,1-eq/peak)
    mark=rows[b-H][4]
    if qty:
        gross=qty*mark;f=gross*cost;fees+=f;cash+=gross-f;qty=0.;cycles+=1;wins+=cash>entry;turns+=1
    hold=(mark*(1-cost)/(rows[a][1]*(1+cost))-1)*100
    return {"net_pct":round(cash-CAPITAL,6),"hold_net_pct":round(hold,6),"cash_pct":0,"max_adverse_drawdown_pct":round(dd*100,6),
      "position_changes":turns,"closed_cycles":cycles,"wins":wins,"cost_units":round(fees,6),"long_sessions":long_sessions,"total_sessions":sessions}
def selftest():
    assert wants("BTC-USD",False,-.01) and not wants("BTC-USD",True,.01)
    assert wants("ETH-USD",True,.01) and not wants("ETH-USD",False,.01)
    a=START+8*H;b=a+24*H;r={t:(t,100,100,100,100,1) for t in range(a-13*H,b,H)}
    assert study("BTC-USD",r,START,START+D,.0025)["net_pct"]==0
    r[a-H]=(a-H,100,100,99,99,1);r[a]=(a,99,101,99,101,1)
    assert study("BTC-USD",r,START,START+D,0)["net_pct"]>study("BTC-USD",r,START,START+D,.0025)["net_pct"]
    del r[a]
    try:study("BTC-USD",r,START,START+D,0)
    except ValueError:pass
    else:raise AssertionError("missing source should block")
    print("5 synthetic assertions passed: rule, cash, known signal, costs, missing data")
def main():
    p=argparse.ArgumentParser();p.add_argument("--selftest",action="store_true");p.add_argument("--output");a=p.parse_args()
    if a.selftest:return selftest()
    if not a.output:p.error("--output required")
    out={"research_only":True,"actual_orders":0,"version":"public-session-reversal-v1","citation":"https://doi.org/10.3390/jrfm19090692",
       "source":"Unauthenticated Coinbase Exchange public BTC/USD and ETH/USD OHLC, 1h", "cost_per_side":COSTS,
       "rules":"BTC 08 UTC long/cash reversal both sessions; ETH 05 UTC prior nighttime long and daytime long/cash reversal. Fixed published boundaries; no short, no personal data.",
       "limitations":["Long/cash variant rather than exact original long-short. Source venue differs from paper's Kraken history.","Historical hypothetical opening-price executions, no historic bid/ask, depth, taxes or account fee verification. No current signal."],"results":{}}
    for pair in PAIRS:
        try:
            r=source(pair)
            out["results"][pair]={"hourly_count":len(r),"data_sha256":hashlib.sha256(json.dumps(sorted(r.values())).encode()).hexdigest(),
              "periods":[{"label":name,"from":iso(s+PAIRS[pair]*H),"to_exclusive":iso(e+PAIRS[pair]*H),
                "scenarios":{str(cost):study(pair,r,s,e,cost) for cost in COSTS}}
                for name,s,e in (("holdout_A",START,MID),("holdout_B",MID,END),("full",START,END))]}
        except Exception as ex:out["results"][pair]={"error":type(ex).__name__+": "+str(ex)[:140]}
    Path(a.output).write_text(json.dumps(out,indent=2)+"\n")
    print("PUBLIC_SESSION_RESULT="+json.dumps(out,separators=(",",":")),flush=True)
if __name__=="__main__":main()
