"""Read-only Revolut X SPOT execution readiness. No auth, orders or transfers.
Input: JSON list of {symbol, quantity, basis_eur, open_sell} from confirmed account.
Never persist actual account data to source control. USD->EUR is a modelled proxy,
not an executable account conversion. All output is an estimate, not advice.
"""
import argparse
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import json
import time
import urllib.request
import urllib.error

D=Decimal
ALLOWED=("PEPE/EUR","MON/USD","RARE/USD")
ROOT="https://revx.revolut.com/api/"
def d(x):
    z=D(str(x))
    if not z.is_finite():raise ValueError("non-finite")
    return z
def step(x,s,rounding):
    if s<=0: raise ValueError("nonpositive step")
    return (x/s).to_integral_value(rounding=rounding)*s
def request(path):
    for i in range(3):
        try:
            with urllib.request.urlopen(ROOT+path,timeout=15) as response:
                x=json.load(response)
            time.sleep(1.1)
            return x
        except urllib.error.HTTPError as e:
            if e.code!=429 or i==2:raise
            time.sleep(max(1.1,float(e.headers.get("Retry-After","1000"))/1000))
def check_timestamp(snap, now=None):
    now=now or int(time.time()*1000)
    t=int(snap["metadata"]["timestamp"])
    if abs(now-t)>60_000:raise ValueError("stale quote")
    return t
def walk_bid(book,qty):
    left=qty;gross=D(0);prices=[]
    last=None
    for row in book["bids"]:
        p,q=d(row["price"]),d(row["quantity"])
        if p<=0 or q<=0 or (last is not None and p>last):raise ValueError("invalid bids")
        last=p
        used=min(q,left);gross+=used*p;left-=used;prices.append(p)
        if left==0:break
    if left!=0:raise ValueError("insufficient bid depth")
    return gross,gross/qty,prices[-1]
def fx_proxy(tickers,fee):
    a=tickers["USDC/EUR"];b=tickers["USDC/USD"]
    eb,ea,ub,ua=map(d,(a["bid"],a["ask"],b["bid"],b["ask"]))
    if not (0<eb<ea and 0<ub<ua):raise ValueError("invalid FX quote")
    return eb/ua*(1-fee)**2
def analyze(h,cfg,book,fx,fee,buffer=D(".005")):
    sym=h["symbol"]
    if sym not in ALLOWED:raise ValueError("symbol not allowed")
    if cfg["status"]!="active":raise ValueError("inactive pair")
    qty,basis=d(h["quantity"]),d(h["basis_eur"])
    if qty<=0 or basis<=0:raise ValueError("invalid quantity or basis")
    if not (0<=fee<1 and 0<=buffer<1 and 0<fx):raise ValueError("invalid model")
    bs,ps=d(cfg["base_step"]),d(cfg["quote_step"])
    q=step(qty,bs,ROUND_FLOOR)
    if q<d(cfg["min_order_size"]) or q>d(cfg["max_order_size"]):raise ValueError("size out of range")
    used_basis=basis*q/qty
    bid,ask=d(book["bids"][0]["price"]),d(book["asks"][0]["price"])
    if not 0<bid<ask:raise ValueError("crossed or invalid book")
    gross,vwap,worst=walk_bid(book,q)
    if gross<d(cfg["min_order_size_quote"]):raise ValueError("below quote minimum")
    eur=gross*(1-fee)*fx
    # FX buffer applies to a future USD limit, not the current marked estimate.
    target_fx=fx*(1-buffer if sym.endswith("/USD") else 1)
    targets={}
    for gain in [D("0"),D(".01"),D(".05")]:
        p=step(used_basis*(1+gain)/(q*(1-fee)*target_fx),ps,ROUND_CEILING)
        targets[str(gain)]={"price":str(p),"gain_vs_basis_eur_at_model_fx":str(q*p*(1-fee)*target_fx-used_basis),
                            "distance_from_bid_pct":str((p/bid-1)*100)}
    existing=bool(h.get("open_sell"))
    # Existing order state is supplied by user/verified account and never inferred from price.
    state="EXISTING_SELL_DO_NOT_DUPLICATE" if existing else "PREVIEW_REQUIRED" if eur>used_basis else "BELOW_BREAK_EVEN"
    return {"symbol":sym,"quantity_rounded":str(q),"remaining_dust":str(qty-q),"basis_eur":str(used_basis),
            "bid":str(bid),"ask":str(ask),"spread_pct":str((ask-bid)/((ask+bid)/2)*100),
            "sell_book_vwap":str(vwap),"worst_price":str(worst),
            "estimated_net_eur":str(eur),"estimated_pnl_eur":str(eur-used_basis),
            "targets":targets,"state":state,"open_sell_last_verified":existing,"usd_fx_proxy":sym.endswith("/USD")}
def verify():
    c={"status":"active","base_step":"0.1","quote_step":"0.01","min_order_size":"0.1","max_order_size":"10000","min_order_size_quote":"0.1"}
    b={"bids":[{"price":"10","quantity":"1"},{"price":"9","quantity":"3"}],"asks":[{"price":"11","quantity":"5"}]}
    assert walk_bid(b,D("2"))==(D("19"),D("9.5"),D("9"))
    h={"symbol":"PEPE/EUR","quantity":"2.09","basis_eur":"20","open_sell":False}
    o=analyze(h,c,b,D(1),D(".001"))
    assert o["quantity_rounded"]=="2.0" and o["state"]=="BELOW_BREAK_EVEN"
    assert d(o["targets"]["0.01"]["gain_vs_basis_eur_at_model_fx"])>=d(o["basis_eur"])*D(".01")
    assert analyze({**h,"open_sell":True},c,b,D(1),D(".001"))["state"]=="EXISTING_SELL_DO_NOT_DUPLICATE"
    try:analyze({**h,"symbol":"XRP/EUR"},c,b,D(1),D(".001"))
    except ValueError:pass
    else:raise AssertionError("XRP accepted")
    try:walk_bid(b,D(5))
    except ValueError:pass
    else:raise AssertionError("accepted insufficient depth")
    print("6 deterministic tests passed; read-only, XRP blocked")
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--holdings-file");p.add_argument("--fee",default="0.0009");p.add_argument("--self-test",action="store_true");a=p.parse_args()
    if a.self_test:verify();return
    if not a.holdings_file:p.error("--holdings-file required")
    with open(a.holdings_file,encoding="utf-8") as f:hs=json.load(f)
    if any(h["symbol"] not in ALLOWED for h in hs) or len({h["symbol"] for h in hs})!=len(hs):p.error("invalid or duplicate symbol")
    fee=d(a.fee)
    cfg=request("1.0/public/configuration/pairs?region=EEA")
    tick=request("1.0/public/tickers?region=EEA");fx_time=check_timestamp(tick)
    ts={x["symbol"]:x for x in tick["data"] if x.get("region")=="EEA"}
    fx=fx_proxy(ts,fee)
    output={"read_only":True,"model_fee_each":str(fee),"fx_proxy_eur_per_usd_after_model_fees":str(fx),"fx_time_ms":fx_time,"estimates":[]}
    for h in hs:
        s=h["symbol"]
        try:
            book=request(f"2.0/public/order-book/{s.replace('/','-')}?limit=50&region=EEA")
            t=check_timestamp(book)
            if book["metadata"].get("region")!="EEA" or abs(t-fx_time)>60_000:raise ValueError("wrong region or observations too far apart")
            r=analyze(h,cfg[s],book["data"],fx if s.endswith("/USD") else D(1),fee)
            r["book_time_ms"]=t;output["estimates"].append(r)
        except (ValueError,KeyError,OSError) as e:output["estimates"].append({"symbol":s,"unavailable":str(e)})
    print(json.dumps(output,indent=2))
if __name__=="__main__":main()
