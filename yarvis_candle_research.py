"""RESEARCH_ONLY: chronological, cost-aware long-only EUR candle validation.

Public Revolut X completed OHLCV. No live orders, no account access.
Historical spread/depth is unavailable; fills are modelled conservatively.
"""
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

INTERVAL_MS = 300000
NOTIONAL = 25.0
BASE_COST = .0024  # 0.09% taker, 0.10% half-spread, 0.05% slippage per side
STRESS_COST = .0035
TARGET = .02
FAMILIES = ("breakout", "pullback", "reversal", "relative_strength", "squeeze")
PROFILES = tuple((f, hold, stop) for f in FAMILIES for hold, stop in ((6,.006),(12,.01),(24,.015)))
HOURLY_FAMILIES = FAMILIES + ("breadth_breakout","breadth_reversal")
HOURLY_PROFILES = tuple((f, hold, stop) for f in HOURLY_FAMILIES for hold, stop in ((6,.012),(12,.018),(24,.025)))
SYMBOLS = ("ETH","SOL","SUI","PEPE","HYPE","NEAR","LINK","XLM","ADA","LTC","DOGE","AVAX","ALGO","STRK")


def prepare(raw,interval_ms=INTERVAL_MS):
    f=pd.DataFrame(raw)
    if f.empty:return f
    for c in ("open","high","low","close","volume"):f[c]=pd.to_numeric(f[c],errors="coerce")
    f=f.sort_values("start").drop_duplicates("start").set_index("start")
    f=f[["open","high","low","close","volume"]].replace([np.inf,-np.inf],np.nan)
    f=f.dropna()
    f=f[(f.low>0)&(f.high>=f[["open","close"]].max(axis=1))&(f.low<=f[["open","close"]].min(axis=1))&(f.volume>=0)]
    if f.empty:return f
    # Contiguous rows: never fabricate candle data.
    f=f.reindex(range(int(f.index.min()),int(f.index.max())+1,interval_ms))
    c,h,l,v=f.close,f.high,f.low,f.volume
    ma12=c.rolling(12).mean();ma36=c.rolling(36).mean()
    vmed=v.shift(1).rolling(24).median()
    atr=((h-l)/c).rolling(12).mean()
    # All signal inputs available at completed candle close.
    active=(v>0)&(vmed>0)&(c*v>=100)&(atr>=.0025)
    f["breakout"]=active&(c>h.shift(1).rolling(12).max())&(v>=1.5*vmed)&(ma12>ma36)
    f["pullback"]=active&(ma12>ma36)&(ma36>ma36.shift(6))&(c.shift(1)<ma12.shift(1))&(c>ma12)&(c>h.shift(1))&(v>=vmed)
    f["reversal"]=active&(c.shift(1)/c.shift(4)-1<=-.012)&(c>h.shift(1))&(c>f.open)&(v>=1.25*vmed)
    f["relative_strength"]=active&(c/c.shift(12)-1>=.012)&(c>h.shift(1).rolling(6).max())&(v>=vmed)&(ma12>ma36)
    f["squeeze"]=active&(atr.shift(1)<atr.shift(1).rolling(36).median()*.8)&(c>h.shift(1).rolling(8).max())&(v>=1.5*vmed)
    f["score"]=(c/c.shift(3)-1).abs()
    return f


def simulate(frames, profile, start, end, cost,interval_ms=INTERVAL_MS):
    family,hold,stop=profile
    events={}
    markets={}
    for sym, f in frames.items():
        if f.empty:continue
        prices=f[["open","high","low","close","volume"]].to_dict("index")
        markets[sym]=prices
        for stamp, score in f.loc[f[family].fillna(False),"score"].items():
            fill=int(stamp)+interval_ms
            if start<=fill<end and int(stamp)>=start:
                events.setdefault(fill,[]).append((float(score),sym))
    pnl=peak=drawdown=gain=loss=0.
    trades=wins=targets=invalid=0
    pos=None
    per_symbol={}
    for stamp in range(start,end,interval_ms):
        if pos is None:
            ranked=sorted(events.get(stamp,[]),key=lambda x:(-x[0],x[1]))
            for _,sym in ranked:
                b=markets[sym].get(stamp)
                if b and math.isfinite(b["open"]) and b["volume"]>0:
                    pos=(sym,stamp,b["open"])
                    break
        if pos is None:continue
        sym,opened,entry=pos
        b=markets[sym].get(stamp)
        if not b or not all(math.isfinite(b[k]) for k in ("open","low","high","close","volume")) or b["volume"]<=0:
            invalid+=1;pos=None;continue
        # Intrabar bid/ask proxy. Both touched => stop first. Gaps fill at open.
        factor=(1-cost)/(1+cost)
        stop_price=entry*(1-stop)/factor; target_price=entry*(1+TARGET)/factor
        exit_price=reason=None
        if b["open"]<=stop_price: exit_price=b["open"];reason="STOP"
        elif b["open"]>=target_price:exit_price=b["open"];reason="TARGET"
        elif b["low"]<=stop_price:exit_price=stop_price;reason="STOP"
        elif b["high"]>=target_price:exit_price=target_price;reason="TARGET"
        elif stamp-opened>=(hold-1)*interval_ms or stamp+interval_ms>=end:
            exit_price=b["close"];reason="TIME"
        if exit_price is None:continue
        net=NOTIONAL*(exit_price/entry*factor-1)
        pnl+=net;gain+=max(net,0);loss+=max(-net,0)
        trades+=1;wins+=net>0;targets+=reason=="TARGET"
        peak=max(peak,pnl);drawdown=max(drawdown,peak-pnl)
        per_symbol[sym]=per_symbol.get(sym,0)+1
        pos=None
    return dict(net_eur=round(pnl,4),trades=int(trades),wins=int(wins),targets=int(targets),
                target_hits_per_day=round(targets/((end-start)/86400000),3),invalid=int(invalid),
                profit_factor=round(gain/loss,3) if loss else None,
                drawdown_eur=round(drawdown,4),symbols=len(per_symbol))


def evaluate(data,start,end,interval_minutes=5):
    interval_ms=interval_minutes*60000
    profiles=HOURLY_PROFILES if interval_minutes==60 else PROFILES
    frames={s:prepare(x,interval_ms) for s,x in data.items() if s in SYMBOLS}
    span=end-start
    cut1=start+(span//3//interval_ms)*interval_ms
    cut2=start+(2*span//3//interval_ms)*interval_ms
    if interval_minutes==60 and frames:
        returns=pd.concat({s:f.close.pct_change(12,fill_method=None) for s,f in frames.items() if not f.empty},axis=1)
        available=returns.notna().sum(axis=1)
        breadth=(returns.gt(0).sum(axis=1)/available.replace(0,np.nan))
        risk_on=(available>=max(3,len(frames)//2))&(breadth>=.60)
        for f in frames.values():
            if not f.empty:
                good=risk_on.reindex(f.index,fill_value=False)
                f["breadth_breakout"]=f["breakout"]&good
                f["breadth_reversal"]=f["reversal"]&good
    periods={"development":(start,cut1),"validation":(cut1,cut2),"holdout":(cut2,end)}
    result={}
    for profile in profiles:
        name=f"{profile[0]}_{profile[1]}bars_stop{profile[2]*100:g}"
        result[name]={"family":profile[0]}
        for period,(a,b) in periods.items():
            result[name][period]=simulate(frames,profile,a,b,BASE_COST,interval_ms)
    # Predeclare selection solely on dev + validation; one per family.
    candidates=[]
    for family in (HOURLY_FAMILIES if interval_minutes==60 else FAMILIES):
        viable=[(n,r) for n,r in result.items() if r["family"]==family and
                all(r[p]["net_eur"]>0 and r[p]["trades"]>=10 and r[p]["invalid"]==0 for p in ("development","validation"))]
        if viable:
            n,r=max(viable,key=lambda nr:min(nr[1]["development"]["net_eur"],nr[1]["validation"]["net_eur"]))
            candidates.append(n)
    for profile in profiles:
        name=f"{profile[0]}_{profile[1]}bars_stop{profile[2]*100:g}"
        result[name]["holdout_stress"]=simulate(frames,profile,cut2,end,STRESS_COST,interval_ms)
        h=result[name]["holdout"]; stress=result[name]["holdout_stress"]
        result[name]["status"]=("CANDIDATE_ONLY" if name in candidates and h["net_eur"]>0
                                and h["trades"]>=10 and h["invalid"]==0 and stress["net_eur"]>0 and stress["invalid"]==0
                                else "NOT_VALIDATED")
    return dict(mode="RESEARCH_ONLY",source="REVOLUT_X_EEA_PUBLIC_CANDLES",interval_minutes=interval_minutes,
                start_ms=start,end_ms=end,periods=periods,symbols=sorted(frames),candles=sum(len(f.dropna(subset=["close"])) for f in frames.values() if not f.empty),
                notional_eur=NOTIONAL,target_net_pct=2,per_side_cost=BASE_COST,stress_per_side_cost=STRESS_COST,
                selection=candidates,candidates=[n for n,r in result.items() if r["status"]=="CANDIDATE_ONLY"],results=result,
                warning="Historical spread and fills unavailable; current universe selection may bias results. Candle OHLC stop-first, same-candle open entries, one position. No real trades. Positive holdout is not forward proof.")


if __name__=="__main__":
    import sys
    p=Path(sys.argv[1])
    m=json.loads((p/"metadata.json").read_text())
    data={s:json.loads((p/(s+".json")).read_text()) for s in m["symbols"] if (p/(s+".json")).exists()}
    print(json.dumps(evaluate(data,m["start"],m["end"],m["interval"]),allow_nan=False))
