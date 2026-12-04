"""Finish remaining liquidity-qualified public instruments, no personal data.
New snapshot, same fixed windows, rules and costs, no duplicates from first test.
"""
import importlib.util, json, argparse
from pathlib import Path
s=importlib.util.spec_from_file_location("expanded",Path(__file__).with_name("public-usd-universe-study.py"))
m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
previous={"NEAR","STRK","ALGO","ENA","LINK","AAVE","WLD","PUMP","QNT","INJ","POND","UNI","APT","HBAR","ONDO","BCH","FET","JUP","DOT","TRX","SHIB","DASH","ARB","ATOM"}
m.PREVIOUS_BASES |= previous
m.CAPS={"USD":12,"USDC":8}
def main():
    p=argparse.ArgumentParser();p.add_argument("--selftest",action="store_true");p.add_argument("--output");a=p.parse_args()
    if a.selftest:
        assert "STRK" in m.PREVIOUS_BASES
        m.u.selftest()
        print("Distinct residual market screen verified")
        return
    if not a.output:p.error("output required")
    cfg=m.u.get("1.0/public/configuration/pairs?region=EEA")
    tick=m.u.get("1.0/public/tickers?region=EEA")
    market,_,_=m.u.screen(cfg,tick)
    selected,eligible=m.select(market)
    out={"paper_only":True,"actual_orders":0,"version":"public-usd-residual-v1","snapshot_utc":m.u.iso(int(tick["metadata"]["timestamp"])/1000),
        "eligible_before_dedup":eligible,"selected":selected,"results":{}}
    for sym in selected:
        try:r=m.evaluate(sym)
        except Exception as e:r={"error":type(e).__name__+": "+str(e)[:120]}
        out["results"][sym]=r
    full=[s for s,r in out["results"].items() if "periods" in r and all(x["status"]=="COMPLETE" for x in r["periods"])]
    out["complete"]=len(full);out["positive_all_three"]=[s for s in full if all(x["stress_net_pct"]>0 for x in out["results"][s]["periods"])]
    out["positive_recent_two"]=[s for s in full if all(x["stress_net_pct"]>0 for x in out["results"][s]["periods"][1:])]
    out["limitation"]="New liquidity snapshot, not original exact remainder. No account, orders or current signals."
    Path(a.output).write_text(json.dumps(out,indent=2)+"\n")
    print("RESIDUAL_RESULT="+json.dumps(out,separators=(",",":")),flush=True)
if __name__=="__main__":main()
