"""Public EEA cross-market educational study, no account data or order APIs.
Full ticker universe screened; 20-liquid-EUR cap fixed before history.
Separate RARE/USD observation; no personal holdings, current signals, or fills.
Uses identical frozen 5/20/60 Donchian research engine, not parameter selection.
"""
import argparse, datetime as dt, hashlib, importlib.util, json, math, statistics, time, re
import urllib.request, urllib.parse, urllib.error
from pathlib import Path
spec=importlib.util.spec_from_file_location("public_donchian",Path(__file__).with_name("public-donchian-study.py"))
model=importlib.util.module_from_spec(spec);spec.loader.exec_module(model)
D=86400; H=3600; BAR=4*H
END=model.stamp("2026-12-04"); MID=END-56*D; START=MID-56*D; LOWER=START-60*D
MIN_QUOTE_VOL=25000; MAX_SPREAD=.0035; CAP=20
STABLE={"EUR","USD","GBP","USDC","USDT","EURC","DAI","PYUSD","USDE","USDG","USDP","USD1","TUSD","FDUSD","USDS","EURS","EURT","GUSD","RLUSD","USDD"}
COSTS=model.COSTS
def iso(t):return dt.datetime.fromtimestamp(t,dt.timezone.utc).isoformat()
def number(x):
    x=float(x)
    if not math.isfinite(x):raise ValueError("nonfinite")
    return x
def get(path):
    if not (path in ("1.0/public/configuration/pairs?region=EEA","1.0/public/tickers?region=EEA") or re.fullmatch(r"1\.0/public/candles/[A-Z0-9]+-[A-Z0-9]+\?.+",path)):
        raise ValueError("public allowlist")
    for i in range(3):
        try:
            url="https://revx.revolut.com/api/"+path
            with urllib.request.urlopen(urllib.request.Request(url,headers={"Accept":"application/json","User-Agent":"public-universe-research/1"}),timeout=15) as f:d=json.load(f)
            time.sleep(1.15);return d
        except urllib.error.HTTPError as e:
            if e.code!=429 or i==2:raise
            try:delay=float(e.headers.get("Retry-After","3000"))/1000
            except ValueError:delay=3
            if delay>25:raise
            time.sleep(max(1.2,delay))

def screen(config,ticker):
    market={};quotes={};bad=0;excluded_xrp=0
    for x in ticker["data"]:
        try:
            sym=x["symbol"]
            if "XRP" in sym.split("/"):excluded_xrp+=1;continue
            base,quote=sym.split("/")
            if x["region"]!="EEA" or config[sym]["status"]!="active" or config[sym]["base"]!=base or config[sym]["quote"]!=quote:continue
            bid,ask,v=(number(x[k]) for k in ("bid","ask","quote_volume_24h"))
            if bid<=0 or ask<bid or v<0 or sym in market:raise ValueError()
            spread=(ask-bid)/((ask+bid)/2)
            quotes[quote]=quotes.get(quote,0)+1
            market[sym]={"symbol":sym,"base":base,"quote":quote,"quote_volume_24h":v,"spread":spread,
                         "bid":bid,"ask":ask,"low_24h":number(x["low_24h"]),"high_24h":number(x["high_24h"])}
        except (TypeError,ValueError,KeyError):bad+=1
    eligible=[x for x in market.values() if x["quote"]=="EUR" and x["base"] not in STABLE and x["quote_volume_24h"]>=MIN_QUOTE_VOL and x["spread"]<=MAX_SPREAD]
    # Current liquidity selection is a retrospective universe screen and can
    # introduce survivorship/look-ahead bias; never call this a true OOS test.
    eligible.sort(key=lambda x:(-x["quote_volume_24h"],x["symbol"]))
    selected=eligible[:CAP]
    return market,selected,{"ticker_count":len(ticker["data"]),"valid_active_pairs_excl_xrp":len(market),"excluded_xrp_pairs":excluded_xrp,
        "invalid_records":bad,"quote_currency_counts":quotes,"eligible_eur_pairs":len(eligible),"historical_selected":[x["symbol"] for x in selected],
        "screen":{"minimum_24h_eur_quote_volume":MIN_QUOTE_VOL,"max_spread_pct":MAX_SPREAD*100,"cap":CAP,"criterion":"current liquidity only; no historical-return selection"}}

def bars(pair):
    out={}
    # Fixed 4h candles, demonstrated reliable UTC alignment. No interpolation.
    for a in range(LOWER,END,60*D):
        b=min(a+60*D,END)
        q=urllib.parse.urlencode({"interval":240,"since":a*1000,"until":b*1000-1,"region":"EEA"})
        r=get("1.0/public/candles/"+pair.replace("/","-")+"?"+q)
        if r["metadata"]["region"]!="EEA" or int(r["metadata"]["timestamp"])<b*1000:raise ValueError("source region or completion")
        for x in r["data"]:
            ms=int(x["start"])
            if ms%1000:raise ValueError("unaligned milliseconds")
            t=ms//1000
            if not a<=t<b:continue
            o,h,l,c,v=map(number,(x["open"],x["high"],x["low"],x["close"],x["volume"]))
            if t%BAR or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:raise ValueError("invalid bar")
            row=(t,o,h,l,c,v)
            if t in out and out[t]!=row:raise ValueError("conflicting duplicate")
            out[t]=row
    daily={}
    for t in range(LOWER,END,D):
        seq=[t+i*BAR for i in range(6)]
        if all(k in out for k in seq):
            rows=[out[k] for k in seq]
            daily[t]=(t,rows[0][1],max(x[2] for x in rows),min(x[3] for x in rows),rows[-1][4],sum(x[5] for x in rows))
    return daily,{"source_4h_bars":len(out),"daily_bars":len(daily),"daily_sha256":hashlib.sha256(json.dumps(sorted(daily.values())).encode()).hexdigest()}

def score(pair):
    daily,info=bars(pair)
    out=[]
    for label,a,b in (("block_1",START,MID),("block_2",MID,END)):
        missing=[t for t in range(a-model.WARM,b,D) if t not in daily]
        no_volume=[t for t in range(a-model.WARM,b,D) if t in daily and daily[t][5]<=0]
        if missing or no_volume:
            out.append({"label":label,"status":"INCOMPLETE_BLOCKED","missing_days":len(missing),"zero_volume_days":len(no_volume)})
        else:
            out.append({"label":label,"status":"COMPLETE","base":model.ensemble(daily,a,b,COSTS[0]),"stress":model.ensemble(daily,a,b,COSTS[1])})
    return {**info,"periods":out}

def selftest():
    model.selftest()
    config={};data=[]
    for s,v,sp in (("AAA/EUR",50000,.001),("BBB/EUR",1000,.001),("CCC/USD",90000,.001),("DDD/EUR",50000,.01),("XRP/EUR",999999,.001)):
        base,quote=s.split("/");config[s]={"base":base,"quote":quote,"status":"active"}
        data.append({"symbol":s,"region":"EEA","bid":1-sp/2,"ask":1+sp/2,"quote_volume_24h":v,"low_24h":.9,"high_24h":1.1})
    m,s,r=screen(config,{"data":data})
    assert [x["symbol"] for x in s]==["AAA/EUR"] and r["ticker_count"]==5 and r["excluded_xrp_pairs"]==1
    assert "CCC/USD" in m
    print("Broad market screen tests passed; no orders")
def main():
    p=argparse.ArgumentParser();p.add_argument("--selftest",action="store_true");p.add_argument("--output");a=p.parse_args()
    if a.selftest:return selftest()
    if not a.output:p.error("output required")
    config=get("1.0/public/configuration/pairs?region=EEA");tick=get("1.0/public/tickers?region=EEA")
    m,selected,universe=screen(config,tick)
    asof=int(tick["metadata"]["timestamp"])/1000
    out={"paper_only":True,"real_orders":0,"version":"public-broad-donchian-v1","ticker_snapshot_utc":iso(asof),
      "source":"Revolut X public EEA market data, anonymous","universe":universe,"spec":{"windows_days":model.WINDOWS,"cost_per_side":COSTS,
        "blocks":[[iso(START),iso(MID)],[iso(MID),iso(END)]],"note":"Fixed current-liquidity universe; selection/survivorship bias, not prospective evidence; no live signals."},
      "results":{},"rare_public_observation":m.get("RARE/USD"),"aggregates":[]}
    # RARE is separately examined regardless of filter; not merged with EUR return sleeves.
    pairs=[x["symbol"] for x in selected]
    if "RARE/USD" in m:pairs.append("RARE/USD")
    print("UNIVERSE="+json.dumps(universe,separators=(",",":")),flush=True)
    for s in pairs:
        try:r=score(s)
        except Exception as e:r={"error":type(e).__name__+": "+str(e)[:130]}
        out["results"][s]=r
        print("PAIR "+s+" "+json.dumps({k:v for k,v in r.items() if k!="periods"}),flush=True)
    for i in (0,1):
        b=[out["results"][s]["periods"][i]["stress"] for s in universe["historical_selected"]
           if "periods" in out["results"][s] and out["results"][s]["periods"][i]["status"]=="COMPLETE"]
        out["aggregates"].append({"block":i+1,"selected":len(selected),"complete":len(b),
          "mean_net_pct":round(statistics.fmean(x["net_pct"] for x in b),6) if b else None,
          "mean_hold_pct":round(statistics.fmean(x["hold_net_pct"] for x in b),6) if b else None,
          "positive":sum(x["net_pct"]>0 for x in b),"closed_cycles":sum(x["closed_cycles"] for x in b)})
    common=[]
    for s in universe["historical_selected"]:
        r=out["results"][s]
        if "periods" not in r or not all(x["status"]=="COMPLETE" for x in r["periods"]):continue
        if all(x["stress"]["net_pct"]>0 for x in r["periods"]):common.append(s)
    out["positive_both_count"]=len(common)
    out["historical_positive_both_symbols"]=common
    out["limitation"]="Positive in two blocks does not prove future return; multiple comparisons, current-universe survivorship and hypothetical fills."
    Path(a.output).write_text(json.dumps(out,indent=2)+"\n")
    print("PUBLIC_UNIVERSE_RESULT="+json.dumps(out,separators=(",",":")),flush=True)
if __name__=="__main__":main()
