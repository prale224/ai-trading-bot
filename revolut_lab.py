"""YARVIS Revolut X Lab V1: strictly read-only; offline-style paper backtests."""
import math
import hmac
import yarvis_adaptive
import yarvis_fast_quotes
from yarvis_radar_inventory import scan_market
from yarvis_market_radar import scan_verified_inventory
import yarvis_fast_scalp
import os
from yarvis_archive import register_archive, publish, relay, load_momentum, save_momentum
from yarvis_research import shortlist, assess, self_test as research_self_test, STABLE, PROTECTED

# V3: bounded history windows; no gap filling or real execution.
INTERVAL_DAYS = {5: 7, 15: 14, 60: 30, 240: 90}
BATCH_CANDLES = 96
import re
import threading
import time
from flask import jsonify, request, Response

INTERVAL = 300000
FEE = 0.0009
HALF_SPREAD = 0.0005
SLIPPAGE = 0.0005
COST = FEE + HALF_SPREAD + SLIPPAGE

def parse_public_inventory(raw):
    if not isinstance(raw, dict) or not raw:
        raise ValueError("INVALID_PUBLIC_INVENTORY")
    active = set()
    seen = set()
    for key, row in raw.items():
        if not isinstance(key, str) or not isinstance(row, dict):
            raise ValueError("INVALID_PUBLIC_INVENTORY")
        symbol = key.replace("/", "-").upper()
        if (not re.fullmatch(r"[A-Z0-9]{1,20}-[A-Z0-9]{1,20}", symbol)
                or symbol in seen or row.get("status") not in ("active", "inactive")
                or [row.get("base"), row.get("quote")] != symbol.split("-")):
            raise ValueError("INVALID_PUBLIC_INVENTORY")
        seen.add(symbol)
        if row["status"] == "active":
            active.add(symbol)
    if not active:
        raise ValueError("EMPTY_PUBLIC_INVENTORY")
    return sorted(active)

def inventory_regression_test():
    raw = {"A%d/EUR" % i: dict(base="A%d" % i, quote="EUR", status="active") for i in range(503)}
    raw["B/USDC"] = dict(base="B", quote="USDC", status="active")
    raw["C/USD"] = dict(base="C", quote="USD", status="inactive")
    assert len(parse_public_inventory(raw)) == 504
    assert "B-USDC" in parse_public_inventory(raw)
    assert "C-USD" not in parse_public_inventory(raw)
    for bad in ({}, {"A/EUR": {}}, {"A/EUR": dict(base="B", quote="EUR", status="active")}):
        try:
            parse_public_inventory(bad)
        except ValueError:
            continue
        raise AssertionError("invalid inventory accepted")

def number(x):
    try:
        n = float(x)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError, OverflowError):
        return None

def rows(payload):
    value = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(value, list):
        raise ValueError("UNEXPECTED_DATA_SCHEMA")
    return value

def scan(payload):
    result = []
    for item in rows(payload):
        if not isinstance(item, dict):
            continue
        bid, ask = number(item.get("bid")), number(item.get("ask"))
        last, change = number(item.get("last_price")), number(item.get("price_change_24h"))
        if bid is None or ask is None or not 0 < bid <= ask:
            continue
        symbol = str(item.get("symbol", "")).replace("/", "-").upper()
        if not re.fullmatch(r"[A-Z0-9]{1,20}-[A-Z0-9]{1,20}", symbol):
            continue
        mid = (bid + ask) / 2
        old = last - change if last is not None and change is not None else None
        vol = number(item.get("quote_volume_24h"))
        base_vol = number(item.get("volume_24h"))
        result.append({"symbol": symbol, "bid": bid, "ask": ask, "mid": mid,
                       "spread_bps": round(10000 * (ask-bid) / mid, 2),
                       "change_24h_pct": round(100 * change / old, 3) if old and old > 0 else None,
                       "quote_volume_24h": vol if vol is not None else base_vol * mid if base_vol is not None else None,
                       "volume_estimated": vol is None,
                       "excluded_from_strategy": symbol.split("-")[0] in {"XRP","XPR"}})
    if not result:
        raise ValueError("NO_VALID_TICKERS")
    return result

def normalize_candles(payload, end, interval_ms=INTERVAL, start=None):
    valid = {}
    for c in rows(payload):
        if not isinstance(c, dict):
            continue
        ts = number(c.get("start"))
        op, hi, lo, cl, vo = [number(c.get(k)) for k in ("open","high","low","close","volume")]
        if None in (ts,op,hi,lo,cl,vo) or min(op,hi,lo,cl) <= 0 or vo < 0:
            continue
        if ts + interval_ms > end or (start is not None and ts < start) or hi < max(op,cl) or lo > min(op,cl) or lo>hi:
            continue
        valid[int(ts)] = (int(ts),op,hi,lo,cl,vo)
    candles = [valid[k] for k in sorted(valid)]
    if len(candles) < 120:
        raise ValueError("INSUFFICIENT_CLOSED_CANDLES")
    if any(b[0]-a[0] != interval_ms for a,b in zip(candles,candles[1:])):
        raise ValueError("CANDLE_GAPS_NO_BACKTEST")
    if start is not None and (candles[0][0]!=start or candles[-1][0]+interval_ms!=end):
        raise ValueError("INCOMPLETE_REQUESTED_HISTORY")
    return candles

def backtest(candles, strategy, cost=COST):
    """Fixed rules, next candle open fills, long only, no compounding across segments."""
    cash, qty, entry_cash, trades, wins = 100.0, 0.0, 0.0, 0, 0
    peak, max_dd = 100.0, 0.0
    entry_price, entry_index = 0.0, 0
    closes = [c[4] for c in candles]
    for i in range(25, len(candles)-1):
        p = closes[i]
        mean = sum(closes[i-19:i+1])/20
        fast = sum(closes[i-4:i+1])/5
        slow = sum(closes[i-19:i+1])/20
        past_hi = max(c[2] for c in candles[i-20:i])
        past_lo = min(c[3] for c in candles[i-10:i])
        if strategy == "trend":
            buy, sell = fast > slow and p > slow, fast < slow
        elif strategy == "breakout":
            buy, sell = p > past_hi, p < past_lo
        elif strategy == "mean_reversion":
            buy, sell = p < mean*0.99, p >= mean
        elif strategy == "recovery":
            # Fixed recovery rule: drawdown, local breakout and elevated traded volume.
            prev_peak=max(c[2] for c in candles[i-20:i-3])
            recent_low=min(c[3] for c in candles[i-5:i])
            prior_volume=sorted(c[5] for c in candles[i-20:i])[10]
            buy=(recent_low<=prev_peak*0.95 and p>max(c[2] for c in candles[i-3:i]) and prior_volume>0 and candles[i][5]>=1.5*prior_volume and fast>sum(closes[i-5:i])/5)
            sell=p<fast or p>=entry_price*1.04
        else:
            raise ValueError("UNKNOWN_STRATEGY")
        fill = candles[i+1][1]
        if qty:
            if sell or p <= entry_price*0.98 or i-entry_index >= 48:
                cash = qty*fill*(1-cost)
                trades += 1
                wins += int(cash > entry_cash)
                qty = 0.0
        elif buy and candles[i][5] > 0:
            entry_cash, entry_price, entry_index = cash, fill, i+1
            qty, cash = cash/(fill*(1+cost)), 0.0
        equity = cash + qty*fill*(1-cost)
        peak = max(peak,equity)
        max_dd = max(max_dd, (peak-equity)/peak)
    if qty:
        cash = qty*candles[-1][4]*(1-cost)
        trades += 1
        wins += int(cash > entry_cash)
        max_dd = max(max_dd, (peak-cash)/peak)
    return {"net_return_pct":round(cash-100,3), "trades":trades,
            "win_rate_pct":round(wins*100/trades,2) if trades else None,
            "max_drawdown_pct":round(max_dd*100,3)}

def compare(candles):
    cut = int(len(candles)*0.6)
    if min(cut,len(candles)-cut) < 50:
        raise ValueError("INSUFFICIENT_HOLDOUT")
    return {s:{"development":backtest(candles[:cut],s),
               "holdout":backtest(candles[cut:],s)}
            for s in ("trend","breakout","mean_reversion")}

def backtest_regime(candles, strategy, cost):
    """Research only: fixed rules, next-open fills, max 25% exposure."""
    from statistics import median
    cash, qty, entry, entry_equity, stop, target, opened = 100.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0
    peak, max_dd, trades, wins = 100.0, 0.0, 0, 0
    closes = [c[4] for c in candles]
    for i in range(50, len(candles)-1):
        p, fill = closes[i], candles[i+1][1]
        fast = sum(closes[i-19:i+1])/20
        slow = sum(closes[i-49:i+1])/50
        prev_fast = sum(closes[i-24:i-4])/20
        atr = sum(max(candles[j][2]-candles[j][3], abs(candles[j][2]-closes[j-1]), abs(candles[j][3]-closes[j-1])) for j in range(i-13,i+1))/14
        vol = median(c[5] for c in candles[i-20:i])
        regime = p>slow and fast>slow and fast>prev_fast
        risk_distance = max(2*atr, p*0.008)
        if qty:
            if p<=stop or p>=target or p<slow or i-opened>=36:
                cash += qty*fill*(1-cost)
                trades += 1
                wins += int(cash>entry_equity)
                qty = 0.0
        elif regime and vol>0 and candles[i][5]>0 and risk_distance/p>=4*cost:
            if strategy=="regime_breakout":
                buy = p>max(c[2] for c in candles[i-20:i]) and candles[i][5]>=1.5*vol
            elif strategy=="trend_pullback":
                buy = closes[i-1]<sum(closes[i-20:i])/20 and p>fast and p>candles[i-1][2] and candles[i][5]>=vol
            else:
                raise ValueError("UNKNOWN_STRATEGY")
            if buy and abs(fill/p-1)<=risk_distance/p:
                entry_equity, entry, opened = cash, fill, i+1
                stop, target = entry-risk_distance, entry+2*risk_distance
                # Nominal risk budget 0.5%, exposure capped at 25%; gaps can exceed budget.
                notional = min(cash*0.25, cash*0.005/(risk_distance/entry+2*cost))
                qty = notional/(entry*(1+cost))
                cash -= notional
        equity = cash+qty*fill*(1-cost)
        peak = max(peak,equity)
        max_dd = max(max_dd,(peak-equity)/peak)
    if qty:
        cash += qty*candles[-1][4]*(1-cost)
        trades += 1
        wins += int(cash>entry_equity)
        max_dd = max(max_dd,(peak-cash)/peak)
    return {"net_return_pct":round(cash-100,3),"trades":trades,"win_rate_pct":round(100*wins/trades,2) if trades else None,"max_drawdown_pct":round(max_dd*100,3)}

def compare_v2(candles,cost):
    a,b=int(len(candles)*0.5),int(len(candles)*0.75)
    segments={"development":candles[:a],"validation":candles[a:b],"holdout":candles[b:]}
    if min(map(len,segments.values()))<120:
        raise ValueError("INSUFFICIENT_HOLDOUT")
    results = {s:{k:backtest(v,s,cost) for k,v in segments.items()} for s in ("trend","breakout","mean_reversion","recovery")}
    for s in ("regime_breakout","trend_pullback"):
        results[s] = {k:backtest_regime(v,s,cost) for k,v in segments.items()}
    return results

def wide_radar(market, selected):
    used = {r["symbol"].split("-")[0] for r in selected}
    eligible=[]
    for r in market.get("tickers",[]):
        base, _, quote = r.get("symbol","").partition("-")
        if base in STABLE|PROTECTED|used or r.get("excluded_from_strategy") or quote not in {"USD","EUR"} or r.get("volume_estimated"):
            continue
        change, vol, spread = (number(r.get(k)) for k in ("change_24h_pct","quote_volume_24h","spread_bps"))
        if None not in (change,vol,spread) and change>=3 and vol>=100000 and 0<=spread<=100:
            eligible.append(dict(r,selection_reason="WIDE_MOMENTUM_RESEARCH"))
    chosen=[]
    for r in sorted(eligible,key=lambda x:(-x["change_24h_pct"],x["spread_bps"])):
        base=r["symbol"].split("-")[0]
        if base not in used:
            used.add(base)
            chosen.append(r)
    return chosen[:2]

def self_test():
    sample = {"data":[{"symbol":"BTC/USD","bid":"99","ask":"101","last_price":"100","price_change_24h":"5","volume_24h":"10"}]}
    assert scan(sample)[0]["spread_bps"] == 200
    flat = [(i*INTERVAL,100,100,100,100,1) for i in range(200)]
    for s in compare(flat).values():
        assert s["holdout"]["trades"] == 0 and s["holdout"]["net_return_pct"] == 0
    rising = [(i*INTERVAL,100+i,100+i,100+i,100+i,1) for i in range(200)]
    assert compare(rising)["trend"]["holdout"]["trades"] > 0
    flat_long=[(i*INTERVAL,100,100,100,100,1) for i in range(600)]
    assert all(r["trades"]==0 for p in compare_v2(flat_long,COST).values() for r in p.values())
    falling=[(i*INTERVAL,1000-i,1000-i,1000-i,1000-i,10) for i in range(600)]
    assert all(backtest_regime(falling,s,COST)["trades"]==0 for s in ("regime_breakout","trend_pullback"))
    radar_sample={"tickers":[{"symbol":"XRP-USD","change_24h_pct":40,"spread_bps":30,"quote_volume_24h":200000},{"symbol":"VVV-USD","change_24h_pct":10,"spread_bps":30,"quote_volume_24h":200000}]}
    assert [r["symbol"] for r in wide_radar(radar_sample,[])]==["VVV-USD"]
    rising_long=[(i*INTERVAL,100+i,100+i,100+i,100+i,1) for i in range(600)]
    assert compare_v2(rising_long,0.003)["trend"]["holdout"]["net_return_pct"]<compare_v2(rising_long,COST)["trend"]["holdout"]["net_return_pct"]

class EarlyMomentumHunter:
    """Minute ticker snapshots and forward-only, hypothetical bid/ask observations."""
    def __init__(self):
        from collections import deque
        self.history=deque(maxlen=32)
        self.events=[]
        self.last_signal={}
        self.last_stamp=0
        self.status="WARMUP"
        self.latest=[]
        self.coverage=0
        self.error=None
        self.archive_status="NOT_RESTORED"
        self.saved_samples=0
        self.restored_samples=0

    def restore(self,checkpoint):
        if not checkpoint.get("ok"):
            raise ValueError("ARCHIVE_RESTORE_FAILED")
        self.history.clear()
        self.events=checkpoint["events"]
        self.last_signal={}
        for e in self.events:
            base=e["symbol"].split("-")[0]
            self.last_signal[base]=max(self.last_signal.get(base,0),e["signal_ms"])
        self.last_stamp=0
        source=checkpoint["samples"][-1].get("source") if checkpoint["samples"] else None
        for market in checkpoint["samples"]:
            if market.get("source")!=source:
                continue
            stamp=market["as_of_ms"]
            if self.last_stamp and stamp-self.last_stamp>150000:
                self.history.clear()
            current={}
            for r in market["tickers"]:
                base,_,quote=r["symbol"].partition("-")
                if base not in STABLE|PROTECTED and not r.get("excluded_from_strategy") and quote in {"EUR","USD"}:
                    current[r["symbol"]]=r
            self.history.append((stamp,current))
            self.last_stamp=stamp
            self.coverage=len(current)
        if self.last_stamp!=checkpoint["as_of_ms"]:
            raise ValueError("CHECKPOINT_MISMATCH")
        self.saved_samples=checkpoint["saved_samples"]
        self.restored_samples=len(self.history)
        self.archive_status="RESTORED"

    def observe(self,market):
        stamp=market["as_of_ms"]
        if stamp<=self.last_stamp:
            return
        if self.last_stamp and stamp-self.last_stamp>150000:
            self.history.clear()
        self.last_stamp=stamp
        current={}
        for r in market["tickers"]:
            base,_,quote=r["symbol"].partition("-")
            if base not in STABLE|PROTECTED and not r.get("excluded_from_strategy") and quote in {"EUR","USD"}:
                current[r["symbol"]]=r
        self.coverage=len(current)
        # Observe signals only from future snapshots; missing intervals are explicit.
        for e in self.events:
            age=stamp-e["signal_ms"]
            if e.get("complete"):
                continue
            r=current.get(e["symbol"])
            if not r or age>86400000+150000:
                if age>86400000+150000:
                    e.update(complete=True,coverage_gap=True)
                continue
            if stamp-e["last_observed_ms"]>150000:
                e["coverage_gap"]=True
            e["last_observed_ms"]=stamp
            net=100*(r["bid"]*(1-FEE-SLIPPAGE)/(e["entry_ask"]*(1+FEE+SLIPPAGE))-1)
            e["max_observed_net_pct"]=round(max(e["max_observed_net_pct"],net),3)
            e["min_observed_net_pct"]=round(min(e["min_observed_net_pct"],net),3)
            for name,target in (("tp3",3),("tp5",5),("tp10",10)):
                if name not in e["exits"] and (net>=target or net<=-2):
                    e["exits"][name]={"net_pct":round(net,3),"at_ms":stamp,"reason":"TARGET" if net>=target else "STOP"}
            for minutes in (60,240,1440):
                k=str(minutes)
                if k not in e["horizons"] and age>=minutes*60000:
                    e["horizons"][k]={"net_pct":round(net,3),"at_ms":stamp} if age<=minutes*60000+150000 else {"status":"MISSING"}
            if age>=86400000:
                e["complete"]=True
        self.history.append((stamp,current))
        older=[(t,m) for t,m in self.history if 900000<=stamp-t<=1020000]
        self.latest=[]
        self.error=None
        if not older or len(self.history)<12:
            self.status="WARMUP"
            return
        t,old=older[-1]
        window=[m for s,m in self.history if t<=s<stamp]
        eligible=[]
        for symbol,r in current.items():
            base,quote=symbol.split("-")
            if base=="BTC" or symbol not in old or "BTC-"+quote not in old or "BTC-"+quote not in current:
                continue
            vol,spread=number(r.get("quote_volume_24h")),number(r.get("spread_bps"))
            if vol is None or spread is None or r.get("volume_estimated") or vol<100000 or not 0<=spread<=100:
                continue
            prior=[m[symbol]["mid"] for m in window if symbol in m]
            if len(prior)<12:
                continue
            change=100*(r["mid"]/old[symbol]["mid"]-1)
            btc=100*(current["BTC-"+quote]["mid"]/old["BTC-"+quote]["mid"]-1)
            if change>=2 and change-btc>=2 and r["mid"]>max(prior):
                eligible.append({"symbol":symbol,"change_15m_pct":round(change,3),"relative_to_btc_pct_points":round(change-btc,3),"spread_bps":spread,"quote_volume_24h":vol,"entry_ask":r["ask"],"volume_confirmation":"NOT_MEASURED"})
        used=set()
        for row in sorted(eligible,key=lambda x:(-x["relative_to_btc_pct_points"],x["spread_bps"])):
            base=row["symbol"].split("-")[0]
            if base in used:
                continue
            used.add(base)
            self.latest.append(row)
            if stamp-self.last_signal.get(base,0)<3600000 or len(self.events)>=500:
                continue
            if sum(e["signal_ms"]==stamp for e in self.events)>=5:
                continue
            self.last_signal[base]=stamp
            initial=100*(current[row["symbol"]]["bid"]*(1-FEE-SLIPPAGE)/(row["entry_ask"]*(1+FEE+SLIPPAGE))-1)
            self.events.append(dict(row,signal_ms=stamp,last_observed_ms=stamp,max_observed_net_pct=round(initial,3),min_observed_net_pct=round(initial,3),coverage_gap=False,complete=False,exits={},horizons={}))
        self.status="OBSERVING"

    def report(self):
        import copy
        # Do not claim a positive edge: these are forward observations, not live fills.
        complete=[e for e in self.events if e["complete"] and not e["coverage_gap"]]
        return copy.deepcopy({"version":2,"mode":"RESEARCH_ONLY","status":self.status,"archive_status":self.archive_status,"saved_samples":self.saved_samples,"restored_samples":self.restored_samples,"as_of_ms":self.last_stamp,"error":self.error,"market_pairs_observed":self.coverage,"samples":len(self.history),"candidates":self.latest,"events":self.events,"summary":{"events":len(self.events),"complete_without_detected_gaps":len(complete),"observed_10pct_net_peak":sum(e["max_observed_net_pct"]>=10 for e in complete),"ongoing_without_detected_gaps":sum(not e["complete"] and not e["coverage_gap"] for e in self.events),"ongoing_observed_10pct_net_peak":sum(not e["complete"] and not e["coverage_gap"] and e["max_observed_net_pct"]>=10 for e in self.events),"tp10_target_observed_without_detected_gaps":sum(not e["coverage_gap"] and e.get("exits",{}).get("tp10",{}).get("reason")=="TARGET" for e in self.events)},"note":"Minute sampled ticker quotes, EUR/USD pairs only; deduplicated base assets. No volume acceleration or book depth confirmation yet. Hypothetical entry at ask and exit at bid, assumed fees/slippage; no actual orders. 24h forward tracking; gaps invalidate complete cohort. Minute snapshots and event checkpoints are saved to the existing persistent archive when available; restore does not invent missing observations. Free sleep still interrupts live monitoring; continuous window resets after gaps. Max 500 saved signal events; no further recording once full."})

def momentum_self_test():
    hunter=EarlyMomentumHunter()
    def market(i,price):
        def row(symbol,p):
            return {"symbol":symbol,"mid":p,"bid":p*.999,"ask":p*1.001,"spread_bps":20,"quote_volume_24h":200000,"volume_estimated":False}
        return {"as_of_ms":100000000+i*60000,"tickers":[row("BTC-USD",100),row("ABC-USD",price),row("XRP-USD",price)]}
    for i in range(16):
        hunter.observe(market(i,100 if i<15 else 103))
    assert hunter.status=="OBSERVING" and len(hunter.events)==1 and hunter.events[0]["symbol"]=="ABC-USD"
    hunter.observe(market(16,109))
    assert hunter.events[0]["exits"]["tp3"]["reason"]=="TARGET"
    hunter.observe(market(17,118))
    assert hunter.report()["summary"]["ongoing_observed_10pct_net_peak"]==1
    assert hunter.report()["summary"]["observed_10pct_net_peak"]==0
    hunter.observe(market(20,110))
    assert hunter.events[0]["coverage_gap"] and hunter.status=="WARMUP"
    restored=EarlyMomentumHunter()
    restored.restore({"ok":True,"samples":[market(i,100) for i in range(10)],"events":[],"as_of_ms":market(9,100)["as_of_ms"],"saved_samples":10})
    assert len(restored.history)==10 and restored.saved_samples==10
    for i in range(10,16):
        restored.observe(market(i,103 if i==15 else 100))
    assert len(restored.events)==1 and restored.status=="OBSERVING"

class TrialLearner:
    """Prequential bucket means. Only completed, independent-base PAPER observations."""
    def __init__(self, data):
        self.state=data.setdefault("learner_v1",dict(active={},bins={},scores={},gaps=0,duplicates=0))
        if not self.state.get("initialized"):
            self.update(data["recent"])
            self.state["initialized"]=True

    def update(self, events):
        st=self.state
        for e in events:
            symbol=e["symbol"]
            base=symbol.split("-")[0]
            key=[symbol,e["entry_ms"]]
            active=st["active"]
            if e["reason"]=="OPEN":
                if base in active:
                    st["duplicates"]+=1
                    continue
                rise=e["rise_pct"]
                group="early" if rise<1 else "medium" if rise<2 else "fast"
                n,total=st["bins"].get(group,[0,0.])
                # Freeze prediction before the outcome, shrink small samples toward zero.
                prediction=total/(n+10)
                arms=["baseline",group]
                if n>=20:
                    arms.append("eligible")
                    if prediction>0:
                        arms.append("adaptive")
                if e.get("spread_bps",999)<=30:
                    arms.append("tight")
                active[base]=dict(key=key,group=group,arms=arms,estimate=prediction)
                continue
            if active.get(base,{}).get("key")!=key:
                continue
            saved=active.pop(base)
            if e["reason"]=="GAP" or e.get("net_pct") is None:
                st["gaps"]+=1
                continue
            ret=e["net_pct"]
            bucket=st["bins"].setdefault(saved["group"],[0,0.])
            bucket[0]+=1
            bucket[1]+=ret
            for arm in saved["arms"]:
                score=st["scores"].setdefault(arm,[0,0,0.])
                score[0]+=1
                score[1]+=int(ret>0)
                score[2]+=ret

    def report(self):
        st=self.state
        return dict(mode="PAPER_ONLY",execution_allowed=False,duplicates=st["duplicates"],
                    gaps=st["gaps"],active=len(st["active"]),
                    scores={k:dict(n=n,wins=w,mean_pct=round(s/n,5))
                            for k,(n,w,s) in st["scores"].items()},
                    estimates={k:round(s/(n+10),5) for k,(n,s) in st["bins"].items()})


class BreakoutTrials:
    """Independent forward observations only. No account, orders or capital."""
    def __init__(self, path="/var/data/yarvis_breakouts_v1.json"):
        import json
        self.path=path
        self.history={}
        self.pending={}
        self.last=0
        self.dirty=False
        self.data=dict(open={},cool={},closed=0,wins=0,gaps=0,sum_pct=0.,recent=[])
        if os.path.isfile(path):
            with open(path) as f:
                self.data=json.load(f)
        self.learner=TrialLearner(self.data)

    def save(self):
        import json
        with open(self.path+".tmp","w") as f:
            json.dump(self.data,f,allow_nan=False)
        os.replace(self.path+".tmp",self.path)
        self.dirty=False

    def summary(self):
        d=self.data
        return dict(mode="PAPER_ONLY",execution_allowed=False,as_of_ms=self.last,
                    observed=len(self.history),pending=len(self.pending),open=len(d["open"]),
                    closed=d["closed"],wins=d["wins"],gaps=d["gaps"],
                    mean_net_pct=round(d["sum_pct"]/d["closed"],4) if d["closed"] else None)

    def tick(self, quotes, stamp, now):
        import json
        if not 0<=now-stamp<=15000 or stamp<=self.last:
            return
        d=self.data
        events=[]
        for s,p in list(d["open"].items()):
            if stamp<=p["seen"]:
                continue
            if stamp-p["seen"]>15000:
                reason="GAP"
                net=None
                d["gaps"]+=1
            elif s not in quotes:
                continue
            else:
                p["seen"]=stamp
                net=100*(quotes[s]["bid"]*.9986/(p["ask"]*1.0014)-1)
                reason=("TARGET" if net>=2 else "STOP" if net<=-1.5 else
                        "TIME" if stamp-p["entry"]>=900000 else None)
                if not reason:
                    continue
                d["closed"]+=1
                d["wins"]+=int(net>0)
                d["sum_pct"]+=net
            events.append(dict(symbol=s,reason=reason,entry_ms=p["entry"],exit_ms=stamp,
                               net_pct=round(net,5) if net is not None else None))
            del d["open"][s]
            d["cool"][s]=stamp+300000
        self.history={s:h for s,h in self.history.items() if s in quotes}
        candidates={}
        for s,q in quotes.items():
            b,a=q["bid"],q["ask"]
            h=self.history.setdefault(s,[])
            if h and stamp-h[-1][0]>15000:
                h.clear()
            h[:]=[(t,v) for t,v in h if stamp-t<=68000]
            h.append((stamp,b))
            if (any(x in ("XRP","XPR") for x in s.split("-")) or
                s in d["open"] or stamp<d["cool"].get(s,0) or a/b>1.01):
                continue
            prior=self.pending.get(s)
            if prior and 0<stamp-prior[0]<=15000 and prior[1]<=b<=prior[1]*1.03:
                d["open"][s]=dict(ask=a,entry=stamp,seen=stamp)
                events.append(dict(symbol=s,reason="OPEN",entry_ms=stamp,ask=a,
                                   signal_ms=prior[0],rise_pct=prior[2],spread_bps=round(10000*(a/b-1),3)))
                continue
            for window,minimum in ((20000,.6),(60000,1.)):
                reference=next((v for t,v in reversed(h) if window<=stamp-t<=window+8000),None)
                if reference:
                    rise=100*(b/reference-1)
                    if minimum-1e-9<=rise<=8:
                        candidates[s]=(stamp,b,round(rise,4))
                        break
        self.pending=candidates
        self.last=stamp
        if events:
            self.dirty=True
            self.learner.update(events)
            d["recent"]=(d["recent"]+events)[-500:]
        if self.dirty or d["open"]:
            self.save()
        for event in events:
            print("YARVIS_BREAKOUT_PAPER: "+json.dumps(event),flush=True)


def audit_signals(trials, alarms, previous_pending, quotes, stamp):
    """Explain actual paper decisions without feeding the results back into trading."""
    import json
    if trials.last != stamp:
        return
    for symbol in sorted(set(alarms) | set(previous_pending)):
        q = quotes.get(symbol)
        prior = previous_pending.get(symbol)
        position = trials.data["open"].get(symbol)
        spread = 10000*(q["ask"]/q["bid"]-1) if q else None
        if not q:
            reason = "MISSING_QUOTE"
        elif any(x in ("XRP","XPR") for x in symbol.split("-")):
            reason = "PROTECTED"
        elif position:
            reason = "OPENED" if position["entry"] == stamp else "ALREADY_OPEN"
        elif stamp < trials.data["cool"].get(symbol, 0):
            reason = "COOLDOWN"
        elif q["ask"]/q["bid"] > 1.01:
            reason = "SPREAD_ABOVE_1PCT"
        elif prior:
            reason = ("CONFIRM_EXPIRED" if stamp-prior[0] > 15000 else
                      "BID_FELL" if q["bid"] < prior[1] else "JUMP_ABOVE_3PCT")
        elif symbol in trials.pending:
            reason = "WAIT_CONFIRMATION"
        else:
            history = trials.history.get(symbol, [])
            available = any(w <= stamp-t <= w+8000 for t,_ in history for w in (20000,60000))
            reason = "OUTSIDE_ENTRY_THRESHOLDS" if available else "NO_REFERENCE"
        print("YARVIS_SIGNAL_AUDIT: "+json.dumps(dict(
            mode="PAPER_ONLY", symbol=symbol, stamp=stamp, reason=reason,
            signal_ms=prior[0] if prior else None, next_pending=symbol in trials.pending,
            crossings=alarms.get(symbol, []), spread_bps=spread,
            ask=q["ask"] if q else None, bid=q["bid"] if q else None
        ), allow_nan=False), flush=True)


def log_radar_moves(report, previous, stamp):
    """Emit new threshold crossings immediately, before narrower PAPER filters."""
    import json
    import json
    alarms = {}
    for symbol, row in report.get("rows", {}).items():
        if not row.get("new_sample"):
            continue
        active = set(map(tuple, row["alarms"]))
        new = active - previous.get(symbol, set())
        previous[symbol] = active
        if new:
            alarms[symbol] = sorted(new)
            print("YARVIS_MOVE: "+json.dumps(dict(symbol=symbol, source_ms=stamp,
                  crossings=sorted(new), changes_pct=row["changes"],
                  spread_bps=row["spread_bps"], mode="RESEARCH_ONLY")), flush=True)
    return alarms

def register_lab(app, require_token, get, ReadError):
    register_archive(app)
    lock = threading.Lock()
    started = False
    research_lock = threading.Lock()
    research_state = {"mode":"RESEARCH_ONLY","status":"NOT_RUN"}
    momentum_lock=threading.Lock()
    momentum=EarlyMomentumHunter()
    adaptive_ready=False
    adaptive_error="NOT_STARTED"
    def clean_symbol(value):
        s = value.upper().replace("/","-")
        if not re.fullmatch(r"[A-Z0-9]{1,20}-[A-Z0-9]{1,20}", s):
            raise ValueError("INVALID_SYMBOL")
        return s

    def attempt(fn):
        try:
            return {"ok": True,"data":fn()}
        except ReadError as exc:
            return {"ok":False,"reason":str(exc)}
        except ValueError as exc:
            code = str(exc)
            return {"ok":False,"reason":code if re.fullmatch(r"[A-Z_]{1,60}",code) else "DATA_VALIDATION_FAILED"}
        except (TypeError,KeyError):
            return {"ok":False,"reason":"DATA_VALIDATION_FAILED"}
        except Exception:
            return {"ok":False,"reason":"UNEXPECTED_ERROR"}

    def get_portfolio():
        now = int(time.time()*1000)
        return {
            "balances":attempt(lambda:get("/api/1.0/balances")),
            "active_orders":attempt(lambda:get("/api/1.0/orders/active",{"limit":100})),
            "historical_orders_last_30d_first_page":attempt(lambda:get("/api/1.0/orders/historical",{"start_date":now-30*86400000,"end_date":now,"limit":100})),
            "as_of_ms":now,"mode":"READ_ONLY",
            "note":"First order pages only. Account scope is the configured Revolut X key, not ordinary Revolut or CFD. No cost basis or P&L inferred."
        }

    def get_markets():
        raw = get("/api/1.0/tickers")
        stamp = number(raw.get("metadata",{}).get("timestamp")) if isinstance(raw,dict) else None
        age = int(time.time()*1000)-stamp if stamp is not None else None
        if age is None or age < -5000 or age > 120000:
            raise ValueError("STALE_OR_MISSING_MARKET_TIMESTAMP")
        return {"as_of_ms":int(stamp),"count":len(scan(raw)),"tickers":scan(raw)}

    fast_report={"mode":"RESEARCH_ONLY","status":"NOT_STARTED"}
    fast_scalp_report=None
    ticker_lock=threading.Lock()
    ticker_started=0.
    ticker_cooldown=0.


    def get_public_json(path, params, fast=False):
        nonlocal ticker_started,ticker_cooldown
        import json
        from urllib.request import Request, build_opener
        from urllib.error import HTTPError, URLError
        from yarvis_archive import NoRedirect
        from urllib.parse import urlencode
        url="https://revx.revolut.com/api/1.0/public/"+path+"?"+urlencode(params)
        try:
            with ticker_lock:
                if time.monotonic()<ticker_cooldown:
                    raise ReadError("PUBLIC_HTTP_429")
                time.sleep(max(0,1.6-(time.monotonic()-ticker_started)))
                ticker_started=time.monotonic()
                try:
                    with build_opener(NoRedirect()).open(Request(url,headers={"Accept":"application/json"}),timeout=4 if fast else 12) as res:
                        raw=json.loads(res.read(2_000_000))
                except HTTPError as exc:
                    if exc.code==429:
                        try:
                            retry_ms = float(exc.headers.get("Retry-After", "nan"))
                        except (TypeError, ValueError, AttributeError):
                            retry_ms = math.nan
                        delay = max(5.,retry_ms/1000.+.5) if math.isfinite(retry_ms) and retry_ms>=0 else 120.
                        ticker_cooldown=time.monotonic()+delay
                        print("YARVIS_PUBLIC_BACKOFF_SECONDS",round(delay,2),flush=True)
                    raise
        except HTTPError as exc:
            raise ReadError("PUBLIC_HTTP_"+str(exc.code)) from None
        except (URLError,TimeoutError,OSError,ValueError):
            raise ReadError("PUBLIC_NETWORK_OR_SCHEMA_ERROR") from None
        return raw

    def get_public_momentum_markets(fast=False,watch=None):
        params={"region":"EEA"}
        if fast and watch:params["symbols"]=",".join(watch)
        raw=get_public_json("tickers",params,fast)
        stamp=number(raw.get("metadata",{}).get("timestamp")) if isinstance(raw,dict) else None
        age=int(time.time()*1000)-stamp if stamp is not None else None
        if age is None or age < -5000 or age > 120000:
            raise ValueError("STALE_OR_MISSING_MARKET_TIMESTAMP")
        filtered=yarvis_fast_quotes.regional_rows(raw,watch) if fast else [r for r in rows(raw) if isinstance(r,dict) and r.get("region","EEA")=="EEA"]
        inventory_symbols = sorted({str(r.get("symbol", "")).replace("/", "-").upper()
                                    for r in filtered if isinstance(r, dict)
                                    and re.fullmatch(r"[A-Z0-9]{1,20}-[A-Z0-9]{1,20}",
                                                     str(r.get("symbol", "")).replace("/", "-").upper())})
        tickers=scan({"data":filtered})
        if len({r["symbol"] for r in tickers})!=len(tickers):
            raise ValueError("DUPLICATE_REGION_TICKERS")
        return {"source":"REVOLUT_PUBLIC_EEA","as_of_ms":int(stamp),"count":len(tickers),"tickers":tickers,"observed_inventory":inventory_symbols}

    def get_book(symbol):
        raw = get("/api/1.0/order-book/"+symbol,{"limit":20})
        book = raw.get("data",{}) if isinstance(raw,dict) else {}
        if not isinstance(book,dict):
            raise ValueError("UNEXPECTED_BOOK_SCHEMA")
        stamp = number(raw.get("metadata",{}).get("timestamp"))
        age = int(time.time()*1000)-stamp if stamp is not None else None
        if age is None or age < -5000 or age > 120000:
            raise ValueError("STALE_OR_MISSING_BOOK_TIMESTAMP")
        bids, asks = book.get("bids",[]),book.get("asks",[])
        def levels(v):
            out = []
            for item in v:
                if not isinstance(item, dict):
                    continue
                p,q = number(item.get("price", item.get("p"))),number(item.get("quantity", item.get("q")))
                if p is not None and q is not None and p>0 and q>0:
                    out.append((p,q))
            return out
        b,a = levels(bids),levels(asks)
        if not b or not a:
            raise ValueError("EMPTY_BOOK")
        best_bid,best_ask = max(x[0] for x in b),min(x[0] for x in a)
        if best_ask < best_bid:
            raise ValueError("CROSSED_BOOK")
        bid_depth,ask_depth = sum(p*q for p,q in b),sum(p*q for p,q in a)
        return {"symbol":symbol,"best_bid":best_bid,"best_ask":best_ask,
                "spread_bps":round(10000*(best_ask-best_bid)/((best_ask+best_bid)/2),3),
                "bid_notional_top20":bid_depth,"ask_notional_top20":ask_depth,
                "bid_share":round(bid_depth/(bid_depth+ask_depth),4),
                "metadata":raw.get("metadata",{})}

    def get_test(symbol):
        if symbol.split("-")[0] in {"XRP","XPR"}:
            raise ValueError("PROTECTED_ASSET")
        end = int(time.time()*1000)//INTERVAL*INTERVAL
        start=end-3*86400000
        candles=fetch_history(symbol,5,start,end)
        return {"mode":"SIMULATION_ONLY","symbol":symbol,"candles":len(candles),
                "start_ms":candles[0][0],"end_ms":candles[-1][0]+INTERVAL,
                "assumed_cost_pct_each_side":COST*100,"assumed_fee_pct_each_side":FEE*100,
                "assumed_half_spread_pct":HALF_SPREAD*100,"assumed_slippage_pct":SLIPPAGE*100,
                "note":"No real orders; next open fills, closed 5-min bars, fixed 60/40 split; costs are assumptions, not account-specific quotes. Short sample is not evidence of future profitability.",
                "results":compare(candles)}

    def fetch_history(symbol,minutes,start,end):
        step=minutes*60000
        raw_rows=[]
        for a in range(start,end,BATCH_CANDLES*step):
            b=min(end,a+BATCH_CANDLES*step)
            payload=get("/api/1.0/candles/"+symbol,{"interval":minutes,"since":a,"until":b})
            raw_rows.extend(rows(payload))
            time.sleep(0.25)
        return normalize_candles({"data":raw_rows},end,step,start)

    def get_test_v2(symbol, minutes, spread_bps):
        if symbol.split("-")[0] in STABLE|PROTECTED or minutes not in INTERVAL_DAYS:
            raise ValueError("EXCLUDED_ASSET_OR_INTERVAL")
        interval_ms=minutes*60000
        days=INTERVAL_DAYS[minutes]
        end=int(time.time()*1000)//interval_ms*interval_ms
        start=end-days*86400000
        candles=fetch_history(symbol,minutes,start,end)
        half_spread=max(HALF_SPREAD,spread_bps/20000)
        cost=FEE+half_spread+SLIPPAGE
        previous=candles[-21:-1]
        prev_vol=sorted(c[5] for c in previous)[10]
        recent_peak=max(c[2] for c in candles[-21:-3])
        recent_low=min(c[3] for c in candles[-6:-1])
        features={"last_closed_candle_ms":candles[-1][0],"volume_ratio_vs_previous_20_median":round(candles[-1][5]/prev_vol,3) if prev_vol>0 else None,"recent_drawdown_pct":round((1-recent_low/recent_peak)*100,3),"rebound_from_recent_low_pct":round((candles[-1][4]/recent_low-1)*100,3)}
        return {"version":3,"mode":"SIMULATION_ONLY","symbol":symbol,"interval_minutes":minutes,"requested_days":days,"candles":len(candles),"start_ms":start,"end_ms":end,"assumed_cost_pct_each_side":cost*100,"assumed_fee_pct_each_side":FEE*100,"assumed_half_spread_pct":half_spread*100,"assumed_slippage_pct":SLIPPAGE*100,"features":features,"note":"Three chronological segments 50/25/25, fixed rules, next-open execution, costs estimated from current spread, no actual orders; current candidate selection creates historical selection bias; no proof of future profitability.","results":compare_v2(candles,cost)}

    def export_balances():
        raw = get("/api/1.0/balances")
        values = raw.get("data") if isinstance(raw,dict) else raw
        if not isinstance(values,list):
            raise ValueError("UNEXPECTED_BALANCE_SCHEMA")
        result=[]
        for row in values:
            if not isinstance(row,dict):
                continue
            currency=str(row.get("currency","")).upper()
            if not re.fullmatch(r"[A-Z0-9]{1,20}",currency):
                continue
            item={"currency":currency}
            for k in ("available","reserved","staked","total"):
                v=str(row.get(k,""))
                if re.fullmatch(r"-?\d{1,40}(\.\d{1,30})?",v):
                    item[k]=v
            result.append(item)
        if values and not result:
            raise ValueError("NO_VALID_BALANCES")
        return {"mode":"READ_ONLY","as_of_ms":int(time.time()*1000),"balances":result,"scope":"Configured Revolut X account only"}

    @app.get("/revolut-x/export/balances")
    def balance_export():
        secret=os.getenv("YARVIS_EXPORT_TOKEN","")
        supplied=request.headers.get("Authorization","")
        if len(secret)<40 or not hmac.compare_digest(supplied.encode(),("Bearer "+secret).encode()):
            return jsonify(ok=False,reason="AUTH_REQUIRED"),401
        try:
            return jsonify(ok=True,data=export_balances())
        except ReadError as exc:
            return jsonify(ok=False,reason=str(exc)),503
        except Exception:
            return jsonify(ok=False,reason="EXPORT_FAILED"),503

    def research_cycle():
        nonlocal research_state
        try:
            research_self_test()
            market=get_markets()
            report=shortlist(market)
            report["version"]=3
            report["wide_radar"]=wide_radar(market,report["candidates"])
            report["candidates"].extend(report["wide_radar"])
            report["limits"].update({"wide_radar_max_spread_bps":100,"wide_radar_max_candidates":2,"max_total_candidates":8,"history_days":INTERVAL_DAYS})
            report["market_archive"]=publish("markets",market)
            report["tests"]=[]
            for row in report["candidates"]:
                symbol=row["symbol"]
                book=attempt(lambda:get_book(symbol))
                if not book.get("ok"):
                    report["tests"].append({"symbol":symbol,"status":"BOOK_UNAVAILABLE"})
                    continue
                wide = row["selection_reason"]=="WIDE_MOMENTUM_RESEARCH"
                if book["data"]["spread_bps"]>(100 if wide else 20) or min(book["data"]["bid_notional_top20"],book["data"]["ask_notional_top20"])<1000:
                    report["tests"].append({"symbol":symbol,"status":"BOOK_FILTERED"})
                    continue
                for minutes in ((60,240) if wide else INTERVAL_DAYS):
                    r=attempt(lambda:get_test_v2(symbol,minutes,book["data"]["spread_bps"]))
                    if not r.get("ok"):
                        report["tests"].append({"symbol":symbol,"interval_minutes":minutes,"status":r["reason"]})
                        continue
                    result=r["data"]
                    verdict=assess(result)
                    if wide:
                        verdict={k:("WIDE_RESEARCH_ONLY" if v=="FURTHER_FORWARD_VALIDATION_ONLY" else v) for k,v in verdict.items()}
                    report["tests"].append({"symbol":symbol,"interval_minutes":minutes,"status":"SIMULATED","assessment":verdict,"book_spread_bps":book["data"]["spread_bps"],"result":result,"archive":publish("test",result)})
                    time.sleep(0.5)
            report["status"]="COMPLETE"
            report["finished_ms"]=int(time.time()*1000)
            count=sum(t["status"]=="SIMULATED" for t in report["tests"])
            saved=sum(t.get("archive",{}).get("ok",False) for t in report["tests"])
            report["summary"]={"simulated_timeframes":count,"archived_timeframes":saved,"forward_validation_candidates":sum(v=="FURTHER_FORWARD_VALIDATION_ONLY" for t in report["tests"] for v in t.get("assessment",{}).values()),"failed_or_filtered":len(report["tests"])-count}
            with research_lock:
                research_state=report
            print("YARVIS_RESEARCH_V3: "+("PASS" if count and saved==count else "PARTIAL_OR_EMPTY")+" candidates="+str(len(report["candidates"]))+" simulated="+str(count)+" archived="+str(saved)+" further_validation="+str(report["summary"]["forward_validation_candidates"]),flush=True)
            import json
            print("YARVIS_RESEARCH_V3: PUBLIC_SUMMARY "+json.dumps({"summary":report["summary"],"tests":[{"symbol":t["symbol"],"interval_minutes":t.get("interval_minutes"),"status":t["status"],"assessment":t.get("assessment")} for t in report["tests"]]},separators=(",",":")),flush=True)
        except Exception:
            with research_lock:
                research_state={"mode":"RESEARCH_ONLY","status":"CYCLE_FAILED","finished_ms":int(time.time()*1000)}
            print("YARVIS_RESEARCH_V3: FAIL",flush=True)

    def research_worker():
        while True:
            with research_lock:
                research_state["status"]="RUNNING"
            research_cycle()
            time.sleep(3600)

    def momentum_worker():
        nonlocal adaptive_error,fast_report
        # Restore before observing: never overwrite an older checkpoint with empty state.
        while True:
            try:
                restored=load_momentum()
            except Exception:
                restored={"ok":False}
            if restored.get("ok"):
                try:
                    with momentum_lock:
                        momentum.restore(restored)
                        # Do not mix authenticated historical quotes with the new regional feed.
                        if restored["samples"] and restored["samples"][-1].get("source")!="REVOLUT_PUBLIC_EEA":
                            momentum.history.clear()
                            for e in momentum.events:
                                if not e["complete"]:
                                    e["coverage_gap"]=True
                    print("YARVIS_MOMENTUM_ARCHIVE: RESTORE_PASS samples="+str(momentum.restored_samples)+" saved="+str(momentum.saved_samples),flush=True)
                    break
                except (ValueError,TypeError,KeyError):
                    pass
            with momentum_lock:
                momentum.archive_status="RESTORE_RETRY"
                momentum.status="ARCHIVE_UNAVAILABLE"
            print("YARVIS_MOMENTUM_ARCHIVE: RESTORE_RETRY",flush=True)
            time.sleep(60)
        threading.Thread(target=fast_collect_worker,daemon=True,name="yarvis-fast-collector").start()
        while True:
            started_at=time.monotonic()
            result=attempt(get_public_momentum_markets)
            payload=None
            with momentum_lock:
                try:
                    if result["ok"]:
                        old_stamp=momentum.last_stamp
                        momentum.observe(result["data"])
                        if momentum.last_stamp>old_stamp:
                            payload={"market":result["data"],"events":momentum.report()["events"]}
                    else:
                        momentum.error=result["reason"]
                        momentum.status="DATA_UNAVAILABLE"
                except Exception:
                    momentum.error="OBSERVATION_FAILED"
                    momentum.status="DATA_UNAVAILABLE"
            if payload is not None:
                try:
                    saved=save_momentum(payload)
                except Exception:
                    saved={"ok":False}
                with momentum_lock:
                    if saved.get("ok"):
                        momentum.archive_status="SAVED"
                        momentum.saved_samples=saved["saved_samples"]
                    else:
                        momentum.archive_status="SAVE_FAILED"
                print("YARVIS_MOMENTUM_ARCHIVE: "+("SAVE_PASS samples="+str(momentum.saved_samples) if saved.get("ok") else "SAVE_FAILED"),flush=True)
                if adaptive_ready and saved.get("ok"):
                    try:
                        with momentum_lock:
                            history=list(momentum.history)
                        state=yarvis_adaptive.cycle(history)
                        adaptive_error=None
                        print("YARVIS_ADAPTIVE: CYCLE_PASS regime="+state["regime"]+" eligible="+str(state["scanned"])+" cycles="+str(state["cycles"]),flush=True)
                    except Exception:
                        adaptive_error="CYCLE_FAILED"
                        print("YARVIS_ADAPTIVE: CYCLE_FAILED",flush=True)
            time.sleep(max(5,60-(time.monotonic()-started_at)))

    def fast_collect_worker():
        nonlocal fast_report,fast_scalp_report
        try:
            yarvis_fast_quotes.self_test()
            tape=yarvis_fast_quotes.Tape()
            fast_report={"mode":"RESEARCH_ONLY","status":"WARMUP"}
        except Exception as exc:
            fast_report={"mode":"RESEARCH_ONLY","status":"SELF_TEST_OR_DISK_FAILED"}
            print("YARVIS_FAST_QUOTES: START_FAILED "+type(exc).__name__,flush=True)
            return
        def replay_worker():
            nonlocal fast_scalp_report
            while True:
                try:
                    fast_scalp_report=yarvis_fast_scalp.report(tape.replay_rows(compact=True),int(time.time()*1000))
                    print("YARVIS_FAST_SCALP: "+__import__("json").dumps(fast_scalp_report,separators=(",",":"),allow_nan=False),flush=True)
                except Exception as exc:
                    fast_scalp_report={"mode":"PAPER_ONLY","status":"REPLAY_FAILED"}
                    print("YARVIS_FAST_SCALP: REPLAY_FAILED "+type(exc).__name__,flush=True)
                time.sleep(300)
        threading.Thread(target=replay_worker,daemon=True,name="yarvis-fast-replay").start()
        last_summary=0.
        all_count=0
        fallback_state={}
        early=None
        grid_engine=None
        grid_report=None
        grid_log_at=0
        trials=None
        trial_summary={"mode":"PAPER_ONLY","status":"WARMUP"}
        previous_moves={}
        radar_state={}
        radar_report=None
        inventory_symbols=[]
        inventory_stamp=None
        inventory_attempt=-float("inf")
        while True:
            started_at=time.monotonic()
            if started_at>=tape.cooldown:
                try:
                    if started_at-inventory_attempt>=120:
                        inventory_attempt=started_at
                        discovery=attempt(lambda:parse_public_inventory(get_public_json("configuration/pairs",{"region":"EEA"},True)))
                        if discovery["ok"]:
                            inventory_symbols=discovery["data"]
                            inventory_stamp=int(time.time()*1000)
                        else:
                            inventory_stamp=None
                    quick=attempt(lambda:get_public_momentum_markets(fast=True))
                    if quick["ok"]:
                        all_count=quick["data"]["count"]
                        market=quick["data"]
                        now_ms=int(time.time()*1000)
                        stamp=market["as_of_ms"]
                        quotes={r["symbol"]:dict(r,timestamp_ms=stamp) for r in market["tickers"]}
                        from yarvis_market_radar import scan as scan_observed
                        radar_report=scan_verified_inventory(radar_state,inventory_symbols,quotes,now_ms,inventory_stamp,inventory_stamp is not None)
                        confirmed=radar_report["inventory_status"]=="VERIFIED_BY_CALLER"
                        if not confirmed or set(market["observed_inventory"])-set(inventory_symbols):
                            universe=sorted(set(inventory_symbols).union(market["observed_inventory"]))
                            radar_report=scan_observed(fallback_state,universe,quotes,now_ms)
                            radar_report.update(inventory_status="UNVERIFIED",paper_gate="BLOCKED",
                                                inventory_scope="EEA_OBSERVED_AND_CONFIGURED",
                                                exchange_inventory_verified=False,configured_count=len(inventory_symbols))
                        else:
                            radar_report.update(inventory_scope="EEA_PUBLIC_CONFIGURATION",exchange_inventory_verified=True)
                        radar_report["execution_allowed"]=False
                        alarms=log_radar_moves(radar_report,previous_moves,stamp)
                        try:
                            if trials is None:
                                trials=BreakoutTrials()
                            previous_pending=trials.pending
                            old_stamp=trials.last
                            trials.tick(quotes,stamp,now_ms)
                            if trials.last>old_stamp:
                                try:
                                    audit_signals(trials,alarms,previous_pending,quotes,stamp)
                                except Exception as audit_error:
                                    print("YARVIS_AUDIT_ERROR: "+type(audit_error).__name__,flush=True)
                            trial_summary=trials.summary()
                            trial_summary["learning"]=trials.learner.report()
                        except Exception as exc:
                            trial_summary={"mode":"PAPER_ONLY","status":"FAILED","error":type(exc).__name__}
                            print("YARVIS_BREAKOUT_ERROR: "+type(exc).__name__,flush=True)
                        try:
                            if grid_engine is None:
                                from yarvis_forward_grid import PaperGrid
                                grid_engine=PaperGrid()
                            grid_report=grid_engine.tick(quotes,stamp,now_ms)
                            if now_ms-grid_log_at>=60000:
                                print("YARVIS_GRID_FORWARD: "+__import__("json").dumps(grid_report,allow_nan=False),flush=True)
                                grid_log_at=now_ms
                        except Exception as exc:
                            grid_report={"mode":"PAPER_ONLY","status":"ERROR","error":type(exc).__name__}
                            print("GRID_FORWARD_ERROR: "+type(exc).__name__,flush=True)
                        tape.select(market)
                        tape.ingest(market)
                        try:
                            if early is None:
                                from yarvis_early_study import EarlyStudy
                                early=EarlyStudy("/var/data/early_study_v2.json")
                            if radar_report.get("exchange_inventory_verified"):
                                early.tick(quotes,stamp,int(time.time()*1000),get_public_json)
                            trial_summary["early_study"]=early.report()
                        except Exception as exc:
                            trial_summary["early_study"]={"status":"UNAVAILABLE","error":type(exc).__name__}
                    else:
                        reason=quick.get("reason","DATA_UNAVAILABLE")
                        tape.fail(reason)
                        if reason=="PUBLIC_HTTP_429" and ticker_cooldown>time.monotonic():
                            tape.cooldown=ticker_cooldown
                    if started_at-last_summary>=60:
                        fast_report={**tape.summary(),"grid_forward":grid_report,"source_pairs":all_count,"breakout_trials":trial_summary,
                                     "market_radar":radar_report if quick["ok"] else {"mode":"RESEARCH_ONLY","inventory_status":"UNAVAILABLE","coverage":None,"execution_allowed":False},
                                     "status":"COLLECTING" if tape.last and time.time()*1000-tape.last<=15000 else "NO_FRESH_DATA"}
                        print("YARVIS_TRIAL_STATUS: "+__import__("json").dumps(trial_summary),flush=True)
                        compact=dict(fast_report)
                        detail=compact["market_radar"]
                        compact["market_radar"]={k:v for k,v in detail.items() if k!="rows"}
                        compact["market_radar"]["notcoin"]={s:r["status"] for s,r in detail.get("rows",{}).items() if s.startswith("NOT-")}
                        print("YARVIS_FAST_QUOTES: "+__import__("json").dumps(compact,separators=(",",":")),flush=True)
                        last_summary=started_at
                except Exception as exc:
                    print("YARVIS_FAST_QUOTES: COLLECTION_FAILED "+type(exc).__name__,flush=True)
            else:
                fast_report={**fast_report,"status":"RATE_LIMIT_COOLDOWN",
                             "age_seconds":round((time.time()*1000-tape.last)/1000,1) if tape.last else None}
            time.sleep(max(.2,5-(time.monotonic()-started_at)))

    def startup():
        try:
            self_test()
            print("YARVIS_LAB_V1: SELF_TEST_PASS",flush=True)
        except Exception:
            print("YARVIS_LAB_V1: SELF_TEST_FAIL",flush=True)
            return
        for name,fn in [("BALANCES",lambda:get("/api/1.0/balances")),
                        ("ACTIVE_ORDERS",lambda:get("/api/1.0/orders/active",{"limit":1})),
                        ("HISTORY",lambda:get("/api/1.0/orders/historical",{"start_date":int(time.time()*1000)-7*86400000,"end_date":int(time.time()*1000),"limit":1})),
                        ("MARKETS",get_markets),("BOOK",lambda:get_book("BTC-USD")),
                        ("BACKTEST",lambda:get_test("BTC-USD"))]:
            r=attempt(fn)
            if r["ok"]:
                print("YARVIS_LAB_V1: "+name+"_PASS",flush=True)
                if name in {"MARKETS","BACKTEST"}:
                    saved=publish("markets" if name=="MARKETS" else "test",r["data"])
                    print("YARVIS_ARCHIVE_V1: "+name+("_PASS" if saved.get("ok") else "_FAIL"),flush=True)
                if name=="MARKETS":
                    print("YARVIS_LAB_V1: PUBLIC_MARKET_COUNT "+str(r["data"]["count"]),flush=True)
                if name=="BACKTEST":
                    import json
                    print("YARVIS_LAB_V1: PUBLIC_PAPER_TEST "+json.dumps(r["data"],separators=(",",":")),flush=True)
            else:
                print("YARVIS_LAB_V1: "+name+"_FAIL "+r["reason"],flush=True)
        if os.getenv("YARVIS_ARCHIVE_ROLE")=="sender":
            threading.Thread(target=research_worker,daemon=True,name="yarvis-research").start()

    def start_local_momentum():
        nonlocal adaptive_ready,adaptive_error
        if os.getenv("YARVIS_ARCHIVE_ROLE")=="receiver":
            try:
                momentum_self_test()
                try:
                    yarvis_adaptive.self_test()
                    adaptive_ready=True
                    adaptive_error=None
                    print("YARVIS_ADAPTIVE: SELF_TEST_PASS",flush=True)
                except Exception:
                    adaptive_error="SELF_TEST_FAILED"
                    print("YARVIS_ADAPTIVE: SELF_TEST_FAIL",flush=True)
                print("YARVIS_EARLY_MOMENTUM: SELF_TEST_PASS",flush=True)
                threading.Thread(target=momentum_worker,daemon=True,name="yarvis-early-momentum").start()
            except Exception:
                with momentum_lock:
                    momentum.status="SELF_TEST_FAILED"
                print("YARVIS_EARLY_MOMENTUM: SELF_TEST_FAIL",flush=True)

    @app.before_request
    def lab_probe():
        nonlocal started
        with lock:
            if not started:
                started = True
                if os.getenv("YARVIS_ARCHIVE_ROLE")=="receiver":
                    threading.Thread(target=start_local_momentum,daemon=True,name="yarvis-local-startup").start()
                else:
                    threading.Thread(target=startup,daemon=True,name="yarvis-lab-probe").start()

    def candle_study_report():
        import json
        from pathlib import Path
        try:
            return json.loads(Path(__file__).with_name("yarvis_candle_study_results.json").read_text())
        except (OSError,ValueError):
            return {"status":"UNAVAILABLE"}

    def local_momentum_report():
        with momentum_lock:
            report=momentum.report()
        report.update(version=3,collector="PERSISTENT_RENDER_STARTER",market_source="REVOLUT_PUBLIC_EEA",fast_quotes={**fast_report,"fast_scalp":fast_scalp_report},candle_study=candle_study_report())
        report["age_seconds"]=round((time.time()*1000-report["as_of_ms"])/1000,1) if report["as_of_ms"] else None
        if report["age_seconds"] is not None and report["age_seconds"]>150:
            report["status"]="STALE_DATA"
            report["candidates"]=[]
        report["note"]="Minute public Revolut X EEA ticker snapshots and simulated outcomes. Collector runs on existing persistent Starter server, independent of free dashboard. No private API credentials, no live orders. Gaps invalidate continuous windows; no volume acceleration or depth confirmation yet. Up to 500 recorded events."
        try:
            report["adaptive"]=yarvis_adaptive.report() if adaptive_ready else {"status":"UNAVAILABLE","error":adaptive_error}
            if adaptive_error:
                report["adaptive"]["error"]=adaptive_error
        except Exception:
            report["adaptive"]={"status":"UNAVAILABLE","error":"REPORT_FAILED"}
        return report

    @app.get("/revolut-x/archive/momentum/report")
    def archive_momentum_report():
        token=os.getenv("YARVIS_ARCHIVE_TOKEN","")
        supplied=request.headers.get("Authorization","")
        if os.getenv("YARVIS_ARCHIVE_ROLE")!="receiver" or len(token)<40 or not hmac.compare_digest(supplied.encode(),("Bearer "+token).encode()):
            return jsonify(ok=False,reason="AUTH_REQUIRED"),401
        return jsonify(ok=True,data=local_momentum_report())

    @app.get("/revolut-x/lab")
    def lab_page():
        response=Response(HTML, mimetype="text/html")
        response.headers["Content-Security-Policy"]="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["X-Content-Type-Options"]="nosniff"
        return response

    @app.get("/revolut-x/lab/data")
    def lab_data():
        if not require_token():
            return jsonify({"ok":False,"reason":"AUTH_REQUIRED"}),401
        kind=request.args.get("kind","portfolio")
        try:
            if kind=="portfolio":
                result=get_portfolio()
            elif kind=="markets":
                result=get_markets()
                result["archive"]=publish("markets",result)
            elif kind=="book":
                result=get_book(clean_symbol(request.args.get("symbol","BTC-USD")))
            elif kind=="test":
                result=get_test(clean_symbol(request.args.get("symbol","BTC-USD")))
                result["archive"]=publish("test",result)
            elif kind=="archive":
                result=relay("/status")
            elif kind=="momentum":
                if os.getenv("YARVIS_ARCHIVE_ROLE")=="receiver":
                    result=local_momentum_report()
                else:
                    remote=relay("/momentum/report")
                    if not remote.get("ok"):
                        return jsonify(ok=False,reason="MOMENTUM_COLLECTOR_UNAVAILABLE"),503
                    result=remote["data"]
            elif kind=="research":
                with research_lock:
                    result=dict(research_state)
                result["note_runtime"]="Hourly cycle while main worker is running; Render free sleep or restart can interrupt it. Research only; no trading."
            else:
                return jsonify({"ok":False,"reason":"UNKNOWN_QUERY"}),400
            return jsonify({"ok":True,"data":result})
        except ReadError as exc:
            return jsonify({"ok":False,"reason":str(exc)}),503
        except ValueError as exc:
            return jsonify({"ok":False,"reason":str(exc) if re.fullmatch(r"[A-Z_]{1,60}",str(exc)) else "DATA_VALIDATION_FAILED"}),422
        except Exception:
            return jsonify({"ok":False,"reason":"UNEXPECTED_ERROR"}),503

HTML = """<!doctype html><html lang="sr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>YARVIS Revolut X Lab</title><style>
*{box-sizing:border-box}body{font:15px system-ui,sans-serif;background:#10151d;color:#eef2f6;margin:0;padding:16px;max-width:1000px;margin:auto}h1{font-size:23px;margin:6px 0}h2{font-size:17px}p{color:#bac5d2;line-height:1.5}section{border:1px solid #354354;border-radius:12px;padding:14px;margin:12px 0;background:#19222d}input,button,select{font:inherit;border:1px solid #46566a;border-radius:8px;padding:10px;background:#111b26;color:#fff;max-width:100%}input{width:100%;margin:6px 0}button{background:#245d80;cursor:pointer;margin:4px}button:disabled{opacity:.5}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;padding:7px;border-bottom:1px solid #354354}th{color:#a6bfd8}.scroll{overflow-x:auto}.tag{color:#7ee0b1;font-weight:bold}small{color:#bac5d2}</style></head><body>
<h1>YARVIS Revolut X Lab V2</h1><p class="tag">READ ONLY · PAPER TEST · NEMA STVARNIH NALOGA</p>
<section><h2>Zaštićeni pristup</h2><p>Unesi postojeći PAPER_API_TOKEN iz Render Environment, ne Revolut ključ. Token se ne čuva u browseru niti ide u URL.</p><input id="token" type="password" autocomplete="off" placeholder="PAPER_API_TOKEN"><button id="clear">Zaključaj</button></section>
<section><h2>Portfolio i tržište</h2><button data-kind="portfolio">Očitaj portfolio i naloge</button><button data-kind="markets">Skeniraj sve parove</button><button data-kind="archive">Status trajne arhive</button><button data-kind="research">Automatski skener V3 i paper testovi</button><button data-kind="momentum">Scalping terminal / Momentum</button><button id="autoScalp">Automatsko osvežavanje: ISKLJUČENO</button><h2>Knjiga naloga i test strategija</h2><input id="symbol" value="BTC-USD" maxlength="41" placeholder="BTC-USD"><button data-kind="book">Knjiga naloga</button><button data-kind="test">Test 3 strategije</button><p><small>XRP/XPR su isključeni iz testa. Rezultati su simulacija, ne signal za trgovanje.</small></p></section>
<section><h2 id="status">Rezultat</h2><button id="backup" disabled>Sačuvaj rezultat na telefon (JSON)</button><div class="scroll" id="output"></div></section>
<script>
const token=document.getElementById("token"), output=document.getElementById("output"), status=document.getElementById("status");
let generation=0,lastResult=null,lastKind="";const backup=document.getElementById("backup");
backup.onclick=()=>{if(!lastResult)return;const url=URL.createObjectURL(new Blob([JSON.stringify({kind:lastKind,downloaded_at:new Date().toISOString(),data:lastResult},null,2)],{type:"application/json"}));const a=document.createElement("a");a.href=url;a.download="YARVIS-"+lastKind+"-"+new Date().toISOString().replace(/[:.]/g,"-")+".json";document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000)};
function table(data,keys){const t=document.createElement("table"),h=t.createTHead().insertRow();keys.forEach(k=>{const th=document.createElement("th");th.textContent=k;h.append(th)});const b=t.createTBody();data.forEach(r=>{const row=b.insertRow();keys.forEach(k=>{const c=row.insertCell();c.textContent=r[k]??"—";if(k==="net_eur"||k==="net_realized_eur"||k==="net_unrealized_eur"||k==="unrealized_eur"){const n=Number(r[k]);if(Number.isFinite(n))c.style.color=n>0?"#7ee0b1":n<0?"#ff8b8b":""}})});output.append(t)}
let scalpTimer=null;
const scalpButton=document.querySelector('[data-kind="momentum"]'),autoScalp=document.getElementById("autoScalp");
function stopAuto(){if(scalpTimer!==null)clearInterval(scalpTimer);scalpTimer=null;autoScalp.textContent="Automatsko osvežavanje: ISKLJUČENO"}
autoScalp.onclick=()=>{if(scalpTimer!==null){stopAuto();return}if(!token.value.trim()){status.textContent="Prvo unesi pristupni token";return}autoScalp.textContent="Automatsko osvežavanje: UKLJUČENO";scalpButton.click();scalpTimer=setInterval(()=>{if(!token.value.trim()){stopAuto();return}if(!scalpButton.disabled)scalpButton.click()},60000)};
function scalpView(d){
 const study=d.candle_study;
 if(study?.experiments){const title=document.createElement("h2");title.textContent="Istorijska validacija 2% neto · odvojeni periodi";output.append(title);for(const e of study.experiments){const p=document.createElement("p");p.textContent=e.interval_minutes+" min · "+e.candles+" sveća · kandidati: "+e.candidates.length;output.append(p);table(Object.entries(e.results).map(([name,v])=>({name,development:v.development.net_eur,validation:v.validation.net_eur,holdout:v.holdout.net_eur,stress:v.holdout_stress.net_eur,targets:v.holdout.targets,status:v.status})),["name","development","validation","holdout","stress","targets","status"]);}}
 const grid=d.fast_quotes?.grid_forward;
 if(grid?.pairs){
   const h=document.createElement("h2");
   h.textContent="Spot Grid · simulacija od pokretanja · 25 € po paru · korak 0,5%";
   output.append(h);
   table(Object.entries(grid.pairs).map(([par,p])=>({par,stanje:p.status,otvoreno:p.open_lots,ciklusi:p.cycles,stop:p.stopped_lots,neto_EUR:p.net_eur})),["par","stanje","otvoreno","ciklusi","stop","neto_EUR"]);
 }
 const fast=d.fast_quotes?.fast_scalp;
 if(fast){const title=document.createElement("h2");title.textContent="5-sekundni PAPER test · istorijski i budući odvojeno";output.append(title);const results=[];for(const cohort of ["historical_replay","forward"]){for(const [name,v] of Object.entries(fast[cohort]||{}))results.push({cohort,name,...v})}table(results,["cohort","name","target_net_pct","max_hold_seconds","target_hits","target_hits_last_hour","target_hit_pct","closed","wins","net_eur","invalid_trades","status"]);}
 const s=d.adaptive?.scalp_research;
 if(!s){const p=document.createElement("p");p.textContent="Scalp rezultati još nisu dostupni.";output.append(p);return}
 const p=document.createElement("p");p.textContent="PAPER ONLY · Fiksni i procentualni ciljevi · Poslednji podatak: "+(s.as_of_ms?new Date(s.as_of_ms).toLocaleString():"nema");output.append(p);
 const rows=Object.entries(s.portfolios||{}).map(([name,v])=>({name,...v}));
 table(rows.map(v=>({...v,unrealized_eur:v.mark?.unrealized_eur,equity_eur:v.mark?.equity_eur,target_hits:v.recent_statistics?.own_target_hits})),["name","target_rule","initial_eur","cash_eur","allocated_eur","net_realized_eur","unrealized_eur","equity_eur","closed","wins","target_hits","open","closed_last_hour","gap_trades","max_drawdown_pct"]);
 for(const v of rows){const h=document.createElement("h2");h.textContent=v.name+" · poslednji trejdovi (simulacija)";output.append(h);if(v.mark?.positions?.length){table(v.mark.positions,["symbol","pattern","age_minutes","cost_eur","net_unrealized_eur","target_net_pct","gap"])}const trades=(v.recent||[]).slice().reverse().map(t=>({...t,exit:new Date(t.exit_ms).toLocaleTimeString(),net_eur:(t.net_eur>0?"+":"")+Number(t.net_eur).toFixed(4)}));table(trades,["exit","symbol","pattern","cost_eur","net_eur","reason"])}
}
function pre(data){const el=document.createElement("pre");el.textContent=JSON.stringify(data,null,2);output.append(el)}
document.getElementById("clear").onclick=()=>{stopAuto();generation++;token.value="";lastResult=null;lastKind="";backup.disabled=true;output.replaceChildren();status.textContent="Zaključano"};
for(const btn of document.querySelectorAll("[data-kind]"))btn.onclick=async()=>{if(!token.value.trim()){status.textContent="Prvo unesi pristupni token";return}const id=++generation;const k=btn.dataset.kind;if(k!=="momentum")stopAuto();lastResult=null;lastKind="";backup.disabled=true;status.textContent="Učitavanje…";output.replaceChildren();btn.disabled=true;try{const url="/revolut-x/lab/data?"+new URLSearchParams({kind:k,symbol:document.getElementById("symbol").value});const res=await fetch(url,{headers:{Authorization:"Bearer "+token.value.trim()},cache:"no-store",credentials:"omit",referrerPolicy:"no-referrer"});const data=await res.json();if(id!==generation)return;if(!res.ok||!data.ok){status.textContent="Greška: "+(data.reason||res.status);return}status.textContent="Rezultat · "+new Date().toLocaleString();const d=data.data;lastResult=d;lastKind=k;backup.disabled=false;if(k==="markets"){const p=document.createElement("p");p.textContent="Broj parova: "+d.count+" · Vreme izvora: "+new Date(d.as_of_ms).toLocaleString();output.append(p);table(d.tickers,["symbol","bid","ask","spread_bps","change_24h_pct","quote_volume_24h","volume_estimated","excluded_from_strategy"])}else if(k==="research"){const p=document.createElement("p");p.textContent="Status: "+d.status+" · Kandidata: "+(d.candidates?.length??0);output.append(p);if(d.candidates)table(d.candidates,["symbol","selection_reason","change_24h_pct","spread_bps","quote_volume_24h"]);if(d.tests){const rows=d.tests.flatMap(t=>t.result?Object.entries(t.result.results).map(([strategy,r])=>({symbol:t.symbol,minutes:t.interval_minutes,strategy,development:r.development.net_return_pct,validation:r.validation?.net_return_pct,holdout:r.holdout.net_return_pct,assessment:t.assessment[strategy]})):[{symbol:t.symbol,minutes:t.interval_minutes,assessment:t.status}]);table(rows,["symbol","minutes","strategy","development","validation","holdout","assessment"])}pre(d)}else if(k==="portfolio"){const b=d.balances;if(b.ok&&Array.isArray(b.data))table(b.data,["currency","available","reserved","staked","total"]);else pre(b);pre({active_orders:d.active_orders,historical_orders_last_30d_first_page:d.historical_orders_last_30d_first_page,note:d.note,as_of_ms:d.as_of_ms})}else if(k==="test"){const list=Object.entries(d.results).flatMap(([s,v])=>Object.entries(v).map(([period,r])=>({strategy:s,period,...r})));table(list,["strategy","period","trades","net_return_pct","win_rate_pct","max_drawdown_pct"]);pre({...d,results:undefined})}else if(k==="momentum"){scalpView(d);pre(d)}else pre(d)}catch(e){if(id===generation)status.textContent="Mrežna greška ili server nije dostupan"}finally{btn.disabled=false}};
</script></body></html>"""
