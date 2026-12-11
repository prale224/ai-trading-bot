"""Research-only learning from archived public quotes; no account or order API."""
import gzip
import yarvis_ml_research
import json
import math
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path

PROFILES = (
    ("breakout_base","early_momentum",.03,.015,120,("UP","DOWN","RANGE"),40,False),
    ("breakout_selective","early_momentum",.03,.015,120,("UP","RANGE"),25,True),
    ("breakout_runner","early_momentum",.08,.025,240,("UP","RANGE"),30,True),
    ("strength_base","relative_strength",.015,.008,90,("UP","DOWN","RANGE"),40,False),
    ("strength_selective","relative_strength",.025,.012,120,("UP","RANGE"),25,True),
    ("recovery_base","recovery",.02,.012,120,("UP","DOWN","RANGE"),40,False),
    ("recovery_patient","recovery",.04,.02,180,("UP","RANGE"),30,True),
    ("range_base","range_reversal",.008,.006,60,("RANGE",),40,False),
    ("range_selective","range_reversal",.018,.009,90,("RANGE",),20,False),
)
# Independent, predeclared research inspired by Corbet et al. (2019)
# and Svogun/Bazan-Palomino (2022). Not a reproduction of their strategies.
SHORT_PROFILES=(
    ("ma_cross_5m","ma_cross",.006,.005,5,("UP","RANGE"),20,False),
    ("ma_cross_10m","ma_cross",.01,.006,10,("UP","RANGE"),20,False),
    ("channel_break_5m","channel_break",.006,.005,5,("UP","RANGE"),20,False),
    ("channel_break_10m","channel_break",.01,.006,10,("UP","RANGE"),20,False),
    ("ma_cross_2pct_10m","ma_cross",.02,.01,10,("UP","RANGE"),20,False),
    ("channel_break_2pct_10m","channel_break",.02,.01,10,("UP","RANGE"),20,False),
)
FEE=.0009
SLIPPAGE=.0005
INITIAL=100.0
LOCK=threading.Lock()
LAST_ATTEMPT=0
RUNNING=False

def valid_quote(r):
    try:
        return all(math.isfinite(r[k]) and r[k]>0 for k in ("bid","ask","mid")) and r["bid"]<=r["ask"]
    except (TypeError,KeyError):
        return False

def portfolio():
    return dict(cash=INITIAL,position=None,pending=None,closed=[],peak=INITIAL,drawdown=0.0,last_exit={})

def close(s,stamp,r,reason):
    p=s["position"]
    value=p["units"]*r["bid"]*(1-FEE-SLIPPAGE)
    net=value-p["cost"]
    s["cash"]+=value
    s["closed"].append(dict(symbol=p["symbol"],regime=p["regime"],entry_ms=p["stamp"],exit_ms=stamp,net=net,
        reason=reason,mfe_pct=100*p["best"],mae_pct=100*p["worst"],net_pct=100*net/p["cost"]))
    s["last_exit"][p["symbol"].split("-")[0]]=stamp
    s["position"]=None

def step(s,profile,stamp,now,regime,candidates,gap=False,final=False):
    _,kind,target,stop,minutes,regimes,spread,trail=profile
    p=s["position"]
    if p:
        r=now.get(p["symbol"])
        p["gap"] |= gap or not valid_quote(r)
        if valid_quote(r):
            change=p["units"]*r["bid"]*(1-FEE-SLIPPAGE)/p["cost"]-1
            p["best"]=max(p["best"],change); p["worst"]=min(p["worst"],change)
            reason=("GAP" if p["gap"] else "TARGET" if change>=target else "STOP" if change<=-stop
                else "TRAIL" if trail and p["best"]>=target*.5 and change<=p["best"]-stop*.7
                else "TIME" if stamp-p["stamp"]>=minutes*60000 else "WINDOW_END" if final else None)
            if reason: close(s,stamp,r,reason)
    pending=s["pending"]; s["pending"]=None
    if pending and not s["position"] and not gap and not final and regime in regimes:
        symbol=pending["symbol"]; r=now.get(symbol)
        if (valid_quote(r) and 0<stamp-pending["stamp"]<=150000 and
            r.get("spread_bps") is not None and 0<=r["spread_bps"]<=spread and
            pending["ask"]*.995<=r["ask"]<=pending["ask"]*1.005):
            amount=min(s["cash"],INITIAL*.1)
            if amount>=5:
                s["cash"]-=amount
                s["position"]=dict(symbol=symbol,stamp=stamp,regime=regime,cost=amount,
                    units=amount/(r["ask"]*(1+FEE+SLIPPAGE)),gap=False,best=0.0,worst=0.0)
    p=s["position"]
    equity=s["cash"]
    if p:
        r=now.get(p["symbol"])
        equity+=p["units"]*r["bid"]*(1-FEE-SLIPPAGE) if valid_quote(r) else p["cost"]
    s["peak"]=max(s["peak"],equity)
    s["drawdown"]=max(s["drawdown"],1-equity/s["peak"])
    if not gap and not final and not p and regime in regimes and s["drawdown"]<.08:
        for c in candidates.get(kind,[]):
            symbol=c["symbol"]; r=now.get(symbol)
            if symbol.split("-")[0] in {"XRP","XPR"}: continue
            if (valid_quote(r) and c["spread_bps"]<=spread and
                stamp-s["last_exit"].get(symbol.split("-")[0],0)>=1800000):
                s["pending"]=dict(symbol=symbol,stamp=stamp,ask=r["ask"])
                break

def metrics(s):
    trades=s["closed"]
    gains=sum(t["net"] for t in trades if t["net"]>0)
    losses=-sum(t["net"] for t in trades if t["net"]<0)
    reasons={}; regimes={}
    for t in trades:
        reasons[t["reason"]]=reasons.get(t["reason"],0)+1
        b=regimes.setdefault(t["regime"],{"trades":0,"net":0.0})
        b["trades"]+=1; b["net"]+=t["net"]
    return dict(trades=len(trades),net_return_pct=round(100*(gains-losses)/INITIAL,6),
        profit_factor=round(gains/losses,4) if losses>0 else None,
        max_drawdown_pct=round(s["drawdown"]*100,4),
        win_rate_pct=round(100*sum(t["net"]>0 for t in trades)/len(trades),2) if trades else None,
        gap_trades=reasons.get("GAP",0),unresolved_positions=int(s["position"] is not None),
        reasons=reasons,regimes=regimes,
        stopped_after_positive=sum(t["reason"]=="STOP" and t["mfe_pct"]>0 for t in trades),
        recent=trades[-5:])

def eligible(m,min_trades):
    return (m["trades"]>=min_trades and m["gap_trades"]==0 and m["unresolved_positions"]==0
        and m["net_return_pct"]>0 and (m["profit_factor"] is None or m["profit_factor"]>=1.2)
        and m["max_drawdown_pct"]<=3)

def short_screen(history,regime):
    # All features use available minute mids only. No fabricated candles or fills.
    from yarvis_research import STABLE, PROTECTED
    h=list(history)[-13:]
    out={"ma_cross":[],"channel_break":[]}
    if len(h)<13 or any(not 45000<=b[0]-a[0]<=90000 for a,b in zip(h,h[1:])):return out
    for symbol,r in h[-1][1].items():
        if not symbol.endswith("-EUR") or symbol.split("-")[0] in STABLE|PROTECTED|{"XRP","XPR"}:continue
        if not valid_quote(r) or r.get("excluded_from_strategy") or r.get("volume_estimated") or (r.get("quote_volume_24h") or 0)<100000:continue
        spread=r.get("spread_bps")
        if spread is None or not 0<=spread<=20:continue
        rows=[m.get(symbol) for _,m in h]
        if not all(valid_quote(x) for x in rows):continue
        ps=[x["mid"] for x in rows]
        fast=sum(ps[-3:])/3; slow=sum(ps[-12:])/12
        oldfast=sum(ps[-4:-1])/3; oldslow=sum(ps[-13:-1])/12
        momentum=ps[-1]/ps[-4]-1
        # Reject moves already extended by >1.5% over three minutes.
        if not .001<=momentum<=.015:continue
        cost=(r["ask"]/r["bid"])*(1+FEE+SLIPPAGE)/(1-FEE-SLIPPAGE)-1
        if oldfast<=oldslow and fast>slow:
            out["ma_cross"].append(dict(symbol=symbol,spread_bps=spread,score=momentum-cost))
        if ps[-1]>max(ps[-11:-1])*1.001 and fast>slow:
            out["channel_break"].append(dict(symbol=symbol,spread_bps=spread,score=momentum-cost))
    return {k:sorted(v,key=lambda x:-x["score"])[:5] for k,v in out.items()}

def phase(samples,profiles,screen):
    h=deque(maxlen=32); states={p[0]:portfolio() for p in profiles}
    prev=0
    for i,(stamp,now) in enumerate(samples):
        gap=bool(prev and stamp-prev>150000)
        if gap: h.clear()
        h.append((stamp,now)); prev=stamp
        regime,candidates,_=screen(h)
        if any(p[1] in {"ma_cross","channel_break"} for p in profiles):
            candidates={**candidates,**short_screen(h,regime)}
        for p in profiles:
            step(states[p[0]],p,stamp,now,regime,candidates,gap,i==len(samples)-1)
    return {k:metrics(v) for k,v in states.items()}

def learn(samples,screen,profiles=PROFILES):
    n=len(samples)
    if n<240: return {"status":"INSUFFICIENT_HISTORY","samples":n}
    a=n//2; b=3*n//4
    dev=phase(samples[:a],profiles,screen)
    passing=[p for p in profiles if eligible(dev[p[0]],10)]
    selected=max(passing,key=lambda p:dev[p[0]]["net_return_pct"],default=None)
    result=dict(status="NO_DEVELOPMENT_EDGE",samples=n,development=dev,selected=None,
        windows={"development":[samples[0][0],samples[a-1][0]],"validation":[samples[a][0],samples[b-1][0]],"holdout":[samples[b][0],samples[-1][0]]})
    if selected:
        name=selected[0]; result["selected"]=name
        val=phase(samples[a:b],(selected,),screen)[name]; result["validation"]=val
        result["status"]="VALIDATION_REJECTED"
        if eligible(val,5):
            hold=phase(samples[b:],(selected,),screen)[name]; result["holdout"]=hold
            result["status"]="FORWARD_PAPER_CANDIDATE" if eligible(hold,5) else "HOLDOUT_REJECTED"
    return result

def load_samples():
    from yarvis_archive import archive_db
    conn=archive_db()
    try:
        rows=conn.execute("SELECT payload FROM momentum_samples ORDER BY ts DESC LIMIT 1440").fetchall()
    finally: conn.close()
    out=[]
    for (payload,) in reversed(rows):
        m=json.loads(gzip.decompress(payload))
        if m.get("source")!="REVOLUT_PUBLIC_EEA": continue
        now={r["symbol"]:r for r in m["tickers"] if valid_quote(r)}
        out.append((m["as_of_ms"],now))
    return out

def db():
    if not Path("/var/data").is_dir(): raise RuntimeError("PERSISTENT_DISK_REQUIRED")
    conn=sqlite3.connect("/var/data/yarvis_learning_v1.sqlite3",timeout=8)
    conn.execute("CREATE TABLE IF NOT EXISTS reports (stamp INTEGER PRIMARY KEY,payload TEXT NOT NULL)")
    return conn

def report():
    try:
        conn=db()
        try: row=conn.execute("SELECT payload FROM reports ORDER BY stamp DESC LIMIT 1").fetchone()
        finally: conn.close()
        if row: return json.loads(row[0])
    except Exception: return {"status":"UNAVAILABLE","mode":"RESEARCH_ONLY"}
    return {"status":"NOT_RUN","mode":"RESEARCH_ONLY"}

def self_test():
    yarvis_ml_research.self_test()
    p=PROFILES[0]; s=portfolio()
    r=lambda price:dict(bid=price*.999,ask=price*1.001,mid=price,spread_bps=20)
    symbol="ABC-USD"; c={"early_momentum":[{"symbol":symbol,"spread_bps":20}]}
    step(s,p,100000000,{symbol:r(100)},"UP",c)
    assert s["pending"] and not s["position"]
    step(s,p,100060000,{symbol:r(100)},"UP",{})
    assert s["position"]
    step(s,p,100120000,{symbol:r(105)},"UP",{})
    assert metrics(s)["net_return_pct"]>0 and not eligible(metrics(s),10)
    s=portfolio()
    step(s,p,100000000,{symbol:r(100)},"UP",c)
    step(s,p,100240000,{symbol:r(100)},"UP",{},gap=True)
    assert not s["position"] and not s["pending"]
    assert learn([],lambda h:None)["status"]=="INSUFFICIENT_HISTORY"
    h=[(100000000+i*60000,{"ABC-EUR":dict(r(100 if i<12 else 101),quote_volume_24h=200000)}) for i in range(13)]
    assert short_screen(h,"RANGE")["channel_break"][0]["symbol"]=="ABC-EUR"
    assert not short_screen(h[:-2]+h[-1:],"RANGE")["channel_break"]

def worker(screen):
    global RUNNING
    try:
        self_test()
        samples=load_samples()
        data=learn(samples,screen)
        data["short_horizon_study"]=learn(samples,screen,SHORT_PROFILES)
        data["ml_study"]=yarvis_ml_research.study(samples)
        data["short_horizon_study"]["note"]="Independent EUR-only MA(3/12) crossover and 10-minute channel break hypotheses inspired by published research; fixed 5/10 minute exits, 0.6/1/2 percent targets. Same chronological gates, modeled costs, no evidence of real fills; one virtual position per profile. No orders."
        stamp=int(time.time()*1000)
        data.update(mode="RESEARCH_ONLY",version=2,as_of_ms=stamp,
            note="Historical minute quote replay, independent of live paper portfolios. Nine fixed profiles, chronological disjoint windows; no candle volume/order book or fill evidence. Repeated rolling windows are not independent. A candidate is not a live authorization. No orders.",
            thresholds={"development_trades":10,"validation_trades":5,"holdout_trades":5,"min_profit_factor":1.2,"max_drawdown_pct":3})
        conn=db()
        try:
            with conn:
                conn.execute("INSERT INTO reports VALUES(?,?)",(stamp,json.dumps(data,allow_nan=False)))
                conn.execute("DELETE FROM reports WHERE stamp NOT IN (SELECT stamp FROM reports ORDER BY stamp DESC LIMIT 30)")
        finally: conn.close()
        print("YARVIS_ML_STUDY: "+json.dumps(data["ml_study"],separators=(",",":")),flush=True)
        short=data["short_horizon_study"]
        compact={name:{k:m[k] for k in ("trades","net_return_pct","profit_factor","max_drawdown_pct","win_rate_pct")} for name,m in short.get("development",{}).items()}
        print("YARVIS_SHORT_STUDY: "+json.dumps({"status":short["status"],"samples":short["samples"],"development":compact,"selected":short.get("selected")},separators=(",",":")),flush=True)
        print("YARVIS_LEARNING: REPLAY_PASS status="+data["status"]+" samples="+str(data["samples"])+" short_status="+data["short_horizon_study"]["status"],flush=True)
    except Exception as e:
        print("YARVIS_LEARNING: REPLAY_FAILED "+type(e).__name__,flush=True)
    finally:
        with LOCK: RUNNING=False

def maybe_start(screen):
    global RUNNING,LAST_ATTEMPT
    with LOCK:
        if RUNNING or time.time()-LAST_ATTEMPT<21600: return
        LAST_ATTEMPT=time.time(); RUNNING=True
        threading.Thread(target=worker,args=(screen,),daemon=True,name="yarvis-learning").start()
