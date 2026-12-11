"""Capital-constrained EUR spot paper experiments; never sends orders."""
import math
from yarvis_patterns import valid

FEE=.0009
SLIPPAGE=.0005
TARGET_EUR=2.0
CONFIGS={"eur100_5m":(100.,5),"eur100_10m":(100.,10),"eur400_5m":(400.,5),"eur400_10m":(400.,10)}
MAX_OPEN=3
MAX_SPREAD=30
STOP_RATE=.01

def fresh(capital):
    return dict(cash=capital,initial=capital,positions={},pending={},closed=0,wins=0,net=0.,recent=[],last_exit={},last_signal={},day="",day_start=capital,peak=capital,max_drawdown=0.,gap_trades=0,rejections={})

def reject(p,reason):
    p["rejections"][reason]=p["rejections"].get(reason,0)+1

def usable(r):
    return valid(r) and r.get("spread_bps") is not None and 0<=r["spread_bps"]<=MAX_SPREAD

def step(p,stamp,now,checks,minutes,regime,gap):
    import time
    day=time.strftime("%Y-%m-%d",time.gmtime(stamp/1000))
    for symbol,pos in list(p["positions"].items()):
        r=now.get(symbol)
        if gap or not valid(r):pos["gap"]=True
        if not valid(r):continue
        value=pos["units"]*r["bid"]*(1-FEE-SLIPPAGE)
        net=value-pos["cost"]
        pos["best"]=max(pos["best"],net);pos["worst"]=min(pos["worst"],net)
        reason=("GAP" if pos["gap"] else "TARGET" if net>=TARGET_EUR else "STOP" if net<=-STOP_RATE*pos["cost"] else "TIME" if stamp-pos["stamp"]>=minutes*60000 else None)
        if not reason:continue
        p["cash"]+=value;p["net"]+=net;p["closed"]+=1;p["wins"]+=int(net>0);p["gap_trades"]+=int(pos["gap"])
        p["recent"]=(p["recent"]+[dict(symbol=symbol,entry_ms=pos["stamp"],exit_ms=stamp,net_eur=round(net,6),reason=reason,pattern=pos["pattern"],cost_eur=pos["cost"],best_eur=round(pos["best"],6),worst_eur=round(pos["worst"],6),gap=pos["gap"])])[-300:]
        p["last_exit"][symbol]=stamp;del p["positions"][symbol]
    equity=p["cash"]
    complete=True
    for symbol,pos in p["positions"].items():
        r=now.get(symbol)
        if not valid(r):complete=False;continue
        equity+=pos["units"]*r["bid"]*(1-FEE-SLIPPAGE)
    if complete:
        p["peak"]=max(p["peak"],equity)
        p["max_drawdown"]=max(p["max_drawdown"],1-equity/p["peak"])
        if day!=p["day"]:p["day"]=day;p["day_start"]=equity
    blocked=gap or not complete or regime not in {"UP","RANGE"} or equity<=p["day_start"]*.98 or p["max_drawdown"]>=.05
    pending=p["pending"];p["pending"]={}
    if blocked:
        reject(p,"RISK_OR_REGIME");return
    for symbol,sig in pending.items():
        r=now.get(symbol)
        if len(p["positions"])>=MAX_OPEN:break
        if symbol in p["positions"] or not usable(r) or not 0<stamp-sig["stamp"]<=150000 or not sig["ask"]*.998<=r["ask"]<=sig["ask"]*1.003:
            reject(p,"ENTRY_REJECTED");continue
        amount=min(p["cash"],p["initial"]*.25)
        if amount<5:reject(p,"CAPITAL");continue
        p["cash"]-=amount
        p["positions"][symbol]=dict(cost=amount,units=amount/(r["ask"]*(1+FEE+SLIPPAGE)),stamp=stamp,pattern=sig["pattern"],best=0.,worst=0.,gap=False)
    for symbol,proof in checks.items():
        if len(p["positions"])+len(p["pending"])>=MAX_OPEN:break
        if not symbol.endswith("-EUR") or symbol.split("-")[0] in {"XRP","XPR"} or symbol in p["positions"]:continue
        r=now.get(symbol)
        if not usable(r) or not proof.get("ok"):continue
        candle=proof.get("pattern_candle_ms")
        if type(candle) is not int or not 300000<=stamp-candle<=600000 or p["last_signal"].get(symbol,0)>=candle:continue
        if abs(proof.get("book_ask",0)/r["ask"]-1)>.003:continue
        if stamp-p["last_exit"].get(symbol,0)<300000:continue
        patterns=[x["pattern"] for x in proof.get("patterns",[]) if x.get("direction")=="BULLISH"]
        if not patterns or any(x.get("direction")=="BEARISH" for x in proof.get("patterns",[])):continue
        p["last_signal"][symbol]=candle
        p["pending"][symbol]=dict(stamp=stamp,ask=r["ask"],pattern=patterns[0])

def advance(state,stamp,now,checks,regime):
    s=state.setdefault("scalp",{"stamp":0,"portfolios":{}})
    if stamp<=s["stamp"]:return
    gap=bool(s["stamp"] and stamp-s["stamp"]>150000)
    for name,(capital,minutes) in CONFIGS.items():
        p=s["portfolios"].setdefault(name,fresh(capital))
        step(p,stamp,now,checks,minutes,regime,gap)
    s["stamp"]=stamp

def report(state):
    s=state.get("scalp",{})
    stamp=s.get("stamp",0)
    out={}
    for name,p in s.get("portfolios",{}).items():
        recent=p["recent"]
        out[name]=dict(initial_eur=p["initial"],cash_eur=round(p["cash"],4),allocated_eur=round(sum(x["cost"] for x in p["positions"].values()),4),
            net_realized_eur=round(p["net"],6),closed=p["closed"],wins=p["wins"],open=len(p["positions"]),gap_trades=p["gap_trades"],
            max_drawdown_pct=round(p["max_drawdown"]*100,4),closed_last_hour=sum(t["exit_ms"]>stamp-3600000 for t in recent),
            recent=recent[-20:],rejections=p["rejections"],qualification="RESEARCH_ONLY")
    return dict(mode="PAPER_ONLY",as_of_ms=stamp,profit_target_eur=TARGET_EUR,max_open_positions=MAX_OPEN,
        portfolios=out,note="Independent hypothetical EUR-only portfolios, not user funds. 25% of initial capital per position, no leverage, assumed fees/slippage, minute snapshots, no actual fills. 5/10-minute time exits may be delayed by sampling or gaps. Trade frequency is measured, not enforced.")

def self_test():
    state={};stamp=6000000;symbol="ABC-EUR";r={"bid":99.9,"ask":100.1,"spread_bps":20}
    proof={symbol:{"ok":True,"book_ask":100.1,"pattern_candle_ms":stamp-300000,"patterns":[{"pattern":"test","direction":"BULLISH"}]}}
    advance(state,stamp,{symbol:r},proof,"UP")
    advance(state,stamp+60000,{symbol:r},{},"UP")
    p=state["scalp"]["portfolios"]["eur400_5m"]
    assert p["cash"]==300 and len(p["positions"])==1
    advance(state,stamp+120000,{symbol:{"bid":103,"ask":103.1,"spread_bps":10}},{},"UP")
    assert p["closed"]==1 and p["recent"][-1]["reason"]=="TARGET" and p["net"]>=2
    q=state["scalp"]["portfolios"]["eur100_5m"]
    assert q["closed"]==0 and q["cash"]==75
    advance(state,stamp+360000,{symbol:r},{},"UP")
    assert q["gap_trades"]==1
    assert report(state)["mode"]=="PAPER_ONLY"
