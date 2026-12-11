"""Capital-constrained EUR spot paper experiments; never sends orders."""
import math
from yarvis_patterns import valid

FEE=.0009
SLIPPAGE=.0005
TARGET_EUR=2.0
CONFIGS={"eur100_5m":(100.,5),"eur100_10m":(100.,10),"eur400_5m":(400.,5),"eur400_10m":(400.,10)}
EXPERIMENTS={"pattern_only_400_5m":(400.,5,"PATTERN_ONLY"),"pattern_only_400_10m":(400.,10,"PATTERN_ONLY"),"quote_breakout_400_5m":(400.,5,"QUOTE_ONLY"),"quote_breakout_400_10m":(400.,10,"QUOTE_ONLY")}
# Matched forward cohorts, same entry logic/capital/risk, only exit target differs.
# The percentage arm is a predeclared hypothesis, not a proven improvement.
EXIT_STUDY={"exit_control_100_5m":(100.,5,"CONFIRMED",None),"exit_small_100_5m":(100.,5,"CONFIRMED",.005),
    "exit_percent2_100_5m":(100.,5,"CONFIRMED",.02),"exit_percent2_100_10m":(100.,10,"CONFIRMED",.02)}
MAX_OPEN=3
MAX_SPREAD=30
STOP_RATE=.01

def fresh(capital):
    return dict(cash=capital,initial=capital,positions={},pending={},closed=0,wins=0,net=0.,recent=[],last_exit={},last_signal={},day="",day_start=capital,peak=capital,max_drawdown=0.,gap_trades=0,rejections={})

def reject(p,reason):
    p["rejections"][reason]=p["rejections"].get(reason,0)+1

def usable(r):
    return valid(r) and r.get("spread_bps") is not None and 0<=r["spread_bps"]<=MAX_SPREAD

def step(p,stamp,now,checks,minutes,regime,gap,method="CONFIRMED",target_rate=None):
    import time
    day=time.strftime("%Y-%m-%d",time.gmtime(stamp/1000))
    for symbol,pos in list(p["positions"].items()):
        r=now.get(symbol)
        if gap or not valid(r):pos["gap"]=True
        if not valid(r):continue
        value=pos["units"]*r["bid"]*(1-FEE-SLIPPAGE)
        net=value-pos["cost"]
        pos["best"]=max(pos["best"],net);pos["worst"]=min(pos["worst"],net)
        reason=("GAP" if pos["gap"] else "TARGET" if net>=pos.get("target_eur",TARGET_EUR) else "STOP" if net<=-STOP_RATE*pos["cost"] else "TIME" if stamp-pos["stamp"]>=minutes*60000 else None)
        if not reason:continue
        p["cash"]+=value;p["net"]+=net;p["closed"]+=1;p["wins"]+=int(net>0);p["gap_trades"]+=int(pos["gap"])
        p["recent"]=(p["recent"]+[dict(symbol=symbol,entry_ms=pos["stamp"],exit_ms=stamp,net_eur=round(net,6),reason=reason,pattern=pos["pattern"],cost_eur=pos["cost"],best_eur=round(pos["best"],6),worst_eur=round(pos["worst"],6),gap=pos["gap"],target_eur=pos.get("target_eur",TARGET_EUR))])[-300:]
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
        units=amount/(r["ask"]*(1+FEE+SLIPPAGE))
        initial_net=units*r["bid"]*(1-FEE-SLIPPAGE)-amount
        p["positions"][symbol]=dict(cost=amount,units=units,stamp=stamp,pattern=sig["pattern"],best=initial_net,worst=initial_net,gap=False,target_eur=TARGET_EUR if target_rate is None else amount*target_rate)
    for symbol,proof in checks.items():
        if len(p["positions"])+len(p["pending"])>=MAX_OPEN:break
        if not symbol.endswith("-EUR") or symbol.split("-")[0] in {"XRP","XPR"}:
            reject(p,"QUOTE_OR_PROTECTED");continue
        if symbol in p["positions"]:continue
        r=now.get(symbol)
        if not usable(r):
            reject(p,"SPREAD_OR_QUOTE");continue
        patterns=[x["pattern"] for x in proof.get("patterns",[]) if x.get("direction")=="BULLISH"]
        if not patterns or any(x.get("direction")=="BEARISH" for x in proof.get("patterns",[])):
            reject(p,"NO_CLEAR_BULLISH_PATTERN");continue
        if method=="CONFIRMED" and not proof.get("ok"):
            reject(p,proof.get("reason","NO_CONFIRMATION"));continue
        candle=proof.get("pattern_candle_ms")
        age_min,age_max=(0,0) if method=="QUOTE_ONLY" else (300000,600000)
        if type(candle) is not int or not age_min<=stamp-candle<=age_max or p["last_signal"].get(symbol,0)>=candle:
            reject(p,"DUPLICATE_OR_STALE_SIGNAL");continue
        if method=="CONFIRMED" and abs(proof.get("book_ask",0)/r["ask"]-1)>.003:
            reject(p,"BOOK_PRICE_MISMATCH");continue
        if stamp-p["last_exit"].get(symbol,0)<300000:continue
        p["last_signal"][symbol]=candle
        p["pending"][symbol]=dict(stamp=stamp,ask=r["ask"],pattern=patterns[0])

def quote_signals(history):
    # Quote-only experiment, not OHLC candles or evidence of executable depth.
    if len(history)<6:return {}
    window=history[-6:]
    if any(not 45000<=b[0]-a[0]<=90000 for a,b in zip(window,window[1:])):return {}
    stamp,now=window[-1]
    result={}
    for symbol,r in now.items():
        if not symbol.endswith("-EUR") or symbol.split("-")[0] in {"XRP","XPR","BTC"} or r.get("excluded_from_strategy") or r.get("volume_estimated") or (r.get("quote_volume_24h") or 0)<100000 or not usable(r):continue
        rows=[m.get(symbol) for _,m in window]
        if not all(valid(x) and isinstance(x.get("mid"),(int,float)) and math.isfinite(x["mid"]) and x["mid"]>0 for x in rows):continue
        prices=[x["mid"] for x in rows]
        change=prices[-1]/prices[0]-1
        if .006<=change<=.025 and prices[-1]>max(prices[:-1]) and prices[-1]/prices[-3]-1>=.002:
            result[symbol]={"pattern_candle_ms":stamp,"patterns":[{"pattern":"quote_breakout_5m","direction":"BULLISH"}],"score":change}
    return dict(sorted(result.items(),key=lambda x:-x[1]["score"])[:5])

def mark(p,stamp,now):
    positions=[]
    total=0.
    complete=True
    for symbol,pos in p["positions"].items():
        r=now.get(symbol)
        net=pos["units"]*r["bid"]*(1-FEE-SLIPPAGE)-pos["cost"] if valid(r) else None
        if net is None:complete=False
        else:total+=net
        positions.append(dict(symbol=symbol,pattern=pos["pattern"],entry_ms=pos["stamp"],age_minutes=round((stamp-pos["stamp"])/60000,2),cost_eur=pos["cost"],net_unrealized_eur=round(net,6) if net is not None else None,target_net_pct=round(100*pos.get("target_eur",TARGET_EUR)/pos["cost"],4),gap=pos["gap"]))
    p["mark"]=dict(as_of_ms=stamp,complete=complete,positions=positions,unrealized_eur=round(total,6) if complete else None,equity_eur=round(p["cash"]+sum(x["cost"] for x in p["positions"].values())+total,6) if complete else None)

def advance(state,stamp,now,checks,regime,history=None):
    s=state.setdefault("scalp",{"stamp":0,"portfolios":{}})
    if stamp<=s["stamp"]:return
    gap=bool(s["stamp"] and stamp-s["stamp"]>150000)
    for name,(capital,minutes) in CONFIGS.items():
        p=s["portfolios"].setdefault(name,fresh(capital))
        step(p,stamp,now,checks,minutes,regime,gap)
    signals=quote_signals(list(history or []))
    for name,(capital,minutes,method) in EXPERIMENTS.items():
        p=s["portfolios"].setdefault(name,fresh(capital))
        step(p,stamp,now,signals if method=="QUOTE_ONLY" else checks,minutes,regime,gap,method)
    for name,(capital,minutes,method,target_rate) in EXIT_STUDY.items():
        p=s["portfolios"].setdefault(name,fresh(capital))
        step(p,stamp,now,checks,minutes,regime,gap,method,target_rate)
    for p in s["portfolios"].values():mark(p,stamp,now)
    s["stamp"]=stamp

def report(state):
    s=state.get("scalp",{})
    stamp=s.get("stamp",0)
    out={}
    for name,p in s.get("portfolios",{}).items():
        recent=p["recent"]
        mark_data=p.get("mark",{})
        observed=[t for t in recent if not t.get("gap")]
        gross_profit=sum(t["net_eur"] for t in observed if t["net_eur"]>0)
        gross_loss=-sum(t["net_eur"] for t in observed if t["net_eur"]<0)
        out[name]=dict(mark=mark_data, recent_statistics=dict(window_closed=len(recent),non_gap_closed=len(observed),target_hits=sum(t["net_eur"]>=TARGET_EUR for t in observed),own_target_hits=sum(t["net_eur"]>=t.get("target_eur",TARGET_EUR) for t in observed),observed_half_percent_peak=sum(t.get("best_eur",0)>=.005*t["cost_eur"] for t in observed if t.get("cost_eur",0)>0),mean_net_eur=round(sum(t["net_eur"] for t in observed)/len(observed),6) if observed else None,profit_factor=round(gross_profit/gross_loss,4) if gross_loss>0 else None),entry_method=EXPERIMENTS[name][2] if name in EXPERIMENTS else "CONFIRMED",target_rule="NET_2_PERCENT" if name.startswith("exit_percent2_") else "NET_0.5_PERCENT" if name=="exit_small_100_5m" else "NET_2_EUR",initial_eur=p["initial"],cash_eur=round(p["cash"],4),allocated_eur=round(sum(x["cost"] for x in p["positions"].values()),4),
            net_realized_eur=round(p["net"],6),closed=p["closed"],wins=p["wins"],open=len(p["positions"]),gap_trades=p["gap_trades"],
            max_drawdown_pct=round(p["max_drawdown"]*100,4),closed_last_hour=sum(t["exit_ms"]>stamp-3600000 for t in recent),
            recent=recent[-20:],rejections=p["rejections"],qualification="RESEARCH_ONLY")
    return dict(mode="PAPER_ONLY",as_of_ms=stamp,profit_target_eur=TARGET_EUR,max_open_positions=MAX_OPEN,
        portfolios=out,note="Independent hypothetical EUR-only portfolios, not user funds. 25% of initial capital per position, no leverage, assumed fees/slippage, minute snapshots, no actual fills. 5/10-minute time exits may be delayed by sampling or gaps. Trade frequency is measured, not enforced. Matched EXIT_STUDY arms start together with 100 virtual EUR; same confirmed entries, 25% allocation, 1% net stop and 5-minute time exit; one has 0.5% net target and the other 2 EUR. Diverging subsequent positions are possible due to exits. Additional independent 2% net target arms use 5/10-minute exits. Target hits remain the old 2 EUR reference; own_target_hits measures each arm separately. Open marks use the last observed bid and modeled exit costs, not executable fills. Recent statistics cover at most 300 closed trades; gap trades excluded from those metrics. Experimental pattern-only and quote-only arms omit book/volume confirmation solely to measure filter effects in paper mode; never eligible for live orders.")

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

    # A rejected volume check cannot enter the confirmed arm, but can enter
    # the isolated pattern-only comparison. Quote signals require contiguous samples.
    state={};stamp=7000000
    failed={symbol:{"ok":False,"reason":"VOLUME_NOT_CONFIRMED","pattern_candle_ms":stamp-300000,"patterns":[{"pattern":"test","direction":"BULLISH"}]}}
    advance(state,stamp,{symbol:r},failed,"UP")
    advance(state,stamp+60000,{symbol:r},{},"UP")
    assert not state["scalp"]["portfolios"]["eur400_5m"]["positions"]
    assert state["scalp"]["portfolios"]["pattern_only_400_5m"]["positions"]
    history=[]
    for i in range(6):
        price=100+i*.2
        history.append((stamp+i*60000,{symbol:dict(mid=price,bid=price*.999,ask=price*1.001,spread_bps=20,quote_volume_24h=200000)}))
    assert symbol in quote_signals(history)
    assert not quote_signals(history[:-2]+history[-1:])

    # Opening spread and estimated round-trip fees are included in marked P/L.
    state={};stamp=8000000
    advance(state,stamp,{symbol:r},{symbol:{"ok":True,"book_ask":100.1,"pattern_candle_ms":stamp-300000,"patterns":[{"pattern":"test","direction":"BULLISH"}]}},"UP")
    advance(state,stamp+60000,{symbol:r},{},"UP")
    p=state["scalp"]["portfolios"]["eur400_5m"]
    assert p["mark"]["unrealized_eur"]<0 and p["mark"]["equity_eur"]<400
    assert p["mark"]["positions"][0]["target_net_pct"]==2
    advance(state,stamp+120000,{},{},"UP")
    assert p["mark"]["equity_eur"] is None and not p["mark"]["complete"]

    # Separate fresh cohorts: one exits at 0.5% net; control holds for EUR 2.
    state={};stamp=9000000
    sig={symbol:{"ok":True,"book_ask":100.1,"pattern_candle_ms":stamp-300000,"patterns":[{"pattern":"test","direction":"BULLISH"}]}}
    advance(state,stamp,{symbol:r},sig,"UP")
    advance(state,stamp+60000,{symbol:r},{},"UP")
    arms=state["scalp"]["portfolios"]
    a=arms["exit_small_100_5m"];b=arms["exit_control_100_5m"]
    assert a["positions"][symbol]["target_eur"]==.125 and b["positions"][symbol]["target_eur"]==2
    advance(state,stamp+120000,{symbol:{"bid":101.2,"ask":101.3,"spread_bps":10}},{},"UP")
    assert a["closed"]==1 and a["recent"][-1]["reason"]=="TARGET" and b["closed"]==0
    rr=report(state)["portfolios"]["exit_small_100_5m"]["recent_statistics"]
    assert rr["own_target_hits"]==1 and rr["target_hits"]==0
