"""Research-only prioritization, not trading signals."""
import math

MAX_SPREAD_BPS = 20
MIN_QUOTE_VOLUME = 100000
MAX_CANDIDATES = 3

def finite(x):
    return type(x) in (float,int) and math.isfinite(x)

def shortlist(markets):
    groups={"EUR":[],"USD":[]}
    seen=set()
    for row in markets.get("tickers",[]):
        symbol=row.get("symbol","")
        parts=symbol.split("-")
        if len(parts)!=2 or parts[1] not in groups or parts[0] in {"XRP","XPR"} or row.get("excluded_from_strategy") or symbol in seen:
            continue
        seen.add(symbol)
        vol,spread,change=(row.get(k) for k in ("quote_volume_24h","spread_bps","change_24h_pct"))
        if not all(finite(v) for v in (vol,spread,change)) or vol<MIN_QUOTE_VOLUME or not 0<=spread<=MAX_SPREAD_BPS:
            continue
        groups[parts[1]].append({k:row.get(k) for k in ("symbol","spread_bps","quote_volume_24h","volume_estimated","change_24h_pct")})
    for group in groups.values():
        group.sort(key=lambda r:(r["spread_bps"],-r["quote_volume_24h"],r["symbol"]))
    chosen=[]
    bases=set()
    for i in range(max(map(len,groups.values()),default=0)):
        for quote in ("EUR","USD"):
            if i>=len(groups[quote]):
                continue
            row=groups[quote][i]
            base=row["symbol"].split("-")[0]
            if base in bases:
                continue
            bases.add(base)
            chosen.append(row)
            if len(chosen)>=MAX_CANDIDATES:
                break
        if len(chosen)>=MAX_CANDIDATES:
            break
    return {"mode":"RESEARCH_ONLY","as_of_ms":markets["as_of_ms"],"market_count":markets["count"],"eligible_counts":{k:len(v) for k,v in groups.items()},"limits":{"max_spread_bps":MAX_SPREAD_BPS,"min_volume_in_quote_currency":MIN_QUOTE_VOLUME,"max_candidates":MAX_CANDIDATES},"candidates":chosen,"note":"Sorted by spread then 24h quote volume within each currency; not a buy signal. Volume can be estimated. XRP/XPR excluded."}

def assess(result):
    verdict={}
    for name,p in result["results"].items():
        dev,hold=p["development"],p["holdout"]
        if min(dev["net_return_pct"],hold["net_return_pct"])<=0:
            label="REJECT_NONPOSITIVE_SAMPLE"
        elif min(dev["trades"],hold["trades"])<20:
            label="INSUFFICIENT_TRADES"
        elif max(dev["max_drawdown_pct"],hold["max_drawdown_pct"])>5:
            label="REJECT_DRAWDOWN"
        else:
            label="FURTHER_VALIDATION_ONLY"
        verdict[name]=label
    return verdict

def self_test():
    sample={"count":4,"as_of_ms":1,"tickers":[
        {"symbol":"BTC-EUR","spread_bps":2,"quote_volume_24h":200000,"change_24h_pct":1},
        {"symbol":"XRP-USD","spread_bps":1,"quote_volume_24h":900000,"change_24h_pct":1},
        {"symbol":"ETH-USD","spread_bps":4,"quote_volume_24h":200000,"change_24h_pct":-2},
        {"symbol":"ABC-USD","spread_bps":21,"quote_volume_24h":200000,"change_24h_pct":3}]}
    assert [r["symbol"] for r in shortlist(sample)["candidates"]]==["BTC-EUR","ETH-USD"]
    p={"net_return_pct":1,"trades":3,"max_drawdown_pct":1}
    assert assess({"results":{"trend":{"development":p,"holdout":p}}})["trend"]=="INSUFFICIENT_TRADES"
