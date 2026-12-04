"""Pre-registered trend/pullback/reclaim research; SPOT PAPER ONLY.
All signals use completed bars; theoretical next-open executions are not fills.
Fixed 4 x 14-day blocks (first two discovery, last two holdout), no fitting.
No account credentials, short, leverage, orders, or transfers.
"""
import argparse, datetime as dt, hashlib, json, math, statistics, time
import urllib.request, urllib.parse, urllib.error
from decimal import Decimal, ROUND_FLOOR
from pathlib import Path

H=3600000; BLOCK=336*H; WARM=168
END=int(dt.datetime(2026,12,4,0,tzinfo=dt.timezone.utc).timestamp()*1000)
START=END-4*BLOCK
PAIRS=("BTC/EUR","ETH/EUR","SOL/EUR","PEPE/EUR")
CAPITAL=10.; COSTS=(.0019,.0030)
VERSION="trend-pullback-reclaim-v1"

def utc(t):return dt.datetime.fromtimestamp(t/1000,dt.timezone.utc).isoformat()
def digest(obj):return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":")).encode()).hexdigest()
def get(path):
    url="https://revx.revolut.com/api/"+path
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={"Accept":"application/json","User-Agent":"YARVIS-PAPER-trend-pullback/1"}),timeout=18) as r:
                result=json.load(r)
            time.sleep(1.15)
            return result
        except urllib.error.HTTPError as e:
            if e.code!=429 or attempt==2:raise
            try:delay=float(e.headers.get("Retry-After","3000"))/1000
            except ValueError:delay=3
            if delay>30:raise
            time.sleep(max(delay,1.2))

def page(pair,a,b,interval):
    if pair not in PAIRS:raise ValueError("excluded symbol")
    q=urllib.parse.urlencode({"interval":interval,"since":a,"until":b-1,"region":"EEA"})
    d=get("1.0/public/candles/"+pair.replace("/","-")+"?"+q)
    if d["metadata"]["region"]!="EEA" or int(d["metadata"]["timestamp"])<b:raise ValueError("wrong region or unfinished window")
    return d["data"]

def insert(rows,x,a,b,period=H):
    t=int(x["start"])
    if not a<=t<b:return
    o,h,l,c,v=map(float,(x["open"],x["high"],x["low"],x["close"],x["volume"]))
    if t%period or not all(map(math.isfinite,(o,h,l,c,v))) or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:raise ValueError("bad candle")
    bar=(t,o,h,l,c,v)
    if t in rows and rows[t]!=bar:raise ValueError("conflicting candle")
    rows[t]=bar

def fetch_bars(pair):
    a=START-WARM*H;rows={};recovered=0
    for t in range(a,END,400*H):
        b=min(t+400*H,END)
        for x in page(pair,t,b,60):insert(rows,x,t,b)
    missing=[t for t in range(a,END,H) if t not in rows]
    # Never interpolate. Recover isolated missing bars only through actual data.
    if len(missing)<=8:
        for t in missing:
            for x in page(pair,t-H,t+2*H,60):insert(rows,x,t,t+H)
            if t in rows:recovered+=1;continue
            sub={}
            for x in page(pair,t,t+H,15):insert(sub,x,t,t+H,H//4)
            if set(sub)==set(range(t,t+H,H//4)):
                k=[sub[x] for x in sorted(sub)]
                rows[t]=(t,k[0][1],max(x[2] for x in k),min(x[3] for x in k),k[-1][4],sum(x[5] for x in k))
                recovered+=1
    return rows,recovered

def signal(prior):
    if len(prior)!=WARM:raise ValueError("warmup")
    c=[r[4] for r in prior]
    # Trend plus dip from trailing day, then closes above prior bar's high.
    trend=statistics.fmean(c[-72:])>statistics.fmean(c) and c[-1]>statistics.fmean(c)
    dip=c[-2]/max(c[-26:-2])-1
    reclaim=c[-1]>prior[-2][2] and prior[-2][5]>0 and prior[-1][5]>0
    return trend and -.04<=dip<=-.01 and reclaim

def cfg_for(raw,pair):
    c=raw[pair]
    if c["status"]!="active" or c["base"]+"/"+c["quote"]!=pair:raise ValueError("inactive/mismatched configuration")
    step,minimum,maximum,quote=(float(c[k]) for k in ("base_step","min_order_size","max_order_size","min_order_size_quote"))
    if not all(math.isfinite(x) and x>0 for x in (step,minimum,maximum,quote)) or minimum>maximum:raise ValueError("invalid size")
    return step,minimum,maximum,quote

def lot(x,step):
    d=Decimal(str(step))
    return float((Decimal(str(x))/d).to_integral_value(rounding=ROUND_FLOOR)*d)

def score(rows,a,b,cfg,cost):
    required=list(range(a-WARM*H,b,H));missing=[t for t in required if t not in rows]
    if missing:return {"status":"INCOMPLETE","missing":len(missing),"first_missing":utc(missing[0])}
    step,minimum,maximum,minquote=cfg
    cash=CAPITAL;qty=0.;entry=0.;start=0;spent=0.;peak=CAPITAL;dd=0.;pnl=[];cost_drag=0.;blocked=0;unpriced=0
    why_count={}
    def close(price,reason):
        nonlocal cash,qty,cost_drag
        gross=qty*price
        if gross<minquote:raise ValueError("exit below current minimum quote")
        proceeds=gross*(1-cost);cash+=proceeds;cost_drag+=gross*cost;pnl.append(proceeds-spent)
        why_count[reason]=why_count.get(reason,0)+1
        qty=0.
    for t in range(a,b,H):
        r=rows[t];_,o,high,low,c,v=r
        prior=[rows[k] for k in range(t-WARM*H,t,H)]
        if qty:
            prev=prior[-1][4];reason=""
            if prev/entry-1<=-.01:reason="stop_signal"
            elif prev/entry-1>=.03:reason="target_signal"
            elif t-start>=24*H:reason="time"
            elif prev<statistics.fmean(x[4] for x in prior):reason="trend_lost"
            if reason:
                if v<=0:unpriced+=1
                else:close(o,reason)
        elif signal(prior):
            if v<=0:unpriced+=1
            else:
                buy=o*(1+cost);q=lot(min(cash/buy,maximum),step)
                if q>=minimum and q*o>=minquote and q*buy<=cash+1e-9:
                    qty=q;spent=q*buy;cost_drag+=q*o*cost;cash-=spent;entry=o;start=t
                else:blocked+=1
        # Conservative low-price liquidation mark, not an executable intrabar stop.
        # At the opening of a new trade the high may come before the low, so only
        # update peak from the already elapsed close; don't assert an intrabar path.
        if qty:dd=max(dd,1-(cash+qty*low*(1-cost))/peak)
        value=cash+qty*c*(1-cost);peak=max(peak,value);dd=max(dd,1-value/peak)
    if qty:
        if rows[b-H][5]<=0:unpriced+=1
        close(rows[b-H][4],"period_end")
    initial=rows[a][1];last=rows[b-H][4]
    holdq=lot(min(CAPITAL/(initial*(1+cost)),maximum),step)
    hold=CAPITAL-holdq*initial*(1+cost)+holdq*last*(1-cost)
    return {"status":"COMPLETE" if not unpriced else "UNPRICED_BLOCKED","net_pct":round((cash/CAPITAL-1)*100,6),
        "closed_trades":len(pnl),"wins":sum(v>0 for v in pnl),"max_adverse_drawdown_pct":round(dd*100,6),
        "modeled_cost_quote":round(cost_drag,6),"hold_net_pct":round((hold/CAPITAL-1)*100,6),
        "cash_benchmark_pct":0,"unpriced_attempts":unpriced,"size_rejections":blocked,"exit_reasons":why_count}

def classify(blocks):
    if any(x[k]["status"]!="COMPLETE" for x in blocks for k in ("base","stress")):return "INCOMPLETE_BLOCKED"
    s=[x["stress"] for x in blocks]
    if any(x["net_pct"]<=0 for x in s[2:]):return "REJECT_HOLDOUT"
    if sum(x["closed_trades"] for x in s[2:])<10:return "INSUFFICIENT_HOLDOUT_TRADES"
    if max(x["max_adverse_drawdown_pct"] for x in s)>8:return "REJECT_DRAWDOWN"
    if any(x["net_pct"]<=0 for x in s[:2]):return "INCONSISTENT_DISCOVERY"
    return "HISTORICAL_CANDIDATE_ONLY"

def selftest():
    a=START
    flat=[(t,100,100,100,100,10) for t in range(a-WARM*H,a,H)]
    assert not signal(flat)
    trend=[(t,90+i*.12,90+i*.12,90+i*.12,90+i*.12,10) for i,t in enumerate(range(a-WARM*H,a,H))]
    t=trend[-2][0];trend[-2]=(t,107,107,107,107,10)
    t=trend[-1][0];trend[-1]=(t,108,108,108,108,10)
    assert signal(trend)
    # The same price action on untraded midpoint bars cannot qualify.
    bad=list(trend);bad[-1]=(*bad[-1][:5],0);assert not signal(bad)
    data={r[0]:r for r in flat};data[a]=(a,100,100,100,100,1)
    c=(.0001,.0001,1000,.01)
    assert score(data,a,a+H,c,.003)["net_pct"]==0
    del data[a];assert score(data,a,a+H,c,.003)["status"]=="INCOMPLETE"
    data={r[0]:r for r in trend};data[a]=(a,108,109,108,109,10)
    x=score(data,a,a+H,c,.0019);y=score(data,a,a+H,c,.003)
    assert x["closed_trades"]==1 and x["net_pct"]>y["net_pct"]
    assert lot(.0059,.001)==.005
    print("7 synthetic PAPER assertions passed",flush=True)

def main():
    p=argparse.ArgumentParser();p.add_argument("--self-test",action="store_true");p.add_argument("--output");a=p.parse_args()
    if a.self_test:return selftest()
    if not a.output:p.error("--output required")
    out={"version":VERSION,"paper_only":True,"actual_orders":0,"actual_pnl_eur":None,
        "spec":{"pairs":PAIRS,"virtual_eur_per_pair":CAPITAL,"warmup_hours":WARM,"train_blocks":2,"holdout_blocks":2,
        "start":utc(START),"end":utc(END),"block_days":14,"cost_per_side":COSTS,
        "trend":"SMA72>SMA168 and prior close>SMA168","dip_range_pct":[-4,-1],"reclaim":"close above preceding bar high, both bars traded","exit":"previous close -1% or +3%, 24h or trend lost, next-open; final bar liquidation mark"},
        "limitations":["Historical OHLC opens are hypothetical, not executable quotes; current pair sizes only; historical spread/depth unknown.","All-in cost assumptions, not actual verified account fees. No actual assets, orders, or leverage.","No tuning, last two separate blocks are historical holdout, not future proof."],"results":{}}
    raw=get("1.0/public/configuration/pairs?region=EEA")
    for pair in PAIRS:
        try:
            cfg=cfg_for(raw,pair);rows,recovered=fetch_bars(pair)
            blocks=[{"role":"discovery" if i<2 else "holdout","start":utc(t),"end":utc(t+BLOCK),
               "base":score(rows,t,t+BLOCK,cfg,COSTS[0]),"stress":score(rows,t,t+BLOCK,cfg,COSTS[1])}
               for i,t in enumerate(range(START,END,BLOCK))]
            result={"bars":len(rows),"bars_sha256":digest(sorted(rows.values())),"recovered":recovered,"blocks":blocks,"status":classify(blocks)}
        except Exception as ex:result={"status":"INCOMPLETE_BLOCKED","error":type(ex).__name__+": "+str(ex)[:120]}
        out["results"][pair]=result
        print(pair,json.dumps(result,separators=(",",":")),flush=True)
        Path(a.output).write_text(json.dumps(out,indent=2)+"\n")
    print("YARVIS_TREND_PULLBACK="+json.dumps(out,separators=(",",":")),flush=True)

if __name__=="__main__":main()
