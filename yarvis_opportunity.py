"""Prospective opportunity audit, not a trading strategy or profit report."""
import math
from yarvis_research import STABLE, PROTECTED

EXCLUDED=set(STABLE)|set(PROTECTED)|{"BTC","XRP","XPR"}
COST=.0014
HORIZONS=(5,10)
THRESHOLDS=(.001,.002,.005,.01,.02)
STOP=.01

def quote(r):
    try:return all(math.isfinite(r[k]) and r[k]>0 for k in ("bid","ask")) and r["bid"]<=r["ask"]
    except (TypeError,KeyError):return False

def reason(symbol,r,checks,signals,pending,regime):
    if symbol in pending:return "SELECTED_BY_SCALPER"
    if regime not in ("UP","RANGE"):return "REGIME_BLOCKED"
    if r.get("excluded_from_strategy") or r.get("volume_estimated") or (r.get("quote_volume_24h") or 0)<100000:return "LIQUIDITY_FILTER"
    spread=r.get("spread_bps")
    if spread is None or not 0<=spread<=30:return "SPREAD_FILTER"
    if symbol in signals:return "BREAKOUT_NOT_SELECTED"
    if symbol not in checks:return "NOT_DETAILED_CHECKED"
    proof=checks[symbol]
    if not any(x.get("direction")=="BULLISH" for x in proof.get("patterns",[])):return "NO_BULLISH_PATTERN"
    if not proof.get("ok"):return "CONFIRMATION_FAILED"
    return "OTHER_ENTRY_GATE"

def fresh():return dict(stamp=0,last_start=0,active=[],windows=0,groups={},recent=[],invalid=0)

def add(s,e,h,net,peak,trough,stop_hit):
    key=str(h)+"m"
    b=s["groups"].setdefault(key,{}).setdefault(e["reason"],dict(n=0,positive=0,net_sum=0.,peak_hits=[0]*len(THRESHOLDS),exit_hits=[0]*len(THRESHOLDS),stop_hits=0))
    b["n"]+=1;b["positive"]+=int(net>0);b["net_sum"]+=net;b["stop_hits"]+=int(stop_hit)
    for i,t in enumerate(THRESHOLDS):
        b["peak_hits"][i]+=int(peak>=t);b["exit_hits"][i]+=int(net>=t)
    if peak>=.005:
        s["recent"]=(s["recent"]+[dict(symbol=e["symbol"],signal_ms=e["signal"],entry_ms=e["entry"],horizon=h,reason=e["reason"],regime=e["regime"],net_exit_pct=round(net*100,4),observed_peak_before_stop_pct=round(peak*100,4),observed_trough_pct=round(trough*100,4),stop_hit=stop_hit,signal_spread_bps=e["spread"])])[-100:]

def advance(state,stamp,now,checks,signals,regime):
    s=state.setdefault("opportunity_audit",fresh())
    if stamp<=s["stamp"]:return
    gap=bool(s["stamp"] and not 45000<=stamp-s["stamp"]<=90000)
    s["stamp"]=stamp
    keep=[]
    for e in s["active"]:
        r=now.get(e["symbol"])
        if gap or not quote(r):
            s["invalid"]+=1;continue
        if not e.get("entry"):
            if not 45000<=stamp-e["signal"]<=90000:s["invalid"]+=1;continue
            e["entry"]=stamp;e["ask"]=r["ask"];e["peak"]=-1.;e["trough"]=1.;e["stop_net"]=None
        net=r["bid"]*(1-COST)/(e["ask"]*(1+COST))-1
        e["trough"]=min(e["trough"],net)
        if e["stop_net"] is None:
            e["peak"]=max(e["peak"],net)
            if net<=-STOP:e["stop_net"]=net
        # A stopped trade cannot claim a later high. Fixed-horizon
        # alternative exits at first observed stop or first quote >= horizon.
        age=stamp-e["entry"]
        for h in HORIZONS:
            if h in e["done"] or age<h*60000:continue
            if age>h*60000+90000:
                s["invalid"]+=1;e["done"].append(h);continue
            realized=e["stop_net"] if e["stop_net"] is not None else net
            add(s,e,h,realized,e["peak"],e["trough"],e["stop_net"] is not None)
            e["done"].append(h)
        if len(e["done"])<len(HORIZONS):keep.append(e)
    s["active"]=keep
    if gap or stamp-s["last_start"]<900000:return
    pending={k for p in state.get("scalp",{}).get("portfolios",{}).values() for k in p.get("pending",{})}
    # Sample all valid EUR nonprotected, nonstable pairs at a precommitted
    # 15-minute cadence, including pairs rejected by spread/volume filters.
    pool=[(k,r) for k,r in now.items() if k.endswith("-EUR") and k.split("-")[0] not in EXCLUDED and quote(r)]
    s["last_start"]=stamp;s["windows"]+=1
    for symbol,r in sorted(pool,key=lambda p:p[0])[:250]:
        spread=r.get("spread_bps")
        s["active"].append(dict(symbol=symbol,signal=stamp,entry=0,done=[],regime=regime,spread=spread if isinstance(spread,(int,float)) and math.isfinite(spread) else None,reason=reason(symbol,r,checks,signals,pending,regime)))

def report(state):
    s=state.get("opportunity_audit",fresh());groups={}
    for h,by in s["groups"].items():
        groups[h]={k:dict(n=b["n"],positive=b["positive"],mean_net_pct=round(100*b["net_sum"]/b["n"],5),stop_hits=b["stop_hits"],peak_hits=dict(zip(("0.1%","0.2%","0.5%","1%","2%"),b["peak_hits"])),fixed_exit_hits=dict(zip(("0.1%","0.2%","0.5%","1%","2%"),b["exit_hits"]))) for k,b in by.items()}
    return dict(mode="RESEARCH_ONLY",version=1,as_of_ms=s["stamp"],windows=s["windows"],active=len(s["active"]),invalid_paths=s["invalid"],groups=groups,recent=s["recent"][-20:],note="Prospective 15-minute sample windows; next minute ask, observed bid, assumed 0.09% fee + 0.05% slippage per side, 1% observed stop, fixed 5/10 minute exit. Peak is hindsight upper bound before observed stop, not captured profit. No depth/fill data or shared capital constraint. Correlated pairs and horizons are not independent trades. Diagnostic labels are hierarchical gate proxies, not proof why every portfolio skipped a symbol. XRP/XPR excluded.")

def self_test():
    state={};t=100000000
    def r(p):return dict(bid=p,ask=p,spread_bps=0,quote_volume_24h=200000)
    def obs(p):return {"ABC-EUR":r(p),"XRP-EUR":r(p),"XYZ-EUR":r(100)}
    advance(state,t,obs(100),{},{},"UP")
    assert len(state["opportunity_audit"]["active"])==2
    for i in range(1,12):
        advance(state,t+i*60000,obs(100 if i==1 else 98 if i==2 else 104),{},{},"UP")
    b=report(state)["groups"]["5m"]["NOT_DETAILED_CHECKED"]
    assert b["n"]==2 and b["stop_hits"]==1 and b["peak_hits"]["2%"]==0 and b["positive"]==0
    assert report(state)["groups"]["10m"]["NOT_DETAILED_CHECKED"]["n"]==2
    state={};advance(state,t,obs(100),{},{},"UP");advance(state,t+180000,obs(105),{},{},"UP")
    assert report(state)["invalid_paths"]==2 and not report(state)["groups"]
