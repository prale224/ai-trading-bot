"""YARVIS micro-scalp research: public data, PAPER ONLY, no order/account methods.
Use tools/requirements-yarvis-market-research.txt. One-minute OHLCV cannot
establish maker fills, queue position, historical spread, or executable P&L.
The momentum baseline is fixed, not optimized. Each pair is independent.
"""
import argparse, datetime as dt, json, math, time
from decimal import Decimal, ROUND_DOWN
import ccxt

PAIRS=("BTC/EUR","ETH/EUR","SOL/EUR","PEPE/EUR","MON/USD","RARE/USD")
MINUTE=60_000
FEE=.0009 # published EEA baseline, not verified personal fee tier
BUDGET=10.0 # quote-currency virtual amount only, not account money

def exchange():
    e=ccxt.revolutx({"enableRateLimit":True,"timeout":15000,"options":{"region":"EEA"}})
    e.session.trust_env=True
    return e

def book_cost(b,m,now):
    ts=b.get("timestamp")
    if ts is None or abs(now-ts)>30_000:raise ValueError("stale or undated book")
    bs,asks=b["bids"],b["asks"]
    if not bs or not asks:raise ValueError("empty book")
    for levels,reverse in ((bs,True),(asks,False)):
        if any(not math.isfinite(float(p)) or not math.isfinite(float(q)) or p<=0 or q<=0 for p,q,*_ in levels):raise ValueError("bad level")
        if [p for p,*_ in levels]!=sorted([p for p,*_ in levels],reverse=reverse):raise ValueError("unsorted book")
    bid,ask=bs[0][0],asks[0][0]
    if bid>=ask:raise ValueError("crossed book")
    # Virtual amount that fits budget even when walking all supplied asks.
    step=Decimal(str(m["precision"]["amount"]))
    if step<=0:raise ValueError("invalid step")
    q0=Decimal(str(BUDGET/(asks[-1][0]*(1+FEE))))
    qty=float((q0/step).to_integral_value(rounding=ROUND_DOWN)*step)
    if qty<=0 or qty<(m["limits"]["amount"]["min"] or 0):raise ValueError("below amount minimum")
    def walk(levels):
        remaining=qty;gross=0.
        for p,q,*_ in levels:
            take=min(remaining,q);gross+=take*p;remaining-=take
            if remaining<=qty*1e-12:return gross
        raise ValueError("insufficient depth")
    cost=walk(asks);proceeds=walk(bs)
    if min(cost,proceeds)<(m["limits"]["cost"]["min"] or 0):raise ValueError("below quote minimum")
    gross_spread=(ask-bid)/((ask+bid)/2)
    round_trip=1-proceeds*(1-FEE)/(cost*(1+FEE))
    return {"bid":bid,"ask":ask,"virtual_quantity":qty,"quote_cost_before_fee":cost,
            "spread_pct":100*gross_spread,"immediate_round_trip_loss_pct":100*round_trip,
            "required_future_move_pct_if_same_relative_costs":100*round_trip/(1-round_trip),
            "maker_gross_spread_pct_if_both_fills_at_unchanged_quotes":100*(ask/bid-1),
            "maker_fills_verified":False,"book_timestamp":ts}

def validate(rows,start,end):
    out={}
    for r in rows:
        t=int(r[0]);o,h,l,c,v=map(float,r[1:6])
        if not start<=t<end:continue
        if t in out or not all(math.isfinite(x) for x in (o,h,l,c,v)) or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:raise ValueError("bad/duplicate OHLCV")
        out[t]=(t,o,h,l,c,v)
    if set(out)!=set(range(start,end,MINUTE)):raise ValueError("missing minutes; no interpolation")
    return [out[t] for t in range(start,end,MINUTE)]

def candles(e,s,start,end):
    rows=[]
    for a in range(start,end,750*MINUTE):
        b=min(a+750*MINUTE,end)
        for attempt in range(3):
            try:
                page=e.fetch_ohlcv(s,"1m",since=a,limit=(b-a)//MINUTE,params={"until":b-1})
                rows+=page
                break
            except ccxt.RateLimitExceeded:
                if attempt==2:raise
                time.sleep(3*(attempt+1))
    return validate(rows,start,end)

def simulate(rows,start,end,fee,spread,direction=1,signal_direction=1,blocked_times=()):
    # Momentum from previous 5 closed bars >= 0.30%, entry at next open,
    # exit after exactly 5 min. No simultaneous positions. Negative directions
    # are research-only inversions or futures proxies, never executable spot shorts.
    # Skip zero-volume signal bars; entry/exit opens are historical proxies,
    # not execution evidence. Fixed notional and no leverage, no compounding.
    n=w=0; pnl=peak=dd=0.; gross_sum=0.; skipped=0
    i=5
    while i+5<len(rows):
        t,entry,*_=rows[i]
        if t<start:i+=1;continue
        if rows[i+5][0]>=end:break
        if any(r[5]<=0 for r in rows[i-5:i]) or signal_direction*(rows[i-1][4]/rows[i-5][1]-1)<.003:
            i+=1;continue
        # Endpoints with no trades cannot establish an executable proxy;
        # retain count of rejected observations rather than assume a fill.
        if rows[i][5]<=0 or rows[i+5][5]<=0 or any(t <= stamp <= rows[i+5][0] for stamp in blocked_times):
            skipped+=1;i+=5;continue
        exit=rows[i+5][1]
        gross=direction*(exit/entry-1)
        if direction==1:
            net=(exit*(1-spread/2)*(1-fee))/(entry*(1+spread/2)*(1+fee))-1
        elif direction==-1:
            sale=entry*(1-spread/2);buy=exit*(1+spread/2)
            net=(sale*(1-fee)-buy*(1+fee))/sale
        else:raise ValueError("invalid direction")
        gross_sum+=BUDGET*gross; pnl+=BUDGET*net
        n+=1;w+=net>0;peak=max(peak,pnl);dd=max(dd,peak-pnl)
        i+=5
    return {"closed_hypothetical_trades":n,"net_winners":w,"gross_pnl_quote":round(gross_sum,6),
            "net_pnl_quote":round(pnl,6),"closed_trade_drawdown_quote":round(dd,6),"unpriced_entries":skipped}

def self_test():
    rows=[(i*MINUTE,100+i,101+i,100+i,101+i,1) for i in range(30)]
    validate(rows,0,30*MINUTE)
    a=simulate(rows,0,30*MINUTE,0,0);b=simulate(rows,0,30*MINUTE,FEE,.002)
    assert a["closed_hypothetical_trades"]==b["closed_hypothetical_trades"]>0
    assert b["net_pnl_quote"]<a["net_pnl_quote"]
    short=simulate(rows,0,30*MINUTE,FEE,.002,direction=-1)
    assert short["closed_hypothetical_trades"]==b["closed_hypothetical_trades"] and short["net_pnl_quote"]<0
    assert abs(a["gross_pnl_quote"]+short["gross_pnl_quote"])<1e-5
    flat=[(i*MINUTE,100,100,100,100,1) for i in range(30)]
    assert simulate(flat,0,30*MINUTE,FEE,.002)["closed_hypothetical_trades"]==0
    try:validate(rows[1:],0,30*MINUTE)
    except ValueError:pass
    else:raise AssertionError("missing minute accepted")
    m={"precision":{"amount":.01},"limits":{"amount":{"min":.01},"cost":{"min":.1}}}
    b={"timestamp":1000,"bids":[[99.,100.]],"asks":[[101.,100.]]}
    q=book_cost(b,m,1000); assert q["immediate_round_trip_loss_pct"]>q["spread_pct"] and not q["maker_fills_verified"]
    try:book_cost(b,m,32000)
    except ValueError:pass
    else:raise AssertionError("stale book accepted")
    print("8 deterministic checks passed; no live order/account methods")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--self-test",action="store_true");p.add_argument("--snapshot-only",action="store_true");p.add_argument("--end",help="UTC hour boundary ISO 8601")
    args=p.parse_args()
    if args.self_test:self_test();return
    current=int(time.time()//3600)*3600000
    end=current
    if args.end:
        d=dt.datetime.fromisoformat(args.end.replace("Z","+00:00"))
        if d.tzinfo is None or d.minute or d.second or d.microsecond:p.error("UTC hour boundary needed")
        end=int(d.timestamp()*1000)
        if end>current:p.error("future hours not allowed")
    start=end-24*60*MINUTE
    e=exchange();markets=e.load_markets();out={"paper_only":True,"fee_each_side_model":FEE,"market_count":len(markets),"start_ms":start,"end_ms":end,"pairs":{}}
    for s in PAIRS:
        r={};out["pairs"][s]=r
        try:
            m=markets[s]
            if not m["spot"] or not m["active"]:raise ValueError("not active spot")
            q=book_cost(e.fetch_order_book(s,10),m,e.milliseconds());r["snapshot"]=q
            if not args.snapshot_only:
                c=candles(e,s,start-5*MINUTE,end)
                r["zero_volume_minutes"]=sum(x[5]<=0 for x in c)
                r["minutes"]=len(c)-5
                r["blocks"]=[]
                for a,b in [(start,start+12*60*MINUTE),(start+12*60*MINUTE,end)]:
                    r["blocks"].append({"start_ms":a,"end_ms":b,
                        "fees_only":simulate(c,a,b,FEE,0),
                        "snapshot_spread_proxy":simulate(c,a,b,FEE,q["spread_pct"]/100),
                        "stress_2x_spread":simulate(c,a,b,FEE,2*q["spread_pct"]/100),
                        "inverse_same_long_signal_spot_reference_ONLY":simulate(c,a,b,FEE,q["spread_pct"]/100,direction=-1),
                        "down_momentum_short_spot_reference_ONLY":simulate(c,a,b,FEE,q["spread_pct"]/100,direction=-1,signal_direction=-1)})
        except Exception as ex:r["error"]=f"{type(ex).__name__}: {str(ex)[:240]}"
    print(json.dumps(out,indent=2))
if __name__=="__main__":main()
