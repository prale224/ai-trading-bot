"""Fixed 28-day absolute momentum / 5-day review. Research only, no private API.
Daily completed bars, delayed to next day open. Historical tests are hypothetical.
3 chronological nonoverlapping 56-day blocks, last two held out; no calibration.
"""
import argparse, datetime as dt, hashlib, json, math, statistics, time
from decimal import Decimal, ROUND_FLOOR
from pathlib import Path
import urllib.request, urllib.parse, urllib.error

D=86400000; H=3600000; BLOCK=56*D; WARM=28*D
END=int(dt.datetime(2026,12,4,tzinfo=dt.timezone.utc).timestamp()*1000); START=END-3*BLOCK
FORWARD_START=END+D
PAIRS=("BTC/EUR","ETH/EUR","SOL/EUR","PEPE/EUR")
COSTS=(.0019,.003); CAPITAL=10.; VERSION="slow-28d-5d-v1"

def utc(t):return dt.datetime.fromtimestamp(t/1000,dt.timezone.utc).isoformat()
def sha(obj):return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":")).encode()).hexdigest()
def get(path):
    if not (path=="1.0/public/configuration/pairs?region=EEA" or path.startswith(tuple("1.0/public/candles/"+p.replace("/","-")+"?" for p in PAIRS))):
        raise ValueError("not allowed public endpoint")
    for i in range(3):
        try:
            req=urllib.request.Request("https://revx.revolut.com/api/"+path,headers={"User-Agent":"YARVIS-PAPER-slow-momentum/1","Accept":"application/json"})
            with urllib.request.urlopen(req,timeout=15) as res:data=json.load(res)
            time.sleep(1.12)
            return data
        except urllib.error.HTTPError as e:
            if e.code!=429 or i==2:raise
            try:delay=float(e.headers.get("Retry-After","3000"))/1000
            except ValueError:delay=3
            if delay>30:raise
            time.sleep(max(1.2,delay))
def page(pair,a,b,interval):
    url="1.0/public/candles/"+pair.replace("/","-")+"?"+urllib.parse.urlencode({"interval":interval,"since":a,"until":b-1,"region":"EEA"})
    raw=get(url)
    if raw["metadata"]["region"]!="EEA" or int(raw["metadata"]["timestamp"])<b:raise ValueError("region/completion")
    return raw["data"]
def insert(rows,x,a,b,ms):
    t=int(x["start"])
    if not a<=t<b:return
    o,h,l,c,v=map(float,(x["open"],x["high"],x["low"],x["close"],x["volume"]))
    if t%ms:raise ValueError("unaligned candle interval "+str(ms//60000)+"m (offset "+str(t%ms)+"ms)")
    if not all(math.isfinite(y) for y in (o,h,l,c,v)) or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:raise ValueError("invalid OHLCV bounds")
    k=(t,o,h,l,c,v)
    if t in rows and rows[t]!=k:raise ValueError("conflicting candle")
    rows[t]=k

def daily(pair,a,b):
    # Prefer actual daily EEA bars. If unsupported, aggregate genuine complete
    # 4-hour source bars; 1h fallback only if the venue lacks 4h candles.
    used=None;detail={};step_days=60
    for interval in (1440,240,60):
        ms=interval*60000
        chunk=(min(60,max(1,400*ms//D)))*D
        try:
            raw={}
            for t in range(a,b,chunk):
                e=min(t+chunk,b)
                for x in page(pair,t,e,interval):insert(raw,x,t,e,ms)
            if not raw:
                detail[str(interval)]="empty";continue
            days={}
            for t in range(a,b,D):
                stamps=list(range(t,t+D,ms))
                if all(k in raw for k in stamps):
                    bars=[raw[k] for k in stamps]
                    days[t]=(t,bars[0][1],max(x[2] for x in bars),min(x[3] for x in bars),bars[-1][4],sum(x[5] for x in bars))
            if not days:
                detail[str(interval)]="no complete day";continue
            # Do not fall back solely to improve result; retain available true
            # coverage and block any test with missing days.
            used=interval
            return days,{"source_interval_min":used,"valid_source_bars":len(raw),"missing_days":len(list(range(a,b,D)))-len(days),"attempts":detail}
        except urllib.error.HTTPError as e:
            if e.code!=400:raise
            detail[str(interval)]="HTTP_400_UNSUPPORTED"
            continue
        except ValueError as e:
            if interval==60:raise
            detail[str(interval)]=str(e)[:100]
            continue
    raise ValueError("no usable candle interval: "+str(detail))

def cfg(raw,pair):
    c=raw[pair]
    if c["base"]+"/"+c["quote"]!=pair or c["status"]!="active":raise ValueError("inactive or mismatch")
    vals=tuple(float(c[x]) for x in ("base_step","min_order_size","max_order_size","min_order_size_quote"))
    if not all(math.isfinite(v) and v>0 for v in vals) or vals[1]>vals[2]:raise ValueError("size settings")
    return vals

def lot(q,step):
    d=Decimal(str(step))
    return float((Decimal(str(q))/d).to_integral_value(rounding=ROUND_FLOOR)*d)

def target(prior):
    if len(prior)!=28:raise ValueError("missing warmup")
    return prior[-1][4]>prior[0][4] and prior[-1][4]>statistics.fmean(x[4] for x in prior) and prior[-1][5]>0

def score(rows,a,b,settings,cost,liquidate=True):
    needed=range(a-WARM,b,D);missing=[t for t in needed if t not in rows]
    if missing:return {"status":"INCOMPLETE","missing_days":len(missing),"first_missing":utc(missing[0])}
    step,mi,ma,mq=settings
    cash=CAPITAL;units=0.;spent=0.;pnl=[];peak=CAPITAL;drawdown=0.;costs=0.;days_long=0;blocked=0;unpriced=0;changes=0
    def sell(p):
        nonlocal cash,units,costs,changes
        if units*p<mq:raise ValueError("exit below quote min")
        proceeds=units*p*(1-cost);cash+=proceeds;costs+=units*p*cost;pnl.append(proceeds-spent);units=0
        changes+=1
    for t in range(a,b,D):
        s=rows[t];_,o,h,l,c,v=s
        if (t-a)%(5*D)==0:
            wanted=target([rows[x] for x in range(t-WARM,t,D)])
            if bool(units)!=wanted:
                # No fill is inferred from a midpoint-only day.
                if v==0:unpriced+=1
                elif units:sell(o)
                else:
                    p=o*(1+cost);q=lot(min(cash/p,ma),step)
                    if q<mi or q*o<mq or q*p>cash+1e-9:blocked+=1
                    else:
                        units=q;spent=q*p;cash-=spent;costs+=q*o*cost;changes+=1
        if units:
            days_long+=1
            drawdown=max(drawdown,1-(cash+units*l*(1-cost))/peak)
        eq=cash+units*c*(1-cost);peak=max(peak,eq);drawdown=max(drawdown,1-eq/peak)
    last=rows[b-D][4]
    marked=cash+units*last*(1-cost)
    if units and liquidate:
        if rows[b-D][5]<=0:unpriced+=1
        sell(last)
    ho=rows[a][1];hq=lot(min(CAPITAL/(ho*(1+cost)),ma),step)
    hold=CAPITAL-hq*ho*(1+cost)+hq*last*(1-cost)
    return {"status":"COMPLETE" if not unpriced else "UNPRICED_BLOCKED",
        "net_pct":round((marked/CAPITAL-1)*100,6),"cash_eur":round(cash,8),"open_virtual_units":round(units,12),
        "closed_trades":len(pnl),"winning_trades":sum(x>0 for x in pnl),
        "max_adverse_drawdown_pct":round(drawdown*100,6),"modeled_cost_eur":round(costs,8),
        "days_long":days_long,"days_cash":(b-a)//D-days_long,"hold_net_pct":round((hold/CAPITAL-1)*100,6),
        "unpriced_attempts":unpriced,"size_rejections":blocked,"position_changes":changes}

def gate(blocks):
    """No cherry-picked asset. Require all 4 assets in each portfolio period.
    Both independent historical holdout periods aggregate positive and beat hold,
    at least 4 closed trades total in holdouts, no individual sleeve >15% DD.
    """
    if any(len(b)!=len(PAIRS) or any(x["status"]!="COMPLETE" for x in b.values()) for b in blocks):return "INCOMPLETE_BLOCKED"
    for b in blocks[1:]:
        if statistics.fmean(x["net_pct"] for x in b.values())<=0:return "REJECT_HOLDOUT"
        if statistics.fmean(x["net_pct"]-x["hold_net_pct"] for x in b.values())<0:return "REJECT_HOLD_BENCHMARK"
    if sum(x["closed_trades"] for b in blocks[1:] for x in b.values())<4:return "INSUFFICIENT_TRADES"
    if max(x["max_adverse_drawdown_pct"] for b in blocks for x in b.values())>15:return "REJECT_DRAWDOWN"
    if statistics.fmean(x["net_pct"] for x in blocks[0].values())<=0:return "INCONSISTENT_DISCOVERY"
    return "HISTORICAL_CANDIDATE_ONLY"

def selftest():
    a=START
    r=[(t,100,100,100,100,1) for t in range(a-WARM,a,D)]
    assert not target(r)
    r[-1]=(r[-1][0],102,102,102,102,1);assert target(r)
    r[-1]=(*r[-1][:5],0);assert not target(r)
    c=(.0001,.0001,1000,.01)
    flat={t:(t,100,100,100,100,1) for t in range(a-WARM,a+2*D,D)}
    assert score(flat,a,a+2*D,c,.003)["net_pct"]==0
    del flat[a];assert score(flat,a,a+2*D,c,.003)["status"]=="INCOMPLETE"
    r[-1]=(*r[-1][:5],1)
    data={x[0]:x for x in r};data[a]=(a,102,103,102,103,1);data[a+D]=(a+D,103,104,103,104,1)
    low=score(data,a,a+2*D,c,.0019);high=score(data,a,a+2*D,c,.003)
    assert low["closed_trades"]==1 and low["net_pct"]>high["net_pct"]
    assert score(data,a,a+2*D,c,.003,False)["open_virtual_units"]>0
    assert lot(.0059,.001)==.005
    print("8 synthetic assertions passed; no account access",flush=True)

def main():
    p=argparse.ArgumentParser();p.add_argument("--self-test",action="store_true");p.add_argument("--output");p.add_argument("--forward-end",help="UTC date after fixed 2026-12-05 cohort start, exclusive")
    a=p.parse_args()
    if a.self_test:return selftest()
    if not a.output:p.error("--output required")
    forward=bool(a.forward_end)
    start,end=START,END
    if forward:
        start=FORWARD_START
        end=int(dt.datetime.strptime(a.forward_end,"%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp()*1000)
        now=int(time.time()*1000)
        if not start<end<=min(start+56*D,now):p.error("invalid completed forward date")
    periods=[(start,end)] if forward else [(t,t+BLOCK) for t in range(start,end,BLOCK)]
    report={"version":VERSION,"paper_only":True,"real_orders":0,"actual_pnl_eur":None,"mode":"prospective" if forward else "historical",
      "spec":{"start":utc(start),"end":utc(end),"warmup_days":28,"review_days":5,"capital_eur_each":CAPITAL,
        "entry":"positive prior 28-day close trend and close above mean","cost_per_side":COSTS,"pairs":PAIRS,
        "notes":"No future prices or use of live capital; modeled 0.19/0.30% all-in costs per side; no guaranteed fills. Independent sleeves, not actual portfolio."},"results":{}}
    raw=get("1.0/public/configuration/pairs?region=EEA")
    for pair in PAIRS:
        try:
            c=cfg(raw,pair);rows,info=daily(pair,start-WARM,end)
            blocks=[{"start":utc(x),"end":utc(y),"base":score(rows,x,y,c,COSTS[0],not forward),"stress":score(rows,x,y,c,COSTS[1],not forward)} for x,y in periods]
            result={"complete_daily_bars":len(rows),"bars_sha256":sha(sorted(rows.values())),**info,"blocks":blocks}
        except Exception as e:result={"error":type(e).__name__+": "+str(e)[:120]}
        report["results"][pair]=result
        print(pair,json.dumps(result,separators=(",",":")),flush=True)
    aggregates=[];stress_blocks=[]
    for i,(x,y) in enumerate(periods):
        b={pair:v["blocks"][i]["stress"] for pair,v in report["results"].items() if "blocks" in v};stress_blocks.append(b)
        good=len(b)==len(PAIRS) and all(z["status"]=="COMPLETE" for z in b.values())
        aggregates.append({"role":"forward" if forward else "reference" if i==0 else "holdout","start":utc(x),"end":utc(y),"complete":good,
          "equal_sleeve_stress_net_pct":round(statistics.fmean(z["net_pct"] for z in b.values()),6) if good else None,
          "equal_sleeve_hold_pct":round(statistics.fmean(z["hold_net_pct"] for z in b.values()),6) if good else None,
          "total_closed_trades":sum(z.get("closed_trades",0) for z in b.values())})
    report["aggregates"]=aggregates
    report["gate"]="PROSPECTIVE_PAPER_ONLY" if forward else gate(stress_blocks)
    Path(a.output).write_text(json.dumps(report,indent=2)+"\n")
    print("YARVIS_SLOW_TREND="+json.dumps(report,separators=(",",":")),flush=True)
if __name__=="__main__":main()
