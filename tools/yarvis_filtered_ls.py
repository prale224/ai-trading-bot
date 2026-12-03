"""Isolated PAPER-only trend-band research. No authenticated API or orders.
Usage: python tools/yarvis_filtered_ls.py --start 2026-12-03T08:00:00Z --end 2026-12-17T08:00:00Z
Dates are UTC hour boundaries; output is quote currency (USD is not EUR).
"""
import argparse
import datetime as dt
import json
import math
import statistics
import time
import urllib.error
import urllib.request

HOUR = 3_600_000
PAIRS = ("BTC-EUR", "PEPE-EUR", "MON-USD", "RARE-USD")
PARAMS = {"fast_LS": (6, 24, True), "slow_LS": (24, 72, True),
          "fast_LC": (6, 24, False), "slow_LC": (24, 72, False)}
ENTRY, EXIT = .005, .0015

def timestamp(s):
    x = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if x.tzinfo is None or x.minute or x.second or x.microsecond:
        raise ValueError("Timestamp must include timezone and align to an hour")
    return int(x.timestamp()*1000)

def fetch(pair, start, end):
    if pair not in PAIRS:
        raise ValueError("pair not allowed")
    rows = {}
    for a in range(start, end, 744*HOUR):
        b = min(a+744*HOUR, end)
        url = (f"https://revx.revolut.com/api/1.0/public/candles/{pair}"
               f"?interval=60&since={a}&until={b-1}&region=EEA")
        for attempt in range(3):
            try:
                with urllib.request.urlopen(url, timeout=15) as response:
                    data = json.load(response)["data"]
                for r in data:
                    t = int(r["start"])
                    if a <= t < b:
                        if t in rows:
                            raise ValueError("duplicate candle timestamp")
                        p,c = float(r["open"]),float(r["close"])
                        if not all(math.isfinite(i) and i>0 for i in (p,c)):
                            raise ValueError("invalid price")
                        rows[t]=(t,p,c)
                break
            except urllib.error.HTTPError as e:
                if e.code != 429 or attempt==2: raise
                time.sleep(max(1.1,float(e.headers.get("Retry-After","1000"))/1000))
        time.sleep(1.1)
    if set(rows)!=set(range(start,end,HOUR)):
        raise ValueError("missing or off-grid candles; do not interpolate")
    return [rows[t] for t in range(start,end,HOUR)]

def simulate(rows,start,end,fast,slow,ls,fee=.0019,carry=.0001,close_end=True):
    equity=100.; position=0; qty=0.; peak=100.; dd=0.; last=None
    n=0; winners=0; entry_equity=100.; exposure=0; short_hours=0
    def track():
        nonlocal peak,dd
        peak=max(peak,equity); dd=max(dd,(peak-equity)/peak)
    for i,(t,p,c) in enumerate(rows):
        if not start<=t<end: continue
        if i<slow: raise ValueError("insufficient warmup")
        if last is not None: equity+=position*qty*(p-last)
        if equity<=0: raise ValueError("simulated collateral exhausted")
        f=statistics.mean(x[2] for x in rows[i-fast:i])
        s=statistics.mean(x[2] for x in rows[i-slow:i])
        gap=f/s-1
        if gap>=ENTRY: target=1
        elif ls and gap<=-ENTRY: target=-1
        elif position==1 and gap>EXIT: target=1
        elif position==-1 and gap<-EXIT: target=-1
        else: target=0
        if target!=position:
            if position:
                equity-=qty*p*fee;n+=1;winners+=equity>entry_equity;track()
            position=target;qty=0.
            if position:
                entry_equity=equity;qty=equity/(p*(1+fee));equity-=qty*p*fee;track()
        equity+=position*qty*(c-p)
        if ls and position:equity-=qty*c*carry/8
        exposure+=bool(position);short_hours+=position==-1;track();last=c
    if last is None: raise ValueError("no completed candles")
    if position and close_end:
        equity-=qty*last*fee;n+=1;winners+=equity>entry_equity
        position=0;qty=0.;track()
    return {"paper_net_pct":round(equity-100,3),
            "paper_if_closed_pct":round(equity-(qty*last*fee if position else 0)-100,3),
            "max_marked_drawdown_pct":round(dd*100,3),"closed_trades":n,"wins":winners,
            "exposure_hours":exposure,"short_hours":short_hours,"position":position}

def verify():
    t=100*HOUR
    flat=[(i*HOUR,100.,100.) for i in range(110)]
    assert simulate(flat,t,t+10*HOUR,24,72,True)["paper_net_pct"]==0
    up=[(i*HOUR,100.+i,101.+i) for i in range(110)]
    down=[(i*HOUR,300.-i,299.-i) for i in range(110)]
    assert simulate(up,t,t+10*HOUR,24,72,True)["paper_net_pct"]>0
    assert simulate(down,t,t+10*HOUR,24,72,True)["paper_net_pct"]>0
    assert simulate(down,t,t+10*HOUR,24,72,False)["paper_net_pct"]==0
    assert simulate(down,t,t+10*HOUR,24,72,True,.003,.0003)["paper_net_pct"]<simulate(down,t,t+10*HOUR,24,72,True)["paper_net_pct"]
    print("5 deterministic PAPER checks passed")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start");p.add_argument("--end");p.add_argument("--self-test",action="store_true")
    args=p.parse_args()
    if args.self_test:verify();return
    if not args.start or not args.end:p.error("--start and --end required")
    start,planned=timestamp(args.start),timestamp(args.end)
    end=min(planned,int(time.time()//3600)*HOUR)
    if end<=start:p.error("no completed hours in the cohort")
    result={"paper_only":True,"start_ms":start,"end_ms":end,"planned_end_ms":planned,"pairs":{}}
    for pair in PAIRS:
        try:
            rows=fetch(pair,start-72*HOUR,end)
            result["pairs"][pair]={k:{"base":simulate(rows,start,end,*v,close_end=end==planned),
                                      "stress":simulate(rows,start,end,*v,.003,.0003,close_end=end==planned)}
                                    for k,v in PARAMS.items()}
        except (ValueError,KeyError,OSError) as exc:
            result["pairs"][pair]={"unavailable":str(exc)}
    print(json.dumps(result,indent=2))
if __name__=="__main__":main()
