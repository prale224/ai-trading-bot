"""Closed 5-minute candle pattern research and forward quote outcomes. No orders."""
import math
from statistics import median

INTERVAL=300000
FEE=.0009
SLIPPAGE=.0005
HORIZONS=(5,10)
NOTIONAL=100.0

def detect(rows):
    # All rows must be real, closed, contiguous OHLC bars from the exchange.
    if len(rows)<12: return []
    bars=[]
    try:
        for r in rows:
            o,h,l,c=(float(r[k]) for k in ("open","high","low","close"))
            if not all(math.isfinite(x) and x>0 for x in (o,h,l,c)) or not l<=min(o,c)<=max(o,c)<=h: return []
            bars.append((int(r["start"]),o,h,l,c))
    except (ValueError,TypeError,KeyError,OverflowError): return []
    if any(b[0]-a[0]!=INTERVAL for a,b in zip(bars,bars[1:])): return []
    _,o,h,l,c=bars[-1]
    span=h-l
    if span<=0:return []
    body=abs(c-o); upper=h-max(c,o); lower=min(c,o)-l
    prev=bars[-2]; prior=bars[-9:-1]
    support=min(b[3] for b in prior); resistance=max(b[2] for b in prior)
    tolerance=max(c*.001,median(b[2]-b[3] for b in prior)*.2)
    trend=prior[-1][4]/prior[0][4]-1
    found=[]
    def add(name,direction): found.append({"pattern":name,"direction":direction})
    if body<=span*.15 and lower>=span*.65 and upper<=span*.15: add("dragonfly_doji","BULLISH" if trend<-.003 else "NEUTRAL")
    elif body<=span*.15 and upper>=span*.65 and lower<=span*.15: add("gravestone_doji","BEARISH" if trend>.003 else "NEUTRAL")
    elif body<=span*.3 and upper>=span*.25 and lower>=span*.25: add("spinning_top","NEUTRAL")
    if l<support-tolerance and c>support+tolerance and c>o: add("bullish_fakeout","BULLISH")
    if h>resistance+tolerance and c<resistance-tolerance and c<o: add("bearish_fakeout","BEARISH")
    if prev[4]<prev[1] and c>o and o<=prev[4] and c>=prev[1]: add("bullish_engulfing","BULLISH")
    if prev[4]>prev[1] and c<o and o>=prev[4] and c<=prev[1]: add("bearish_engulfing","BEARISH")
    first=bars[-5]; middle=bars[-4:-1]
    if first[4]>first[1] and all(x[4]<x[1] and first[3]<=x[3]<=x[2]<=first[2] for x in middle) and c>o and c>first[2]:
        add("rising_three_methods","BULLISH")
    if first[4]<first[1] and all(x[4]>x[1] and first[3]<=x[3]<=x[2]<=first[2] for x in middle) and c<o and c<first[3]:
        add("falling_three_methods","BEARISH")
    if body>=span*.7 and span>=2*median(b[2]-b[3] for b in prior):
        if c>o and c>resistance+tolerance: add("bullish_impulse_breakout","BULLISH")
        if c<o and c<support-tolerance: add("bearish_impulse_breakout","BEARISH")
    # Confirmed local pivots: the last candle is reserved for confirmation.
    highs=[]; lows=[]
    for i in range(1,len(bars)-2):
        a,b,d=bars[i-1:i+2]
        if b[2]>a[2] and b[2]>d[2]: highs.append((i,b[2]))
        if b[3]<a[3] and b[3]<d[3]: lows.append((i,b[3]))
    for pivots,other,top in ((highs,lows,True),(lows,highs,False)):
        for count in (3,2):
            ps=pivots[-count:]
            if len(ps)!=count or any(b[0]-a[0]<2 for a,b in zip(ps,ps[1:])): continue
            prices=[p for _,p in ps]
            if max(prices)-min(prices)>2*tolerance: continue
            inside=[p for i,p in other if ps[0][0]<i<ps[-1][0]]
            if len(inside)<count-1: continue
            neck=min(inside) if top else max(inside)
            if (top and min(prices)-neck<3*tolerance) or (not top and neck-max(prices)<3*tolerance):continue
            if (top and prev[4]>=neck and c<neck-tolerance) or (not top and prev[4]<=neck and c>neck+tolerance):
                add(("triple_" if count==3 else "double_")+("top" if top else "bottom"),"BEARISH" if top else "BULLISH")
                break
    return found

def valid(r):
    try:return math.isfinite(r["bid"]) and math.isfinite(r["ask"]) and 0<r["bid"]<=r["ask"]
    except (TypeError,KeyError):return False

def advance(state,stamp,now,checks,regime):
    p=state.setdefault("patterns",{"last_stamp":0,"seen":{},"events":[],"stats":{}})
    if stamp<=p["last_stamp"]:return
    gap=bool(p["last_stamp"] and stamp-p["last_stamp"]>150000)
    p["last_stamp"]=stamp
    for e in p["events"]:
        if e.get("done"):continue
        r=now.get(e["symbol"])
        if gap or not valid(r):
            e["done"]=True;e["status"]="GAP";continue
        if not e.get("entry_ms"):
            if stamp-e["signal_ms"]>150000:
                e["done"]=True;e["status"]="GAP";continue
            e["entry_ms"]=stamp;e["entry_ask"]=r["ask"]
            continue
        age=stamp-e["entry_ms"]
        for minutes in HORIZONS:
            key=str(minutes)
            if key in e["outcomes"] or age<minutes*60000:continue
            if age>minutes*60000+90000:
                e["done"]=True;e["status"]="GAP";break
            net=r["bid"]*(1-FEE-SLIPPAGE)/(e["entry_ask"]*(1+FEE+SLIPPAGE))-1
            e["outcomes"][key]={"net_long_pct":round(net*100,4),"virtual_eur_on_100":round(net*NOTIONAL,4)}
            if e["direction"]=="BULLISH":
                k=e["pattern"]+":"+key
                s=p["stats"].setdefault(k,{"observations":0,"positive":0,"net_pct_sum":0.0,"target_2eur_hits":0})
                s["observations"]+=1;s["positive"]+=int(net>0);s["net_pct_sum"]+=net*100;s["target_2eur_hits"]+=int(net*NOTIONAL>=2)
        if len(e["outcomes"])==len(HORIZONS):e["done"]=True;e["status"]="COMPLETE"
    for symbol,proof in checks.items():
        if symbol.split("-")[0] in {"XRP","XPR"} or not valid(now.get(symbol)):continue
        candle=proof.get("pattern_candle_ms")
        if type(candle) is not int or candle+INTERVAL>stamp or stamp-candle>2*INTERVAL:continue
        if p["seen"].get(symbol,0)>=candle:continue
        p["seen"][symbol]=candle
        for item in proof.get("patterns",[]):
            p["events"].append(dict(item,symbol=symbol,candle_ms=candle,signal_ms=stamp,regime=regime,volume_ratio=proof.get("volume_ratio"),book_confirmed=bool(proof.get("ok")),outcomes={},done=False,status="OBSERVING"))
    p["events"]=p["events"][-300:]

def report(state):
    p=state.get("patterns",{})
    return {"mode":"RESEARCH_ONLY","interval_minutes":5,"outcome_minutes":[5,10],"virtual_notional_eur":NOTIONAL,
        "as_of_ms":p.get("last_stamp"),"bullish_statistics":p.get("stats",{}),"recent":p.get("events",[])[-30:],
        "note":"Real closed 5-minute candles for checked pairs only; heuristic pattern labels, not guaranteed signals. Next minute ask entry and bid exit with assumed fees/slippage. EUR-equivalent hypothetical return on 100 units, no currency conversion or actual fills. Bearish/neutral events measure hypothetical long outcome, not short profits. Overlapping signals are not independent."}

def self_test():
    rows=[dict(start=i*INTERVAL,open=100,high=101,low=99,close=100) for i in range(12)]
    rows[-1].update(open=100,close=100,high=100.1,low=97)
    assert any(x["pattern"]=="dragonfly_doji" for x in detect(rows))
    rows[-1]["start"]+=INTERVAL
    assert not detect(rows)
    state={}; symbol="ABC-EUR"; stamp=6000000; now={symbol:{"bid":99.9,"ask":100.1}}
    proof={symbol:{"pattern_candle_ms":stamp-INTERVAL,"patterns":[{"pattern":"test","direction":"BULLISH"}]}}
    advance(state,stamp,now,proof,"RANGE")
    assert len(state["patterns"]["events"])==1
    for i in range(1,12):
        advance(state,stamp+i*60000,{symbol:{"bid":103,"ask":103.1}},proof,"RANGE")
    assert len(state["patterns"]["events"])==1 and state["patterns"]["events"][0]["done"]
    assert state["patterns"]["stats"]["test:5"]["observations"]==1
