"""Read-only Revolut X EEA three/four-leg opportunity scanner.
Top-of-book upper bounds only; sequential legs are not atomic, current quotes
are not fills, and no funds/credentials/order endpoints are used. XRP excluded.
"""
import argparse
import collections
from decimal import Decimal
import json
import time
import urllib.request
import urllib.error
D=Decimal
ROOT="https://revx.revolut.com/api/1.0/public/tickers?region=EEA"
STARTS=("EUR","USD","USDC")

def fetch():
    for i in range(3):
        try:
            with urllib.request.urlopen(ROOT,timeout=15) as f:r=json.load(f)
            if abs(int(time.time()*1000)-int(r["metadata"]["timestamp"]))>60_000:raise ValueError("stale snapshot")
            return r
        except urllib.error.HTTPError as e:
            if e.code!=429 or i==2:raise
            time.sleep(max(1.1,float(e.headers.get("Retry-After","1000"))/1000))

def graph(rows, fee=D(".0009"),buffer=D(0)):
    if not 0<=fee+buffer<1:raise ValueError("invalid costs")
    g=collections.defaultdict(list);seen=set()
    for x in rows:
        if x.get("region")!="EEA":continue
        try:
            a,b=x["symbol"].split("/");bid,ask=D(x["bid"]),D(x["ask"])
            if a==b or "XRP" in (a,b) or not bid.is_finite() or not ask.is_finite() or not 0<bid<ask or (a,b) in seen:continue
        except (KeyError,ValueError,ArithmeticError):continue
        seen.add((a,b));cost=(1-fee)*(1-buffer)
        g[a].append((b,bid*cost,x["symbol"],"SELL",bid))
        g[b].append((a,cost/ask,x["symbol"],"BUY",ask))
    return g,len(seen)

def scan(rows,fee=D(".0009"),buffer=D(0),max_legs=4):
    g,n=graph(rows,fee,buffer);out=[]
    for start in STARTS:
        def dfs(cur,used,path,rate):
            if len(path)>=max_legs:return
            for nxt,rr,sym,side,px in g[cur]:
                leg={"from":cur,"to":nxt,"symbol":sym,"side":side,"book_price":str(px)}
                if nxt==start and len(path)>=2:
                    out.append((rate*rr-1,start,path+[leg]))
                elif nxt not in used:
                    dfs(nxt,used|{nxt},path+[leg],rate*rr)
        dfs(start,{start},[],D(1))
    out.sort(key=lambda x:x[0],reverse=True)
    return {"market_pairs":n,"start_currency_cycles_including_rotations":len(out),
            "positive_before_depth":sum(x[0]>0 for x in out),"fee_each":str(fee),"buffer_each":str(buffer),
            "best":[{"indicative_net_pct":str(p*100),"start":s,"legs":l,
                     "status":"REQUIRES_DEPTH_SIZE_AND_TIME_VALIDATION" if p>0 else "NO_EDGE"} for p,s,l in out[:10]]}

def verify():
    def row(s,b,a):return {"region":"EEA","symbol":s,"bid":str(b),"ask":str(a)}
    rows=[row("AAA/EUR","9.99","10"),row("AAA/USD","12","12.01"),row("USD/EUR","0.9","0.91")]
    x=scan(rows)
    assert x["positive_before_depth"]>0
    assert D(x["best"][0]["indicative_net_pct"])>0
    assert scan(rows,buffer=D(".05"))["positive_before_depth"]==0
    assert graph(rows+[row("XRP/EUR","1","1.01")])[1]==3
    assert graph(rows+[rows[0]])[1]==3
    assert scan([row("AAA/EUR","10","10"),row("AAA/USD","12","12.01")])["market_pairs"]==1
    print("6 deterministic read-only arbitrage checks passed")
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--self-test",action="store_true");args=p.parse_args()
    if args.self_test:verify()
    else:
        snap=fetch();print(json.dumps({"read_only":True,"timestamp_ms":snap["metadata"]["timestamp"],
               "base":scan(snap["data"]),"stress":scan(snap["data"],buffer=D(".001"))},indent=2))
