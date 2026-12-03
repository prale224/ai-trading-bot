"""Public-only CCXT and TA-Lib research. Never place orders or read accounts.
Install pinned requirements in an isolated research environment.
MON-USDT-SWAP is an OKX public benchmark, not proof of account eligibility.
"""
import argparse
import datetime as dt
import json
import math
import time
import statistics
import ccxt
import numpy as np
import talib

HOUR = 3_600_000
SYMBOL = "MON/USDT:USDT"
ALLOWED = ("MON/USD","RARE/USD","PEPE/EUR")
def exchange(name):
    if name=="revolutx":
        x=ccxt.revolutx({"enableRateLimit":True,"timeout":15000,"options":{"region":"EEA"}})
    elif name=="okx":
        x=ccxt.okx({"enableRateLimit":True,"timeout":15000,"options":{"defaultType":"swap"}})
    else:raise ValueError("unsupported research venue")
    # Reuse approved environment proxy and CA configuration, never disable TLS.
    x.session.trust_env=True
    return x
def stamp(s):
    x=dt.datetime.fromisoformat(s.replace("Z","+00:00"))
    if x.tzinfo is None or x.minute or x.second or x.microsecond:raise ValueError("require timezone and an hour boundary")
    return int(x.timestamp()*1000)
def check_candles(rows,start,end):
    seen={}
    for r in rows:
        t=int(r[0])
        if not start<=t<end:continue
        if t in seen:raise ValueError("duplicate candle")
        o,h,l,c=map(float,r[1:5])
        if not all(math.isfinite(v) and v>0 for v in (o,h,l,c)) or not l<=min(o,c)<=max(o,c)<=h:raise ValueError("invalid OHLC")
        seen[t]=r
    if set(seen)!=set(range(start,end,HOUR)):raise ValueError("missing/off-grid candle: do not interpolate")
    return [seen[t] for t in range(start,end,HOUR)]
def spot_check():
    e=exchange("revolutx");m=e.load_markets()
    t=e.fetch_tickers(list(ALLOWED))
    for s in ALLOWED:
        if not m[s]["spot"] or not 0<t[s]["bid"]<t[s]["ask"]:raise ValueError("invalid market/quote")
        if abs(e.milliseconds()-t[s]["timestamp"])>60000:raise ValueError("stale ticker")
    end=int(time.time()//3600)*HOUR
    c=check_candles(e.fetch_ohlcv("MON/USD","1h",since=end-30*HOUR,limit=30,params={"until":end-1}),end-30*HOUR,end)
    b=e.fetch_order_book("MON/USD",10)
    if not 0<b["bids"][0][0]<b["asks"][0][0]:raise ValueError("invalid book")
    return {"library":ccxt.__version__,"markets":len(m),"spot_only":True,"approved_public_symbols":{s:{"bid":t[s]["bid"],"ask":t[s]["ask"],"timestamp":t[s]["timestamp"]} for s in ALLOWED},"closed_candles":len(c),"book_bid":b["bids"][0],"book_ask":b["asks"][0]}
def get_perp(start,end):
    e=exchange("okx");m=e.load_markets()[SYMBOL]
    if not m["swap"] or not m["active"] or not m["linear"]:raise ValueError("contract unavailable or non-linear")
    all_rows=[]
    for a in range(start-72*HOUR,end,200*HOUR):
        b=min(end,a+200*HOUR)
        all_rows.extend(r for r in e.fetch_ohlcv(SYMBOL,"1h",since=a,limit=(b-a)//HOUR,params={"until":b,"type":"HistoryCandles"}) if a<=r[0]<b)
    rows=check_candles(all_rows,start-72*HOUR,end)
    rates={};until=end
    for _ in range(16):
        page=e.fetch_funding_rate_history(SYMBOL,since=start-8*HOUR,limit=100,params={"until":until})
        valid=[x for x in page if x["timestamp"]<until and x["fundingRate"] is not None]
        if not valid:break
        for x in valid:rates[x["timestamp"]]=float(x["fundingRate"])
        oldest=min(x["timestamp"] for x in valid)
        if oldest<=start:break
        if oldest>=until:raise ValueError("non-progress funding page")
        until=oldest
    ts=sorted(rates)
    if not ts or ts[0]>start or ts[-1]<end-8*HOUR or any(b-a>8*HOUR for a,b in zip(ts,ts[1:])) or any(t%HOUR for t in ts):raise ValueError("incomplete or off-hour funding data")
    return rows,rates,{"symbol":m["symbol"],"contract_size":m["contractSize"],"funding_records":len(rates)}
def signal_arrays(rows):
    c=np.array([r[4] for r in rows],dtype="float64")
    a,b=talib.SMA(c,24),talib.SMA(c,72)
    # Cross-check independent computation to avoid silent indicator drift.
    for i in range(71,len(c)):
        if not math.isclose(a[i],statistics.mean(c[i-23:i+1]),rel_tol=1e-10) or not math.isclose(b[i],statistics.mean(c[i-71:i+1]),rel_tol=1e-10):raise ValueError("SMA mismatch")
    return a,b
def simulate(rows,rates,start,end,fee=.0019,ls=True,close_end=True):
    fast,slow=signal_arrays(rows);eq=100.;pos=0;q=0.;peak=100.;dd=0.;last=None;fund=0.;n=0;wins=0;entry=100.;longpnl=0.;shortpnl=0.
    def track():
        nonlocal peak,dd
        peak=max(peak,eq);dd=max(dd,(peak-eq)/peak)
    def close(p):
        nonlocal eq,n,wins,longpnl,shortpnl
        eq-=q*p*fee;pl=eq-entry;n+=1;wins+=pl>0
        if pos==1:longpnl+=pl
        else:shortpnl+=pl
        track()
    for i,x in enumerate(rows):
        t,o,h,l,c,_=x
        if not start<=t<end:continue
        if i<72:raise ValueError("insufficient warmup")
        if last is not None:eq+=pos*q*(o-last)
        # Existing exposure pays/receives finalized funding, using trade open as mark proxy.
        if pos and t in rates:
            p=-pos*q*o*rates[t];eq+=p;fund+=p
        g=fast[i-1]/slow[i-1]-1
        if g>=.005:target=1
        elif ls and g<=-.005:target=-1
        elif pos==1 and g>.0015:target=1
        elif pos==-1 and g<-.0015:target=-1
        else:target=0
        if target!=pos:
            if pos:close(o)
            pos=target;q=0.
            if pos:
                if eq<=0:raise ValueError("simulated equity exhausted")
                entry=eq;q=eq/(o*(1+fee));eq-=q*o*fee;track()
        eq+=pos*q*(c-o);track();last=c
    if last is None:raise ValueError("no completed hours")
    if pos and close_end:close(last);q=0.;pos=0
    return {"net_pct":round(eq-100,3),"net_if_closed_pct":round(eq-q*last*fee-100,3),"funding_pnl":round(fund,3),"marked_dd_pct":round(dd*100,3),"closed_trades":n,"wins":wins,"long_closed_pnl":round(longpnl,3),"short_closed_pnl":round(shortpnl,3),"position":pos}
def verify():
    t=100*HOUR
    flat=[(i*HOUR,100.,100.,100.,100.,1.) for i in range(110)]
    assert simulate(flat,{},t,t+10*HOUR)["net_pct"]==0
    up=[(i*HOUR,100.+i,101.+i,100.+i,101.+i,1.) for i in range(110)]
    down=[(i*HOUR,300.-i,300.-i,299.-i,299.-i,1.) for i in range(110)]
    assert simulate(up,{},t,t+10*HOUR)["net_pct"]>0
    assert simulate(down,{},t,t+10*HOUR)["net_pct"]>0
    assert simulate(down,{},t,t+10*HOUR,ls=False)["net_pct"]==0
    assert simulate(down,{t+HOUR:-.01},t,t+10*HOUR)["net_pct"]<simulate(down,{},t,t+10*HOUR)["net_pct"]
    try:check_candles(flat[1:],0,110*HOUR)
    except ValueError:pass
    else:raise AssertionError("accepted missing candle")
    print("6 deterministic checks passed; CCXT",ccxt.__version__,"TA-Lib",talib.__version__)
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--self-test",action="store_true");p.add_argument("--spot-check",action="store_true");p.add_argument("--start");p.add_argument("--end");a=p.parse_args()
    if a.self_test:verify();return
    if a.spot_check:print(json.dumps(spot_check(),indent=2));return
    if not a.start or not a.end:p.error("--start and --end required")
    start,planned=stamp(a.start),stamp(a.end);end=min(planned,int(time.time()//3600)*HOUR)
    if end<=start:p.error("no completed hours")
    rows,rates,market=get_perp(start,end)
    print(json.dumps({"paper_only":True,"market":market,"start_ms":start,"end_ms":end,"planned_end_ms":planned,"funding_value":"finalized rate, trade open proxy for mark","LS":simulate(rows,rates,start,end,close_end=end==planned),"stress":simulate(rows,rates,start,end,.003,close_end=end==planned),"LC":simulate(rows,rates,start,end,ls=False,close_end=end==planned)},indent=2))
if __name__=="__main__":main()
