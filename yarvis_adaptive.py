"""Forward-only adaptive strategy research. No live orders or account access."""
import json
import math
import sqlite3
import time
from pathlib import Path
from statistics import median

INITIAL=100.0
FEE=.0009
SLIPPAGE=.0005
NAMES=("early_momentum","relative_strength","recovery","range_reversal")
RULES={"early_momentum":(.03,.015,120),"relative_strength":(.015,.008,90),"recovery":(.02,.012,120),"range_reversal":(.008,.006,60)}
def fresh():
    return {"stamp":0,"regime":"UNKNOWN","cycles":0,"scanned":0,"strategies":{name:{"cash":INITIAL,"open":{},"pending":None,"trades":0,"wins":0,"net":0.0,"peak":INITIAL,"drawdown":0.0,"gaps":0,"day":"","day_start":INITIAL,"recent":[],"regimes":{}} for name in NAMES},"candidates":{}}

def pct(a,b):
    return a/b-1

def screen(history):
    history=list(history)
    if len(history)<16 or history[-1][0]-history[0][0]<900000:
        return "WARMUP",{},0
    stamp,now=history[-1]
    prior=[(t,m) for t,m in history[:-1] if 900000<=stamp-t<=1020000]
    if not prior: return "WARMUP",{},0
    t,old=prior[-1]
    window=[m for s,m in history if t<=s<stamp]
    btc=[pct(now[k]["mid"],old[k]["mid"]) for k in ("BTC-EUR","BTC-USD") if k in now and k in old and old[k]["mid"]>0]
    if not btc: return "WARMUP",{},0
    market=median(btc)
    regime="UP" if market>.004 else "DOWN" if market<-.004 else "RANGE"
    found={k:[] for k in NAMES}
    count=0
    for symbol,r in now.items():
        base,quote=symbol.split("-")
        if base in {"BTC","XRP","XPR"} or quote not in {"EUR","USD"} or r.get("excluded_from_strategy") or r.get("volume_estimated"): continue
        if not (r.get("quote_volume_24h") or 0)>=100000 or not 0<r.get("bid",0)<=r.get("ask",0): continue
        spread=r.get("spread_bps")
        if spread is None or not 0<=spread<=40: continue
        ps=[m[symbol]["mid"] for m in window if symbol in m and m[symbol]["mid"]>0]
        if len(ps)<12 or r["mid"]<=0: continue
        count+=1
        p=r["mid"]; low=min(ps); high=max(ps); change=pct(p,ps[0]); short=pct(p,ps[-min(5,len(ps))])
        rel=change-market; bounce=pct(p,low); width=pct(high,low)
        metrics={}
        if change>=.012 and p>high and short>.004: metrics["early_momentum"]=change+max(0,rel)
        if rel>=.009 and change>=.004 and p>=high*.998 and short>0: metrics["relative_strength"]=rel
        if pct(low,ps[0])<=-.012 and bounce>=.008 and short>=.003: metrics["recovery"]=bounce
        if regime=="RANGE" and .012<=width<=.05 and bounce>=.002 and p<=low+(high-low)*.35 and short>0: metrics["range_reversal"]=pct(high,p)
        for k,score in metrics.items():
            found[k].append({"symbol":symbol,"score":round(score,6),"change_pct":round(change*100,3),"relative_pct":round(rel*100,3),"spread_bps":spread})
    return regime,{k:sorted(v,key=lambda x:(-x["score"],x["spread_bps"]))[:10] for k,v in found.items()},count

def advance(state,history):
    stamp,now=history[-1]
    if stamp<=state["stamp"]: return
    gap=bool(state["stamp"] and stamp-state["stamp"]>150000)
    regime,found,count=screen(history)
    state.update(stamp=stamp,regime=regime,cycles=state["cycles"]+1,scanned=count,candidates=found)
    day=time.strftime("%Y-%m-%d",time.gmtime(stamp/1000))
    for name,s in state["strategies"].items():
        target,stop,minutes=RULES[name]
        for symbol,p in list(s["open"].items()):
            r=now.get(symbol)
            if gap or not r: p["gap"]=True
            if not r: continue
            value=p["units"]*r["bid"]*(1-FEE-SLIPPAGE)
            change=value/p["cost"]-1
            reason="GAP" if p["gap"] else "TARGET" if change>=target else "STOP" if change<=-stop else "TIME" if stamp-p["stamp"]>=minutes*60000 else None
            if not reason: continue
            pnl=value-p["cost"]
            s["cash"]+=value
            s["trades"]+=1
            s["wins"]+=int(pnl>0)
            s["net"]+=pnl
            s["gaps"]+=int(p["gap"])
            bucket=s["regimes"].setdefault(p["regime"],{"trades":0,"net":0.0,"gaps":0})
            bucket["trades"]+=1; bucket["net"]+=pnl; bucket["gaps"]+=int(p["gap"])
            s["recent"]=(s["recent"]+[{"symbol":symbol,"entry_ms":p["stamp"],"exit_ms":stamp,"net":round(pnl,6),"reason":reason,"regime":p["regime"]}])[-100:]
            del s["open"][symbol]
        equity=s["cash"]+sum(p["units"]*now[k]["bid"]*(1-FEE-SLIPPAGE) if k in now else p["cost"] for k,p in s["open"].items())
        s["peak"]=max(s["peak"],equity)
        s["drawdown"]=max(s["drawdown"],1-equity/s["peak"])
        if day!=s["day"]: s["day"]=day; s["day_start"]=equity
        blocked=equity<=s["day_start"]*.98 or s["drawdown"]>=.08 or regime=="WARMUP"
        pending=s["pending"]; s["pending"]=None
        if pending and not blocked and not gap and 0<stamp-pending["stamp"]<=150000 and len(s["open"])<3:
            symbol=pending["symbol"]; r=now.get(symbol)
            if r and symbol not in s["open"] and not any(k.split("-")[0]==symbol.split("-")[0] for k in s["open"]) and (r.get("spread_bps") is not None and 0<=r["spread_bps"]<=40) and r["ask"]<=pending["ask"]*1.005:
                amount=min(s["cash"],equity*.1)
                if amount>=5:
                    s["cash"]-=amount
                    s["open"][symbol]={"cost":amount,"units":amount/(r["ask"]*(1+FEE+SLIPPAGE)),"stamp":stamp,"regime":pending["regime"],"gap":False}
        if not blocked and len(s["open"])<3:
            held={k.split("-")[0] for k in s["open"]}
            for c in found.get(name,[]):
                symbol=c["symbol"]
                if symbol.split("-")[0] in held: continue
                if any(x["symbol"].split("-")[0]==symbol.split("-")[0] and stamp-x["exit_ms"]<1800000 for x in s["recent"]): continue
                s["pending"]={"symbol":symbol,"stamp":stamp,"ask":now[symbol]["ask"],"regime":regime}
                break

def db():
    if not Path("/var/data").is_dir(): raise RuntimeError("PERSISTENT_DISK_REQUIRED")
    conn=sqlite3.connect("/var/data/yarvis_adaptive_v1.sqlite3",timeout=8)
    conn.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)")
    return conn

def cycle(history):
    conn=db()
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            row=conn.execute("SELECT payload FROM state WHERE id=1").fetchone()
            state=json.loads(row[0]) if row else fresh()
            advance(state,history)
            conn.execute("INSERT OR REPLACE INTO state(id,payload) VALUES(1,?)",(json.dumps(state,allow_nan=False),))
        return state
    finally:
        conn.close()

def report():
    conn=db()
    try:
        row=conn.execute("SELECT payload FROM state WHERE id=1").fetchone()
        s=json.loads(row[0]) if row else fresh()
    finally: conn.close()
    ranking=[]
    for name,v in s["strategies"].items():
        ranking.append({"strategy":name,"closed_trades":v["trades"],"net_pnl_virtual":round(v["net"],6),"win_rate_pct":round(100*v["wins"]/v["trades"],2) if v["trades"] else None,"max_drawdown_pct":round(v["drawdown"]*100,3),"gap_trades":v["gaps"],"open_count":len(v["open"]),"regimes":v["regimes"],"recent":v["recent"][-10:],"qualification":"RESEARCH_ONLY"})
    age=round((time.time()*1000-s["stamp"])/1000,1) if s["stamp"] else None
    return {"mode":"PAPER_ONLY","version":1,"as_of_ms":s["stamp"],"age_seconds":age,"status":"STALE" if age is not None and age>150 else s["regime"],"cycles":s["cycles"],"eligible_pairs":s["scanned"],"starting_virtual_units_per_strategy":INITIAL,"ranking":sorted(ranking,key=lambda x:-x["net_pnl_virtual"]),"candidates":s["candidates"] if age is not None and age<=150 else {},"note":"Independent virtual portfolios. Net realized P/L in normalized quote units, not euros or actual funds. Next snapshot entries, bid/ask and assumed fees/slippage, no depth/fill validation; gap exits are flagged. Ranking is descriptive, not evidence of profitability. No live orders."}

def self_test():
    from collections import deque
    h=deque(maxlen=32); s=fresh()
    def row(p):
        return {"mid":p,"bid":p*.999,"ask":p*1.001,"spread_bps":20,"quote_volume_24h":200000}
    for i in range(16):
        h.append((100000000+i*60000,{"BTC-USD":row(100),"ABC-USD":row(100 if i<15 else 103),"XRP-USD":row(100 if i<15 else 110)}))
        advance(s,h)
    a=s["strategies"]["early_momentum"]
    assert a["pending"]["symbol"]=="ABC-USD" and not a["open"]
    h.append((100000000+16*60000,{"BTC-USD":row(100),"ABC-USD":row(103)}))
    advance(s,h)
    assert "ABC-USD" in a["open"]
    h.append((100000000+17*60000,{"BTC-USD":row(100),"ABC-USD":row(108)}))
    advance(s,h)
    assert a["trades"]==1 and a["net"]>0
    assert all("XRP-USD" not in v["open"] for v in s["strategies"].values())
