"""Forward-only adaptive strategy research. No live orders or account access."""
import json
import math
import sqlite3
import time
from pathlib import Path
from statistics import median
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import urlencode
import re
import yarvis_learning
import yarvis_patterns
import yarvis_scalp
import yarvis_opportunity
from yarvis_research import STABLE, PROTECTED

INITIAL=100.0
FEE=.0009
SLIPPAGE=.0005
NAMES=("early_momentum","relative_strength","recovery","range_reversal")
REENTRY="early_momentum_reentry_confirmed"
RULES={"early_momentum":(.03,.015,120),"relative_strength":(.015,.008,90),"recovery":(.02,.012,120),"range_reversal":(.008,.006,60)}
def portfolio():
    return {"cash":INITIAL,"open":{},"pending":None,"trades":0,"wins":0,"net":0.0,"peak":INITIAL,"drawdown":0.0,"gaps":0,"day":"","day_start":INITIAL,"recent":[],"regimes":{},"rejections":{}}
def fresh():
    return {"stamp":0,"regime":"UNKNOWN","cycles":0,"scanned":0,"strategies":{name:portfolio() for name in NAMES},"candidates":{}}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def public_get(path,params):
    req=Request("https://revx.revolut.com/api/"+path+"?"+urlencode(params),headers={"Accept":"application/json"})
    with build_opener(NoRedirect()).open(req,timeout=4) as res:
        value=json.loads(res.read(500000))
    meta=value["metadata"]
    age=time.time()*1000-int(meta["timestamp"])
    if meta.get("region")!="EEA" or not -5000<=age<=120000:
        raise ValueError("REGION_OR_STALE")
    return value["data"]

def confirmation(symbol,stamp):
    if not re.fullmatch(r"[A-Z0-9]{1,20}-(USD|EUR)",symbol): raise ValueError("INVALID_SYMBOL")
    end=stamp//300000*300000
    candles=public_get("1.0/public/candles/"+symbol,{"interval":5,"since":end-22*300000,"until":end,"region":"EEA"})
    by={int(r["start"]):r for r in candles if int(r["start"])<end}
    seq=[by[end-i*300000] for i in range(21,0,-1)]
    pattern_data={"patterns":yarvis_patterns.detect(seq),"pattern_candle_ms":end-300000}
    vols=[float(r["volume"])*float(r["close"]) for r in seq]
    if not all(math.isfinite(v) and v>=0 for v in vols): raise ValueError("BAD_VOLUME")
    baseline=median(vols[:-1])
    ratio=vols[-1]/baseline if baseline>0 else None
    if ratio is None or baseline<50 or vols[-1]<250 or ratio<1.5 or float(seq[-1]["close"])<=float(seq[-1]["open"]):
        return {"ok":False,"reason":"VOLUME_NOT_CONFIRMED","volume_ratio":round(ratio,3) if ratio is not None else None,**pattern_data}
    time.sleep(1.05)
    book=public_get("2.0/public/order-book/"+symbol,{"limit":20,"region":"EEA"})
    sides=[]
    for side in ("bids","asks"):
        levels=[(float(x["price"]),float(x["quantity"])) for x in book[side]]
        if not levels or not all(math.isfinite(p) and math.isfinite(q) and p>0 and q>0 for p,q in levels): raise ValueError("BAD_BOOK")
        best=max(p for p,q in levels) if side=="bids" else min(p for p,q in levels)
        depth=sum(p*q for p,q in levels if abs(p/best-1)<=.005)
        sides.append((best,depth))
    (bid,bd),(ask,ad)=sides
    if bid>ask: raise ValueError("CROSSED_BOOK")
    spread=(ask-bid)/((bid+ask)/2)*10000
    share=bd/(bd+ad) if bd+ad else 0
    return {"ok":min(bd,ad)>=500 and spread<=30 and share>=.52,"reason":"BOOK_CHECK","volume_ratio":round(ratio,3),"book_spread_bps":round(spread,3),"bid_share":round(share,3),"bid_depth":round(bd,2),"ask_depth":round(ad,2),"book_ask":ask,**pattern_data}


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
        if base in (STABLE|PROTECTED|{"BTC","XRP","XPR"}) or quote not in {"EUR","USD"} or r.get("excluded_from_strategy") or r.get("volume_estimated"): continue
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
            found[k].append({"symbol":symbol,"score":round(score,6),"change_pct":round(change*100,3),"relative_pct":round(rel*100,3),"spread_bps":spread,"minute_volatility":median([abs(pct(b,a)) for a,b in zip(ps,ps[1:])])})
    return regime,{k:sorted(v,key=lambda x:(-x["score"],x["spread_bps"]))[:10] for k,v in found.items()},count

def reentry_status(s,symbol,stamp,ask):
    """Return NORMAL, REENTRY or BLOCKED; one retry per stopped trade."""
    base=symbol.split("-")[0]
    last=next((x for x in reversed(s["recent"]) if x["symbol"].split("-")[0]==base),None)
    if not last or stamp-last["exit_ms"]>=1800000: return "NORMAL"
    if (stamp-last["exit_ms"]>=300000 and last["symbol"]==symbol
            and last["reason"]=="STOP" and not last.get("reentry")
            and (last.get("entry_ask") or 0)>0 and ask>=last["entry_ask"]):
        return "REENTRY"
    return "BLOCKED"

def advance(state,history,checks=None):
    stamp,now=history[-1]
    if stamp<=state["stamp"]: return
    gap=bool(state["stamp"] and stamp-state["stamp"]>150000)
    regime,found,count=screen(history)
    state.update(stamp=stamp,regime=regime,cycles=state["cycles"]+1,scanned=count,candidates=found,confirmations=checks or {})
    day=time.strftime("%Y-%m-%d",time.gmtime(stamp/1000))
    for name,s in state["strategies"].items():
        verified=name.endswith("_confirmed")
        base_name="early_momentum" if name==REENTRY else name.removesuffix("_confirmed")
        target,stop,minutes=RULES[base_name]
        for symbol,p in list(s["open"].items()):
            r=now.get(symbol)
            if gap or not r: p["gap"]=True
            if not r: continue
            value=p["units"]*r["bid"]*(1-FEE-SLIPPAGE)
            change=value/p["cost"]-1
            ptarget=p.get("target",target); pstop=p.get("stop",stop)
            p["best"]=max(p.get("best",change),change)
            p["worst"]=min(p.get("worst",change),change)
            trail=verified and p["best"]>=ptarget*.65 and change<=p["best"]-pstop*.7
            reason="GAP" if p["gap"] else "TARGET" if change>=ptarget else "STOP" if change<=-pstop else "TRAIL" if trail else "TIME" if stamp-p["stamp"]>=minutes*60000 else None
            if not reason: continue
            pnl=value-p["cost"]
            s["cash"]+=value
            s["trades"]+=1
            s["wins"]+=int(pnl>0)
            s["net"]+=pnl
            s["gaps"]+=int(p["gap"])
            bucket=s["regimes"].setdefault(p["regime"],{"trades":0,"net":0.0,"gaps":0})
            bucket["trades"]+=1; bucket["net"]+=pnl; bucket["gaps"]+=int(p["gap"])
            s["recent"]=(s["recent"]+[{"symbol":symbol,"entry_ms":p["stamp"],"exit_ms":stamp,"net":round(pnl,6),"reason":reason,"regime":p["regime"],"entry_ask":p.get("entry_ask"),"reentry":p.get("reentry",False),"mfe_pct":round(p["best"]*100,4),"mae_pct":round(p["worst"]*100,4),"net_pct":round(change*100,4),"duration_minutes":round((stamp-p["stamp"])/60000,2),"diagnostic_coverage":"FULL_FROM_ENTRY" if p.get("audit") else "PARTIAL_LEGACY"}])[-100:]
            del s["open"][symbol]
        equity=s["cash"]+sum(p["units"]*now[k]["bid"]*(1-FEE-SLIPPAGE) if k in now else p["cost"] for k,p in s["open"].items())
        s["peak"]=max(s["peak"],equity)
        s["drawdown"]=max(s["drawdown"],1-equity/s["peak"])
        if day!=s["day"]: s["day"]=day; s["day_start"]=equity
        blocked=equity<=s["day_start"]*.98 or s["drawdown"]>=.08 or regime=="WARMUP"
        pending=s["pending"]; s["pending"]=None
        if pending and not blocked and not gap and 0<stamp-pending["stamp"]<=150000 and len(s["open"])<3:
            symbol=pending["symbol"]; r=now.get(symbol)
            spread_limit=30 if verified else 40
            stable_price=not verified or (r and pending["ask"]*.998<=r["ask"]<=pending["ask"]*1.003)
            if r and stable_price and symbol not in s["open"] and not any(k.split("-")[0]==symbol.split("-")[0] for k in s["open"]) and (r.get("spread_bps") is not None and 0<=r["spread_bps"]<=spread_limit) and r["ask"]<=pending["ask"]*1.005:
                amount=min(s["cash"],equity*.1)
                if amount>=5:
                    s["cash"]-=amount
                    s["open"][symbol]={"cost":amount,"units":amount/(r["ask"]*(1+FEE+SLIPPAGE)),"stamp":stamp,"regime":pending["regime"],"gap":False,"target":pending.get("target",target),"stop":pending.get("stop",stop),"entry_ask":r["ask"],"reentry":pending.get("reentry",False),"audit":True}
        if not blocked and not gap and len(s["open"])<3:
            held={k.split("-")[0] for k in s["open"]}
            for c in found.get(base_name,[]):
                symbol=c["symbol"]
                if symbol.split("-")[0] in held: continue
                retry=False
                if name==REENTRY:
                    status=reentry_status(s,symbol,stamp,now[symbol]["ask"])
                    if status=="BLOCKED": continue
                    retry=status=="REENTRY"
                elif any(x["symbol"].split("-")[0]==symbol.split("-")[0] and stamp-x["exit_ms"]<1800000 for x in s["recent"]): continue
                if verified:
                    proof=(checks or {}).get(symbol,{})
                    if not proof.get("ok") or c["spread_bps"]>30 or abs(proof.get("book_ask",0)/now[symbol]["ask"]-1)>.003:
                        reason=proof.get("reason","NOT_CHECKED")
                        s["rejections"][reason]=s["rejections"].get(reason,0)+1
                        continue
                    dstop=max(.009,min(.025,4*c["minute_volatility"]))
                    dtarget=max(2*dstop,target)
                    s["pending"]={"symbol":symbol,"stamp":stamp,"ask":now[symbol]["ask"],"regime":regime,"stop":dstop,"target":dtarget,"reentry":retry}
                else:
                    s["pending"]={"symbol":symbol,"stamp":stamp,"ask":now[symbol]["ask"],"regime":regime}
                break

def db():
    if not Path("/var/data").is_dir(): raise RuntimeError("PERSISTENT_DISK_REQUIRED")
    conn=sqlite3.connect("/var/data/yarvis_adaptive_v1.sqlite3",timeout=8)
    conn.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)")
    return conn

def public_research_snapshot(history,regime):
    """Bounded public quotes for independent timestamped forecast research."""
    history=list(history)
    stamp,now=history[-1]
    old={}
    for minutes in (1,5,15):
        target=stamp-minutes*60000
        earlier=[(t,m) for t,m in history[:-1] if abs(t-target)<=30000]
        if earlier:old[minutes]=min(earlier,key=lambda p:abs(p[0]-target))[1]
    rows=[]
    for symbol,r in now.items():
        if not symbol.endswith("-EUR") or symbol.split("-")[0] in STABLE|PROTECTED|{"XRP","XPR"}:continue
        if r.get("excluded_from_strategy") or r.get("volume_estimated"):continue
        try:
            bid,ask,mid,spread,volume=(r[k] for k in ("bid","ask","mid","spread_bps","quote_volume_24h"))
            if not all(math.isfinite(x) for x in (bid,ask,mid,spread,volume)) or not 0<bid<=ask or mid<=0 or not 0<=spread<=30 or volume<100000:continue
        except (TypeError,KeyError):continue
        item=dict(symbol=symbol,bid=bid,ask=ask,spread_bps=spread,quote_volume_24h=volume)
        for minutes in (1,5,15):
            prev=old.get(minutes,{}).get(symbol,{}).get("mid")
            item["ret_"+str(minutes)+"m_pct"]=round(100*(mid/prev-1),5) if isinstance(prev,(int,float)) and math.isfinite(prev) and prev>0 else None
        rows.append(item)
    rows.sort(key=lambda r:(-r["quote_volume_24h"],r["symbol"]))
    return dict(mode="RESEARCH_ONLY",source="REVOLUT_PUBLIC_EEA",as_of_ms=stamp,regime=regime,eligible_count=len(rows),quotes=rows[:40])

def cycle(history):
    regime,found,_=screen(history)
    # At most two distinct candidates per minute; no private credentials.
    selected=[]
    # Rotate priority, and do not let an ineligible top candidate hide the next one.
    offset=(history[-1][0]//60000)%len(NAMES)
    for k in NAMES[offset:]+NAMES[:offset]:
        for c in found.get(k,[]):
            if c["spread_bps"]<=30 and c["symbol"] not in selected:
                selected.append(c["symbol"])
                break
    # Fill spare confirmation slots with rotating liquid pairs, independent of momentum.
    pool=sorted(k for k,r in history[-1][1].items() if k.endswith(("-EUR","-USD")) and k.split("-")[0] not in STABLE|PROTECTED|{"BTC","XRP","XPR"} and not r.get("excluded_from_strategy") and not r.get("volume_estimated") and (r.get("quote_volume_24h") or 0)>=100000 and r.get("spread_bps") is not None and 0<=r["spread_bps"]<=30)
    if pool:
        start=(history[-1][0]//60000)%len(pool)
        for k in pool[start:]+pool[:start]:
            if len(selected)>=2:break
            if k not in selected:selected.append(k)
    # Reserve one of the two existing request slots for rotating eligible EUR pairs.
    eur_pool=[k for k in pool if k.endswith("-EUR")]
    if eur_pool:
        preferred=eur_pool[(history[-1][0]//60000)%len(eur_pool)]
        if preferred not in selected[:2]:
            selected=[preferred]+selected[:1]
    checks={}
    if selected: time.sleep(1.05)
    for symbol in selected[:2]:
        try:
            checks[symbol]=confirmation(symbol,history[-1][0])
        except Exception:
            checks[symbol]={"ok":False,"reason":"PUBLIC_DATA_UNAVAILABLE"}
        time.sleep(1.05)
    conn=db()
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            row=conn.execute("SELECT payload FROM state WHERE id=1").fetchone()
            state=json.loads(row[0]) if row else fresh()
            for name in NAMES:
                state["strategies"].setdefault(name+"_confirmed",portfolio())
            state["strategies"].setdefault(REENTRY,portfolio())
            advance(state,history,checks)
            yarvis_patterns.advance(state,history[-1][0],history[-1][1],checks,regime)
            yarvis_scalp.advance(state,history[-1][0],history[-1][1],checks,regime,history)
            yarvis_opportunity.advance(state,history[-1][0],history[-1][1],checks,yarvis_scalp.quote_signals(list(history)),regime)
            conn.execute("INSERT OR REPLACE INTO state(id,payload) VALUES(1,?)",(json.dumps(state,allow_nan=False),))
        yarvis_learning.maybe_start(screen)
        # Aggregate paper diagnostics only; never credentials or account balances.
        if state["cycles"]%5==0:
            s=yarvis_scalp.report(state)
            summary={k:{"closed":v["closed"],"wins":v["wins"],"open":v["open"],"net":v["net_realized_eur"],"hour":v["closed_last_hour"],"target_hits":v.get("recent_statistics",{}).get("target_hits"),"own_target_hits":v.get("recent_statistics",{}).get("own_target_hits"),"observed_half_percent_peak":v.get("recent_statistics",{}).get("observed_half_percent_peak"),"profit_factor":v.get("recent_statistics",{}).get("profit_factor"),"gaps":v["gap_trades"]} for k,v in s["portfolios"].items()}
            print("YARVIS_SCALP_PAPER: "+json.dumps(summary,separators=(",",":")),flush=True)
            audit=yarvis_opportunity.report(state)
            print("YARVIS_OPPORTUNITY: "+json.dumps({k:v for k,v in audit.items() if k not in {"recent","note"}},separators=(",",":")),flush=True)
            print("YARVIS_PUBLIC_RESEARCH: "+json.dumps(public_research_snapshot(history,regime),separators=(",",":"),allow_nan=False),flush=True)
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
        ranking.append({"strategy":name,"closed_trades":v["trades"],"net_pnl_virtual":round(v["net"],6),"win_rate_pct":round(100*v["wins"]/v["trades"],2) if v["trades"] else None,"max_drawdown_pct":round(v["drawdown"]*100,3),"gap_trades":v["gaps"],"open_count":len(v["open"]),"regimes":v["regimes"],"recent":v["recent"][-10:],"qualification":"RESEARCH_ONLY","rejections":v.get("rejections",{}),"variant":"REENTRY_EXPERIMENT" if name==REENTRY else "CONFIRMED" if name.endswith("_confirmed") else "BASELINE"})
    age=round((time.time()*1000-s["stamp"])/1000,1) if s["stamp"] else None
    return {"mode":"PAPER_ONLY","version":8,"opportunity_audit":yarvis_opportunity.report(s),"scalp_research":yarvis_scalp.report(s),"pattern_research":yarvis_patterns.report(s),"learning":yarvis_learning.report(),"as_of_ms":s["stamp"],"age_seconds":age,"status":"STALE" if age is not None and age>150 else s["regime"],"cycles":s["cycles"],"eligible_pairs":s["scanned"],"starting_virtual_units_per_strategy":INITIAL,"ranking":sorted(ranking,key=lambda x:-x["net_pnl_virtual"]),"confirmations":s.get("confirmations",{}) if age is not None and age<=150 else {},"candidates":s["candidates"] if age is not None and age<=150 else {},"note":"Independent virtual portfolios. Net realized P/L in normalized quote units, not euros or actual funds. Next snapshot entries, bid/ask and assumed fees/slippage, no depth/fill validation; gap exits are flagged. Ranking is descriptive, not evidence of profitability. Confirmed variants require closed 5-minute volume and fresh regional order-book checks, use adaptive stops and trailing exits; baseline results retained. Reentry experiment permits one confirmed reclaim after a stop within 5–30 minutes. Confirmation selection rotates; results before and after the change are not directly comparable. No live orders."}

def self_test():
    yarvis_learning.self_test()
    yarvis_patterns.self_test()
    yarvis_scalp.self_test()
    yarvis_opportunity.self_test()
    r=dict(bid=100.,ask=100.1,mid=100.05,spread_bps=10.,quote_volume_24h=200000.)
    sample=public_research_snapshot([(100000000,{"ABC-EUR":r,"XRP-EUR":r})],"RANGE")
    assert sample["eligible_count"]==1 and sample["quotes"][0]["ret_5m_pct"] is None and sample["quotes"][0]["symbol"]=="ABC-EUR"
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
    # Explicitly test that missing confirmation cannot create a pending entry.
    h=deque(maxlen=32); s=fresh()
    s["strategies"]["early_momentum_confirmed"]=portfolio()
    for i in range(16):
        h.append((200000000+i*60000,{"BTC-USD":row(100),"ABC-USD":row(100 if i<15 else 103)}))
        advance(s,h,{})
    a=s["strategies"]["early_momentum_confirmed"]
    assert a["pending"] is None and a["rejections"].get("NOT_CHECKED",0)>0
    h.append((200000000+16*60000,{"BTC-USD":row(100),"ABC-USD":row(103.2)}))
    advance(s,h,{"ABC-USD":{"ok":True,"book_ask":row(103.2)["ask"]}})
    assert a["pending"]["symbol"]=="ABC-USD" and a["pending"]["target"]>=2*a["pending"]["stop"]
    h.append((200000000+17*60000,{"BTC-USD":row(100),"ABC-USD":row(103.2)}))
    advance(s,h,{})
    assert "ABC-USD" in a["open"]
    h.append((200000000+18*60000,{"BTC-USD":row(100),"ABC-USD":row(109)}))
    advance(s,h,{})
    assert a["trades"]==1 and a["net"]>0


    # A stopped trade may be retried once, only after price reclaim and a cooldown.
    p=portfolio()
    p["recent"]=[{"symbol":"ABC-USD","exit_ms":1000000,"reason":"STOP","entry_ask":100,"reentry":False}]
    assert reentry_status(p,"ABC-USD",1299999,101)=="BLOCKED"
    assert reentry_status(p,"ABC-USD",1300000,99)=="BLOCKED"
    assert reentry_status(p,"ABC-USD",1300000,101)=="REENTRY"
    assert reentry_status(p,"ABC-EUR",1300000,101)=="BLOCKED"
    p["recent"][-1]["reentry"]=True
    assert reentry_status(p,"ABC-USD",1300000,101)=="BLOCKED"
    assert reentry_status(p,"ABC-USD",2800000,101)=="NORMAL"
