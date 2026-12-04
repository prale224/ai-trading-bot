"""Broader anonymous public-market replication, no account or real orders.
Pre-fixed expansion to distinct USD/USDC pairs, excluding previously studied
EUR bases for additional coverage rather than return selection.
Same unoptimized 5/20/60-day model. Three disjoint 56-day blocks.
"""
import argparse, importlib.util, json, statistics
from pathlib import Path
spec=importlib.util.spec_from_file_location("public_universe",Path(__file__).with_name("public-universe-trend-study.py"))
u=importlib.util.module_from_spec(spec);spec.loader.exec_module(u)
D=u.D; END=u.END; EARLY=u.START-56*D; MID1=u.START; MID2=u.MID
u.LOWER=EARLY-u.model.WARM
PREVIOUS_BASES={"BTC","ETH","SOL","SUI","DOGE","HYPE","PEPE","ADA","ICP","AVAX","XLM","LTC","BNB","RARE"}
CAPS={"USD":24,"USDC":8}
def select(market):
    selected=[];eligible_counts={};covered=set(PREVIOUS_BASES)
    for quot,cap in CAPS.items():
        eligible=[v for v in market.values() if v["quote"]==quot and v["base"] not in u.STABLE and v["base"] not in PREVIOUS_BASES
                   and v["quote_volume_24h"]>=25000 and v["spread"]<=.0035]
        eligible.sort(key=lambda v:(-v["quote_volume_24h"],v["symbol"]))
        eligible_counts[quot]=len(eligible)
        picked=0
        for v in eligible:
            if v["base"] in covered:continue
            selected.append(v["symbol"]);covered.add(v["base"]);picked+=1
            if picked==cap:break
    return selected,eligible_counts

def evaluate(s):
    daily,info=u.bars(s)
    periods=[]
    for label,a,b in (("early",EARLY,MID1),("middle",MID1,MID2),("recent",MID2,END)):
        missing=sum(t not in daily for t in range(a-u.model.WARM,b,D))
        zeros=sum(t in daily and daily[t][5]<=0 for t in range(a-u.model.WARM,b,D))
        if missing or zeros:periods.append({"status":"INCOMPLETE","missing_days":missing,"zero_volume_days":zeros});continue
        base=u.model.ensemble(daily,a,b,u.COSTS[0]);stress=u.model.ensemble(daily,a,b,u.COSTS[1])
        # Keep compact public aggregate evidence, no trade signals.
        periods.append({"status":"COMPLETE","base_net_pct":base["net_pct"],"stress_net_pct":stress["net_pct"],
            "hold_stress_pct":stress["hold_net_pct"],"stress_closed_cycles":stress["closed_cycles"],
            "stress_drawdown_pct":stress["max_adverse_drawdown_pct"]})
    return {**info,"periods":periods}

def selftest():
    u.selftest()
    m={}
    for s,v in (("AAA/USD",60000),("AAA/USDC",70000),("BBB/USDC",60000),("BTC/USD",900000),("CCC/USD",100)):
        b,q=s.split("/");m[s]={"symbol":s,"base":b,"quote":q,"quote_volume_24h":v,"spread":.001}
    a,c=select(m)
    assert a==["AAA/USD","BBB/USDC"] and c=={"USD":1,"USDC":2}
    print("Expansion: distinct base assets, same frozen model and costs")
def main():
    p=argparse.ArgumentParser();p.add_argument("--selftest",action="store_true");p.add_argument("--output");a=p.parse_args()
    if a.selftest:return selftest()
    if not a.output:p.error("output required")
    cfg=u.get("1.0/public/configuration/pairs?region=EEA");ticker=u.get("1.0/public/tickers?region=EEA")
    market,_,universe=u.screen(cfg,ticker)
    selected,eligible=select(market)
    out={"paper_only":True,"real_orders":0,"version":"public-expanded-usd-donchian-v1",
       "snapshot_utc":u.iso(int(ticker["metadata"]["timestamp"])/1000),
       "universe":{"total_tickers":universe["ticker_count"],"valid_active_except_xrp":universe["valid_active_pairs_excl_xrp"],
        "quotes":universe["quote_currency_counts"],"eligible_before_dedup":eligible,"selected":selected,"caps":CAPS,
        "not_selected_previous_eur_bases":sorted(PREVIOUS_BASES)},
       "spec":{"windows_days":u.model.WINDOWS,"modeled_costs_per_side":u.COSTS,
        "periods":[[u.iso(x),u.iso(y)] for x,y in ((EARLY,MID1),(MID1,MID2),(MID2,END))],
        "filter":"min 25k quote units 24h, spread <=0.35%, current liquidity, no XRP/stable base, distinct base"},
       "results":{},"aggregates":{}}
    print("SCREEN "+json.dumps(out["universe"]),flush=True)
    for s in selected:
        try:r=evaluate(s)
        except Exception as e:r={"error":type(e).__name__+": "+str(e)[:120]}
        out["results"][s]=r
        print(s+" "+json.dumps(r,separators=(",",":")),flush=True)
    for quote in CAPS:
        group=[s for s in selected if s.endswith("/"+quote)]
        agg=[]
        for i in range(3):
            rr=[out["results"][s]["periods"][i] for s in group if "periods" in out["results"][s] and out["results"][s]["periods"][i]["status"]=="COMPLETE"]
            agg.append({"selected":len(group),"complete":len(rr),"positive":sum(x["stress_net_pct"]>0 for x in rr),
             "mean_net_pct":round(statistics.fmean(x["stress_net_pct"] for x in rr),6) if rr else None,
             "mean_hold_pct":round(statistics.fmean(x["hold_stress_pct"] for x in rr),6) if rr else None,
             "closed_cycles":sum(x["stress_closed_cycles"] for x in rr)})
        out["aggregates"][quote]=agg
    complete=[s for s in selected if "periods" in out["results"][s] and all(x["status"]=="COMPLETE" for x in out["results"][s]["periods"])]
    out["positive_all_three"]=[s for s in complete if all(x["stress_net_pct"]>0 for x in out["results"][s]["periods"])]
    out["positive_recent_two"]=[s for s in complete if all(x["stress_net_pct"]>0 for x in out["results"][s]["periods"][1:])]
    out["complete_all_three"]=len(complete)
    out["limitations"]=["Present-day liquidity selects surviving markets retrospectively. Multiple comparisons; positive history does not qualify financial decisions.",
     "No actual execution, user holdings, account-specific costs, or trading connection. USD and USDC kept separate. No borrowing."]
    Path(a.output).write_text(json.dumps(out,indent=2)+"\n")
    print("USD_UNIVERSE_RESULT="+json.dumps(out,separators=(",",":")),flush=True)
if __name__=="__main__":main()
