"""Read-only cross-venue spot quote comparison. No accounts or transfers.
Indicative simultaneous buy/sell requires prefunded balances on both venues.
Transfer, FX, depth, minimum sizes, rebalancing, latency and actual fees are
not verified; any positive quote edge is only a research candidate.
"""
import argparse,concurrent.futures,decimal,json,time,urllib.request
D=decimal.Decimal
K={"BTC/EUR":"XXBTZEUR","ETH/EUR":"XETHZEUR","SOL/EUR":"SOLEUR","PEPE/EUR":"PEPEEUR"}
URL_R="https://revx.revolut.com/api/1.0/public/tickers?region=EEA"
URL_K="https://api.kraken.com/0/public/Ticker?pair=XBTEUR,ETHEUR,SOLEUR,PEPEEUR"
def fetch(url):
    st=time.time()
    with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"YARVIS market research"}),timeout=12) as f:x=json.load(f)
    return x,st,time.time()
def edge(buy_ask,sell_bid,buy_fee,sell_fee):
    a,b,f,g=map(D,(str(buy_ask),str(sell_bid),str(buy_fee),str(sell_fee)))
    if not a>0 or not b>0 or not 0<=f<1 or not 0<=g<1:raise ValueError("bad quote or fee")
    return (b/a*(1-f)*(1-g)-1)*100
def compare(rev,kraken,fee_rev=D(".0009"),fee_kraken=D(".008")):
    r={x["symbol"]:x for x in rev["data"] if x.get("region")=="EEA" and x["symbol"] in K}
    if kraken.get("error"):raise ValueError("Kraken API error")
    out=[]
    for s,k in K.items():
        try:
            row=r[s]; a,b=D(row["ask"]),D(row["bid"]);ka,kb=map(D,(kraken["result"][k]["a"][0],kraken["result"][k]["b"][0]))
            if not (0<b<a and 0<kb<ka):raise ValueError("invalid quote")
            for direction,p in [("Revolut->Kraken",edge(a,kb,fee_rev,fee_kraken)),("Kraken->Revolut",edge(ka,b,fee_kraken,fee_rev))]:
                out.append({"symbol":s,"direction":direction,"indicative_pct":str(p),"status":"RESEARCH_ONLY" if p>0 else "NO_EDGE"})
        except (KeyError,ValueError,ArithmeticError) as ex:out.append({"symbol":s,"unavailable":str(ex)})
    return sorted(out,key=lambda x:D(x.get("indicative_pct","-Infinity")),reverse=True)
def verify():
    assert edge("100","101","0.001","0.001")>0
    assert edge("100","100","0.001","0.001")<0
    assert edge("100","99","0","0")<0
    assert edge("100","101","0.001","0.008")<edge("100","101","0.001","0.004")
    try:edge("0","1","0","0")
    except ValueError:pass
    else:raise AssertionError("accepted zero ask")
    assert all("XRP" not in s for s in K)
    print("6 deterministic cross-venue checks passed")
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--self-test",action="store_true");a=p.parse_args()
    if a.self_test:verify()
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            rf=pool.submit(fetch,URL_R);kf=pool.submit(fetch,URL_K);r,rs,re=rf.result();k,ks,ke=kf.result()
        if abs(re-ke)>5 or max(re-rs,ke-ks)>10 or abs(re*1000-int(r["metadata"]["timestamp"]))>60_000:raise ValueError("stale/delayed quotes")
        print(json.dumps({"read_only":True,"revolut_snapshot_ms":r["metadata"]["timestamp"],"kraken_receipt_utc_seconds":ke,"kraken_quote_timestamp":"not provided","base":compare(r,k),"optimistic_fee_scenario":compare(r,k,fee_kraken=D(".004"))},indent=2))
