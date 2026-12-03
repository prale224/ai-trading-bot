"""YARVIS seconds-level observation and forward PAPER study on public EEA books.
No credentials, private endpoints, real orders, borrowing, transfers or XRP.
One public GET per >=1.1 seconds; measured latency may be much slower.
Streaming snapshots are not executed trades. Fixed strategy, no fitting.
Requires the existing yarvis_forward_book.py beside this module.
"""
from __future__ import annotations
import argparse, collections, datetime as dt, json, math, statistics, time
import urllib.error, urllib.request
from decimal import Decimal as D
from pathlib import Path
from yarvis_forward_book import validate, buy, sell, mid, levels

PAIR = "ETH/EUR"  # GBP/USD conversion and XRP deliberately excluded
PAIRS = ("ETH/EUR", "BTC/EUR", "SOL/EUR")
VERSION = "second-book-v1"
FEE, STRESS, BUDGET = D(".0009"), D(".0005"), D("10")
TARGET, STOP = D(".002"), D(".006")
MIN_PERIOD = 1.10
MAX_FETCH_MS, MAX_AGE_MS, MAX_GAP_MS = 2000, 2000, 4000
MAX_HOLD_MS = 30000
MIN_IMBALANCE, MIN_MOVE = D(".65"), D(".0005")
MAX_SPREAD = D(".0010")
MAX_ERRORS = 5

def now_ms(): return int(time.time()*1000)

def fetch(path):
    # Never accept arbitrary URLs, credentials or a user-provided trading endpoint.
    req=urllib.request.Request("https://revx.revolut.com/api/"+path,
        headers={"Accept":"application/json","User-Agent":"YARVIS-PAPER-seconds/1"})
    start=time.monotonic()
    with urllib.request.urlopen(req,timeout=10) as res:
        raw=json.load(res)
    return raw, int((time.monotonic()-start)*1000)

def spread(s):
    bid,ask=D(s["bids"][0][0]),D(s["asks"][0][0])
    return (ask-bid)/mid(s)

def imbalance(s):
    # Quote-notional near-mid depth, not misleading distant giant orders.
    center=mid(s)
    b=sum(p*q for p,q in levels(s,"bids") if p >= center*D(".9995"))
    a=sum(p*q for p,q in levels(s,"asks") if p <= center*D("1.0005"))
    return b/(a+b) if a+b>0 else D(".5")

def fresh(s):
    return s["fetch_ms"] <= MAX_FETCH_MS and -1000 <= s["observed_ms"]-s["exchange_ms"] <= MAX_AGE_MS

def adjacent(a,b):
    return (0 < b["exchange_ms"]-a["exchange_ms"] <= MAX_GAP_MS
            and 0 < b["observed_ms"]-a["observed_ms"] <= MAX_GAP_MS)

def signal(history):
    if len(history)!=3 or any(not fresh(x) for x in history): return False
    if not all(adjacent(a,b) for a,b in zip(history,history[1:])): return False
    a,b,c=history
    return (spread(c)<=MAX_SPREAD and imbalance(b)>=MIN_IMBALANCE
            and imbalance(c)>=MIN_IMBALANCE and mid(c)/mid(a)-1>=MIN_MOVE)

class Paper:
    def __init__(self):
        self.history=collections.deque(maxlen=3);self.pending=None
        self.cash=BUDGET;self.qty=D(0);self.cost=D(0);self.entry_ms=None
        self.trades=[];self.signals=0;self.gate_rejections=0;self.gaps=0
        self.mark=None;self.last=None;self.pricing_failures=0

    def on(self,s):
        # No trade uses the snapshot on which its decision was generated.
        if self.last and not adjacent(self.last,s):
            self.gaps+=1; self.history.clear()
            if self.pending=="buy": self.pending=None
        self.last=s
        if not fresh(s):
            self.gate_rejections+=1;self.history.clear()
            if self.pending=="buy":self.pending=None
            if self.qty and s["observed_ms"]-self.entry_ms>=MAX_HOLD_MS:self.pending="sell"
            self.mark=None
            return
        try:
            if self.pending=="sell" and self.qty:
                proceeds=sell(s,self.qty,FEE,STRESS); self.cash+=proceeds
                pnl=proceeds-self.cost
                self.trades.append({"entry_ms":self.entry_ms,"exit_ms":s["observed_ms"],
                                    "return_pct":str(pnl/self.cost*100),"virtual_net_eur":str(pnl)})
                self.qty=D(0);self.pending=None;self.history.clear()
            elif self.pending=="buy" and not self.qty:
                self.pending=None
                if spread(s)<=MAX_SPREAD:
                    q,cost=buy(s,min(BUDGET,self.cash),FEE,STRESS)
                    liquidation=sell(s,q,FEE,STRESS)
                    # A friction-heavy trade should not open at all.
                    if (cost-liquidation)/cost<STOP and cost<=self.cash:
                        self.qty=q;self.cost=cost;self.cash-=cost;self.entry_ms=s["observed_ms"]
                    else:self.gate_rejections+=1
                else:self.gate_rejections+=1
            self.mark=self.cash
            if self.qty:
                liquidation=sell(s,self.qty,FEE,STRESS)
                self.mark+=liquidation
                ret=liquidation/self.cost-1
                if ret>=TARGET or ret<=-STOP or s["observed_ms"]-self.entry_ms>=MAX_HOLD_MS:
                    self.pending="sell"
            self.history.append(s)
            if not self.qty and self.pending is None and signal(list(self.history)):
                self.signals+=1;self.pending="buy"
        except (ArithmeticError,ValueError,KeyError,TypeError):
            self.pricing_failures+=1;self.mark=None
            if self.qty:self.pending="sell"
            else:self.pending=None

    def report(self):
        closed=sum((D(t["virtual_net_eur"]) for t in self.trades),D(0))
        return {"signals":self.signals,"closed_virtual_trades":len(self.trades),
                "virtual_closed_pnl_eur":str(closed),"virtual_open_qty":str(self.qty),
                "virtual_marked_pnl_eur":None if self.mark is None else str(self.mark-BUDGET),
                "latency_gate_rejections":self.gate_rejections,"gaps":self.gaps,
                "pricing_failures":self.pricing_failures,"trades":self.trades}

def summary(rows,errors,paper,elapsed,pair):
    lat=[s["fetch_ms"] for s in rows]; intervals=[b["observed_ms"]-a["observed_ms"] for a,b in zip(rows,rows[1:])]
    pct=lambda x: round(float(x)*100,5)
    costs=[]
    for s in rows:
        try:
            q,c=buy(s,BUDGET,FEE,STRESS);costs.append((c-sell(s,q,FEE,STRESS))/c)
        except (ValueError,ArithmeticError,KeyError):pass
    def p95(values):return sorted(values)[math.ceil(.95*len(values))-1] if values else None
    s=paper.report()
    # There is deliberately no LIVE_READY state; a single short study proves no edge.
    return {"version":VERSION,"paper_only":True,"pair":pair,"elapsed_seconds":round(elapsed,2),
      "observed_books":len(rows),"fresh_fast_books":sum(fresh(x) for x in rows),"errors":errors,
      "http_ms_median":statistics.median(lat) if lat else None,"http_ms_p95":p95(lat),
      "observed_gap_ms_median":statistics.median(intervals) if intervals else None,
      "observed_gap_ms_p95":p95(intervals),"spread_pct_median":pct(statistics.median([spread(r) for r in rows])) if rows else None,
      "stress_roundtrip_cost_pct_median":pct(statistics.median(costs)) if costs else None,
      "fast_telemetry_gate":len(rows)>=30 and not errors and all(fresh(x) for x in rows) and all(adjacent(a,b) for a,b in zip(rows,rows[1:])),
      "strategy_status":"UNQUALIFIED_SHORT_SAMPLE","real_trades":0, "actual_pnl_eur":None,
      **s}

def capture(pair,seconds):
    if pair not in PAIRS or not 30<=seconds<=300:raise ValueError("allowed EUR pairs and 30-300s only")
    config,_=fetch("1.0/public/configuration/pairs?region=EEA")
    cfg=config[pair]
    rows=[];errors=[];engine=Paper()
    start=time.monotonic();deadline=start+seconds;next_start=start
    while time.monotonic()<deadline:
        t=time.monotonic()
        if t<next_start:time.sleep(min(next_start-t,max(0,deadline-t)));continue
        next_start=t+MIN_PERIOD
        try:
            raw,elapsed=fetch("2.0/public/order-book/"+pair.replace("/","-")+"?limit=20&region=EEA")
            row=validate(raw,pair,cfg,now_ms(),elapsed)
            if rows and row["exchange_ms"]<=rows[-1]["exchange_ms"]:raise ValueError("duplicate or nonmonotonic timestamp")
            rows.append(row);engine.on(row)
            print("book",len(rows),"http_ms",elapsed,"spread_pct",round(float(spread(row))*100,5),
                  "fast",fresh(row),"signals",engine.signals,flush=True)
        except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as e:
            errors.append(type(e).__name__+": "+str(e)[:120]);engine.history.clear()
            if engine.pending=="buy":engine.pending=None
            if len(errors)>=MAX_ERRORS:break
            if isinstance(e,urllib.error.HTTPError) and e.code==429:
                try:wait=max(1.1,float(e.headers.get("Retry-After","1100"))/1000)
                except ValueError:wait=5
                next_start=max(next_start,time.monotonic()+wait)
            else: next_start=max(next_start,time.monotonic()+2)
    return {"summary":summary(rows,errors,engine,time.monotonic()-start,pair),"public_books":rows}

def selftest():
    def sample(t, price="100",bid_qty="100",ask_qty="10",lat=100,age=10):
        p=D(price)
        raw={"metadata":{"timestamp":t,"region":"EEA"},"data":{
          "bids":[{"price":str(p-D(".01")),"quantity":bid_qty}],
          "asks":[{"price":str(p+D(".01")),"quantity":ask_qty}]}}
        cfg={"status":"active","base_step":".0001","min_order_size":".0001","max_order_size":"10000","min_order_size_quote":"1"}
        return validate(raw,PAIR,cfg,t+age,lat)
    t=1800000000000
    a,b,c=[sample(t+i*1200,p) for i,p in enumerate(("100","100.03","100.06"))]
    assert signal([a,b,c]);assert not signal([a,b,sample(t+2400,"100.06",lat=3000)])
    assert not signal([a,b,sample(t+10000,"100.06")])
    assert not signal([a,b,sample(t+2400,"100.06",bid_qty="10",ask_qty="100")])
    x=Paper()
    for s in (a,b,c):x.on(s)
    assert not x.qty and x.pending=="buy"
    x.on(sample(t+3600,"100.07"));assert x.qty>0 and x.pending is None
    x.on(sample(t+4800,"101"));assert x.qty>0 and x.pending=="sell"
    x.on(sample(t+6000,"100.85"));assert x.qty==0 and len(x.trades)==1 and D(x.report()["virtual_closed_pnl_eur"])>0
    y=Paper()
    for s in (a,b,c):y.on(s)
    y.on(sample(t+20000,"101"));assert not y.qty and y.pending is None and y.gaps==1
    z=Paper();z.on(sample(t,lat=4000));assert z.gate_rejections==1 and z.mark is None
    assert summary([a,b,c],[],x,3,PAIR)["fast_telemetry_gate"] is False
    print("10 assertions passed; offline synthetic tests only",flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--selftest",action="store_true")
    p.add_argument("--pair",choices=PAIRS,default=PAIR);p.add_argument("--seconds",type=int,default=75)
    p.add_argument("--output",type=Path);args=p.parse_args()
    if args.selftest:selftest()
    else:
        if not args.output:p.error("--output required (new prospective tape)")
        if args.output.exists():p.error("refusing to overwrite")
        r=capture(args.pair,args.seconds)
        with args.output.open("x",encoding="utf-8") as f:json.dump(r,f,indent=2)
        print("YARVIS_SECOND_BOOK_SUMMARY="+json.dumps(r["summary"]),flush=True)
