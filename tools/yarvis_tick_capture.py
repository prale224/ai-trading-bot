"""Public Revolut X snapshot/trade recorder, no account access or order execution.
REST snapshots are not a complete tick event stream. Never assume maker fills
or queue position across snapshots. Use the pinned CCXT research requirements.
SQLite is local; do not commit data databases or private account information.
"""
import argparse,json,math,sqlite3,time,ccxt
PAIRS=("PEPE/EUR","MON/USD","RARE/USD","BTC/EUR","ETH/EUR","SOL/EUR")
def client():
    e=ccxt.revolutx({"enableRateLimit":True,"timeout":15000,"options":{"region":"EEA"}})
    e.session.trust_env=True;return e
def dbopen(path):
    d=sqlite3.connect(path,timeout=20)
    d.executescript("""
      CREATE TABLE IF NOT EXISTS book(symbol TEXT, exchange_ms INTEGER, observed_ms INTEGER, bids TEXT, asks TEXT, fetch_ms INTEGER, PRIMARY KEY(symbol,exchange_ms));
      CREATE TABLE IF NOT EXISTS trade(symbol TEXT, id TEXT, exchange_ms INTEGER, side TEXT, price REAL, amount REAL, PRIMARY KEY(symbol,id));
      CREATE TABLE IF NOT EXISTS poll(symbol TEXT, observed_ms INTEGER, overlap INTEGER, fetched INTEGER, inserted INTEGER, gap_possible INTEGER, status TEXT, PRIMARY KEY(symbol,observed_ms));
    """)
    return d
def record(d,s,b,trades,now,fetch_ms):
    stamp=b.get("timestamp")
    if not stamp or abs(now-stamp)>30000:raise ValueError("stale book")
    for side in ("bids","asks"):
        if not b[side] or any(not math.isfinite(p) or not math.isfinite(q) or p<=0 or q<=0 for p,q,*_ in b[side]):raise ValueError("invalid book")
    if b["bids"][0][0]>=b["asks"][0][0]:raise ValueError("crossed book")
    rows=[]
    for t in trades:
        tid,ts,side,price,amount=t.get("id"),t.get("timestamp"),t.get("side"),t.get("price"),t.get("amount")
        if not tid or ts is None or ts>now+30000 or side not in ("buy","sell") or not price or not amount or not (math.isfinite(price) and math.isfinite(amount)) or price<=0 or amount<=0:raise ValueError("invalid trade")
        rows.append((s,str(tid),int(ts),side,price,amount))
    if len({x[1] for x in rows})!=len(rows):raise ValueError("duplicate trade IDs in response")
    prior=d.execute("SELECT COUNT(*) FROM trade WHERE symbol=?",(s,)).fetchone()[0]
    overlap=sum(d.execute("SELECT 1 FROM trade WHERE symbol=? AND id=?",(s,x[1])).fetchone() is not None for x in rows)
    gap=int(prior>0 and overlap==0)
    with d:
        d.execute("INSERT OR IGNORE INTO book VALUES(?,?,?,?,?,?)",(s,stamp,now,json.dumps(b["bids"]),json.dumps(b["asks"]),fetch_ms))
        before=d.total_changes
        d.executemany("INSERT OR IGNORE INTO trade VALUES(?,?,?,?,?,?)",rows)
        inserted=d.total_changes-before
        d.execute("INSERT INTO poll VALUES(?,?,?,?,?,?,?)",(s,now,overlap,len(rows),inserted,gap,"OK"))
    return {"symbol":s,"observed_ms":now,"fetch_ms":fetch_ms,"spread_pct":100*(b["asks"][0][0]-b["bids"][0][0])/((b["asks"][0][0]+b["bids"][0][0])/2),"trades_in_response":len(rows),"new_unique":inserted,"overlap":overlap,"gap_possible":bool(gap)}
def selftest():
    d=dbopen(":memory:");b={"timestamp":1000,"bids":[[10.,10.]],"asks":[[10.1,10.]]}
    t=lambda x:{"id":x,"timestamp":999,"side":"buy","price":10.1,"amount":1.}
    assert record(d,"MON/USD",b,[t("A"),t("B")],1000,10)["new_unique"]==2
    b["timestamp"]=2000
    r=record(d,"MON/USD",b,[t("B"),t("C")],2000,10);assert r["new_unique"]==1 and r["overlap"]==1 and not r["gap_possible"]
    b["timestamp"]=3000
    assert record(d,"MON/USD",b,[t("X")],3000,10)["gap_possible"]
    assert d.execute("SELECT COUNT(*) FROM trade").fetchone()[0]==4
    b["timestamp"]=4000
    try:record(d,"MON/USD",dict(b,asks=[[9,1]]),[],4000,10)
    except ValueError:pass
    else:raise AssertionError("crossed book accepted")
    print("5 data-quality tests passed")
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--self-test",action="store_true");p.add_argument("--symbol",choices=PAIRS,default="MON/USD");p.add_argument("--db");p.add_argument("--samples",type=int,default=3);p.add_argument("--interval",type=float,default=12);a=p.parse_args()
    if a.self_test:selftest();return
    if not a.db or not 1<=a.samples<=600 or a.interval<10:p.error("DB, 1..600 samples and interval >=10s required")
    d=dbopen(a.db);e=client();m=e.load_markets()
    if not m[a.symbol]["spot"] or not m[a.symbol]["active"]:p.error("not active spot")
    for i in range(a.samples):
        start=time.monotonic()
        try:
            b=e.fetch_order_book(a.symbol,10);tr=e.fetch_trades(a.symbol,limit=100);now=e.milliseconds()
            print(json.dumps(record(d,a.symbol,b,tr,now,int((time.monotonic()-start)*1000))),flush=True)
        except (ValueError,ccxt.BaseError) as ex:
            now=e.milliseconds()
            with d:d.execute("INSERT OR IGNORE INTO poll VALUES(?,?,?,?,?,?,?)",(a.symbol,now,0,0,0,1,type(ex).__name__))
            print(json.dumps({"symbol":a.symbol,"observed_ms":now,"status":type(ex).__name__,"gap_possible":True}),flush=True)
        if i<a.samples-1:time.sleep(max(a.interval-(time.monotonic()-start),1))
if __name__=="__main__":main()
