"""Public futures PAPER benchmark for the micro-scalp module.
No credentials, margin, order methods, or account eligibility assumptions.
Exclude windows crossing historically scheduled funding rather than assume zero.
A one-minute open/spread proxy is not proof of fill or actual market performance.
"""
import argparse, datetime as dt, json,time,math
import ccxt
from yarvis_micro_scalp import validate, simulate, MINUTE, FEE

PAIRS=("MON/USDT:USDT","PEPE/USDT:USDT","ETH/USDT:USDT")
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--end");p.add_argument("--venue",choices=["okx","bitget"],default="okx");a=p.parse_args()
    end=int(time.time()//3600)*3600000
    if a.end:
        d=dt.datetime.fromisoformat(a.end.replace("Z","+00:00"))
        if d.tzinfo is None or d.minute or d.second or d.microsecond:p.error("hour boundary needed")
        target=int(d.timestamp()*1000)
        if target>end:p.error("future hour")
        end=target
    start=end-24*60*MINUTE
    e=getattr(ccxt,a.venue)({"enableRateLimit":True,"timeout":15000,"options":{"defaultType":"swap"}});e.session.trust_env=True
    m=e.load_markets();out={"paper_only":True,"venue":a.venue,"fee_model_each_side":FEE,"start_ms":start,"end_ms":end,"pairs":{}}
    for s in (PAIRS if a.venue=="okx" else ("RARE/USDT:USDT",)):
        r={};out["pairs"][s]=r
        try:
            market=m[s]
            if not (market["swap"] and market["active"] and market["linear"]):raise ValueError("missing active linear swap")
            b=e.fetch_order_book(s,10)
            if b["timestamp"] is None or abs(e.milliseconds()-b["timestamp"])>30_000:raise ValueError("stale book")
            bid,ask=b["bids"][0][0],b["asks"][0][0]
            if not 0<bid<ask:raise ValueError("invalid book")
            spread=(ask-bid)/((ask+bid)/2)
            r.update({"snapshot_spread_pct":spread*100,"snapshot_timestamp":b["timestamp"],"contract_size":market["contractSize"],"min_contracts":market["limits"]["amount"]["min"]})
            rows=[]
            for x in range(start-5*MINUTE,end,200*MINUTE):
                y=min(end,x+200*MINUTE)
                page=e.fetch_ohlcv(s,"1m",since=x,limit=(y-x)//MINUTE,params=({"until":y,"type":"HistoryCandles"} if a.venue=="okx" else {"until":y-1}))
                rows.extend(z for z in page if x<=z[0]<y)
            c=validate(rows,start-5*MINUTE,end)
            rates=e.fetch_funding_rate_history(s,since=start-8*3600000,limit=100,params={"until":end})
            stamps=sorted({x["timestamp"] for x in rates if x["fundingRate"] is not None and x["timestamp"]<end})
            if not stamps or stamps[0]>start or stamps[-1]<end-8*3600000 or any(y-x>8*3600000 for x,y in zip(stamps,stamps[1:])):raise ValueError("incomplete historical funding schedule")
            r["funding_boundaries_excluded"]=len([x for x in stamps if start<=x<end]);r["minutes"]=len(c)-5
            r["observed_funding_rate_range_pct"]=[100*min(x["fundingRate"] for x in rates if start<=x["timestamp"]<end),100*max(x["fundingRate"] for x in rates if start<=x["timestamp"]<end)]
            r["blocks"]=[]
            for x,y in [(start,start+12*3600000),(start+12*3600000,end)]:
                q={}
                for label,d,sd in [("long_up",1,1),("short_inverse_up",-1,1),("short_down",-1,-1)]:
                    q[label]=simulate(c,x,y,FEE,spread,d,sd,stamps)
                    q[label+"_stress"]=simulate(c,x,y,FEE,max(spread*2,.001),d,sd,stamps)
                r["blocks"].append(q)
        except Exception as ex:r["error"]=f"{type(ex).__name__}: {str(ex)[:200]}"
    print(json.dumps(out,indent=2))
if __name__=="__main__":main()
