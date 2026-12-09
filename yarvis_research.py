"""Research-only prioritization and independent chronological paper checks."""
import math

MAX_SPREAD_BPS = 20
MIN_QUOTE_VOLUME = 100000
MAX_CANDIDATES = 6
STABLE = {"USDC","USDT","DAI","USDE","USD1","PYUSD","USDS","TUSD","FDUSD","USDP","GUSD","EURC","EURT","EURS","EUR","USD","GBP","RLUSD","USDD","USDX","USDB","USDF","USDR","EURQ","USDQ","EURI","USDG","USD0","DOLA","SUSD","FRAX","LUSD","CRVUSD","BUSD"}
PROTECTED = {"XRP","XPR"}
INTERVAL_DAYS = {15:30,60:60,240:90}

def finite(x):
    return type(x) in (float,int) and math.isfinite(x)

def shortlist(markets):
    groups={"EUR":[],"USD":[]}
    seen=set()
    for row in markets.get("tickers",[]):
        symbol=row.get("symbol","")
        parts=symbol.split("-")
        if len(parts)!=2 or parts[1] not in groups or parts[0] in STABLE|PROTECTED or row.get("excluded_from_strategy") or symbol in seen:
            continue
        seen.add(symbol)
        vol,spread,change=(row.get(k) for k in ("quote_volume_24h","spread_bps","change_24h_pct"))
        if not all(finite(v) for v in (vol,spread,change)) or vol<MIN_QUOTE_VOLUME or not 0<=spread<=MAX_SPREAD_BPS:
            continue
        groups[parts[1]].append({k:row.get(k) for k in ("symbol","spread_bps","quote_volume_24h","volume_estimated","change_24h_pct")})
    # Prefer the EUR listing of the same asset when it already passes the liquidity floor.
    by_base={}
    for quote in ("EUR","USD"):
        for r in sorted(groups[quote],key=lambda r:(r["spread_bps"],-r["quote_volume_24h"])):
            by_base.setdefault(r["symbol"].split("-")[0],r)
    rows=list(by_base.values())
    momentum=sorted([r for r in rows if r["change_24h_pct"]>0],key=lambda r:(-r["change_24h_pct"],r["spread_bps"],r["symbol"]))
    pullback=sorted([r for r in rows if r["change_24h_pct"]<0],key=lambda r:(r["change_24h_pct"],r["spread_bps"],r["symbol"]))
    liquidity=sorted(rows,key=lambda r:(r["spread_bps"],r["symbol"]))
    chosen=[]; used=set()
    for label,group in [("MOMENTUM",momentum),("PULLBACK_TO_INVESTIGATE",pullback),("LIQUIDITY",liquidity)]:
        n=0
        for r in group:
            if r["symbol"] in used: continue
            chosen.append(dict(r,selection_reason=label)); used.add(r["symbol"]); n+=1
            if n==2 or len(chosen)==MAX_CANDIDATES: break
        if len(chosen)==MAX_CANDIDATES: break
    for r in liquidity:
        if len(chosen)==MAX_CANDIDATES: break
        if r["symbol"] not in used: chosen.append(dict(r,selection_reason="LIQUIDITY")); used.add(r["symbol"])
    return {"version":2,"mode":"RESEARCH_ONLY","as_of_ms":markets["as_of_ms"],"market_count":markets["count"],"eligible_counts":{k:len(v) for k,v in groups.items()},"unique_eligible_assets":len(rows),"limits":{"max_spread_bps":MAX_SPREAD_BPS,"min_volume_in_quote_currency":MIN_QUOTE_VOLUME,"max_candidates":MAX_CANDIDATES},"candidates":chosen,"note":"Current-market selection creates selection bias in retrospective tests. Momentum and pullback categories are research candidates, not signals. Stablecoin list is explicit, not exhaustive. XRP/XPR excluded."}

def assess(result):
    verdict={}
    for name,p in result["results"].items():
        periods=[p[k] for k in ("development","validation","holdout") if k in p]
        if min(x["trades"] for x in periods)<10 or sum(x["trades"] for x in periods)<40:
            label="INSUFFICIENT_TRADES"
        elif min(x["net_return_pct"] for x in periods)<=0:
            label="REJECT_NONPOSITIVE_SAMPLE"
        elif max(x["max_drawdown_pct"] for x in periods)>5:
            label="REJECT_DRAWDOWN"
        else:
            label="FURTHER_FORWARD_VALIDATION_ONLY"
        verdict[name]=label
    return verdict

def self_test():
    sample={"count":5,"as_of_ms":1,"tickers":[
        {"symbol":"BTC-EUR","spread_bps":2,"quote_volume_24h":200000,"change_24h_pct":1},
        {"symbol":"XRP-USD","spread_bps":1,"quote_volume_24h":900000,"change_24h_pct":1},
        {"symbol":"ETH-USD","spread_bps":4,"quote_volume_24h":200000,"change_24h_pct":-2},
        {"symbol":"ABC-USD","spread_bps":21,"quote_volume_24h":200000,"change_24h_pct":3},
        {"symbol":"USDC-EUR","spread_bps":1,"quote_volume_24h":200000,"change_24h_pct":0.1}]}
    assert [r["symbol"] for r in shortlist(sample)["candidates"]]==["BTC-EUR","ETH-USD"]
    p={"net_return_pct":1,"trades":3,"max_drawdown_pct":1}
    assert assess({"results":{"trend":{"development":p,"holdout":p}}})["trend"]=="INSUFFICIENT_TRADES"
