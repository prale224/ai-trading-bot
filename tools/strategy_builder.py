"""YARVIS Strategy Builder v2 — offline PAPER research, no order execution.
python -m tools.strategy_builder --symbol ETH-EUR --capital 100
python -m tools.strategy_builder --csv candles.csv --capital 100
python -m tools.strategy_builder --self-test
CSV: timestamp (UTC ISO8601),open,high,low,close,volume. Closed 15m candles only.
Optional --strategies rules.json: list of declarative rule objects.
"""
import argparse
import csv
import json
import math
import re
import time
from urllib.request import urlopen
from urllib.error import HTTPError
from urllib.parse import urlencode
from datetime import datetime, timezone, timedelta
from statistics import mean

STEP = timedelta(minutes=15)
WARM = 200
REQUIRED = {"name", "kind", "fast", "slow", "rsi", "volume", "stop", "target", "atr_min"}
EXTRA = [("momentum",12,48,55), ("pullback",12,48,50),
         ("band_return",20,50,45), ("squeeze",20,80,55),
         ("vwap_reclaim",24,96,50), ("false_break",20,60,45),
         ("ema_cross",9,26,50), ("range_expansion",14,50,55)]
KINDS = {x[0] for x in EXTRA} | {"trend", "breakout", "reversion"}

def validate(s):
    if not isinstance(s, dict) or set(s) != REQUIRED or s["kind"] not in KINDS:
        raise ValueError("Invalid strategy schema")
    if not isinstance(s["name"], str) or not s["name"].strip():
        raise ValueError("Invalid strategy name")
    for k in REQUIRED - {"name", "kind"}:
        if type(s[k]) not in (int, float) or not math.isfinite(s[k]):
            raise ValueError("Invalid parameter: " + k)
    if type(s["fast"]) is not int or type(s["slow"]) is not int or not 2 <= s["fast"] < s["slow"] <= WARM:
        raise ValueError("Invalid periods")
    if not 0 <= s["rsi"] <= 100 or not 0 <= s["volume"] <= 10 or not 0 < s["stop"] <= .1 or not 0 < s["target"] <= .3 or not 0 <= s["atr_min"] <= .1:
        raise ValueError("Invalid thresholds")
    return s

def generate():
    return [validate(dict(name=f"{k}-{f}-{l}-{r}-{v}-{t}",kind=k,fast=f,slow=l,rsi=r,volume=v,stop=.01,target=t,atr_min=.0005))
            for k, f, l, r in [("trend",20,50,45),("trend",50,200,45),("breakout",10,40,55),("reversion",10,50,30)] + EXTRA
            for v in (1,1.5) for t in (.015,.02)]

def session_lengths(rows, spec):
    """Fixed local session, e.g. America/New_York,09:30,26. No overnight positions."""
    from zoneinfo import ZoneInfo
    zone, start, count = spec.split(",")
    zone = ZoneInfo(zone)
    start = datetime.strptime(start, "%H:%M").time()
    count = int(count)
    if not 2 <= count <= 96 or not rows or len(rows) % count:
        raise ValueError("Incomplete sessions")
    for i, row in enumerate(rows):
        if i % count == 0:
            anchor = row[0]
            if anchor.astimezone(zone).time() != start:
                raise ValueError("Unexpected session start")
        if row[0] != anchor + (i % count)*STEP:
            raise ValueError("Missing intraday bar")
    return count

def load_csv(path, session=None):
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = []
        for x in csv.DictReader(f):
            t = datetime.fromisoformat(x["timestamp"].replace("Z","+00:00"))
            if t.tzinfo is None:
                raise ValueError("Timezone required")
            t = t.astimezone(timezone.utc)
            o,h,l,c,v = (float(x[k]) for k in ("open","high","low","close","volume"))
            if not all(map(math.isfinite,(o,h,l,c,v))) or not 0 < l <= min(o,c) <= max(o,c) <= h or v < 0:
                raise ValueError("Invalid OHLCV")
            if t.minute % 15 or t.second or t.microsecond or t+STEP > datetime.now(timezone.utc):
                raise ValueError("Unaligned or unfinished candle")
            if rows and (t <= rows[-1][0] or (not session and t-rows[-1][0] != STEP)):
                raise ValueError("Missing or duplicated candle")
            rows.append((t,o,h,l,c,v))
    if session: session_lengths(rows, session)
    return rows

def load_revolut(symbol, days=90, until=None):
    """Public GET only. Reject incomplete or conflicting data, no synthetic fill."""
    if not re.fullmatch(r"[A-Z0-9]{2,20}-EUR",symbol):
        raise ValueError("Use an EUR spot symbol, e.g. ETH-EUR")
    end = int(time.time()*1000)//900000*900000
    if until:
        dt = datetime.fromisoformat(until.replace("Z","+00:00"))
        if dt.tzinfo is None or dt.timestamp() % 900 or dt.timestamp()*1000 > end:
            raise ValueError("Expected closed 15m boundary with timezone")
        end = int(dt.timestamp())*1000
    start = end-(WARM+days*96)*900000
    rows = []
    for a in range(start,end,1000*900000):
        b = min(end,a+1000*900000)
        query = urlencode(dict(interval=15,region="EEA",since=a,until=b-1))
        for attempt in range(3):
            try:
                with urlopen(f"https://revx.revolut.com/api/1.0/public/candles/{symbol}?{query}",timeout=25) as response:
                    payload = json.load(response)
                break
            except HTTPError as exc:
                if exc.code != 429 or attempt == 2:
                    raise
                delay = exc.headers.get("Retry-After", "")
                time.sleep(int(delay) if delay.isdigit() else 5*(attempt+1))
        if payload["metadata"]["region"] != "EEA":
            raise ValueError("Unexpected region")
        page = {}
        for x in payload["data"]:
            ts = int(x["start"])
            values = tuple(float(x[k]) for k in ("open","high","low","close","volume"))
            o,h,l,c,v = values
            if not all(map(math.isfinite,values)) or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:
                raise ValueError("Invalid public candle")
            if ts in page and page[ts] != values:
                raise ValueError("Conflicting candle")
            page[ts] = values
        if sorted(page) != list(range(a,b,900000)):
            raise ValueError(f"{symbol}: missing or unexpected candles; no report produced")
        rows.extend((datetime.fromtimestamp(ts/1000,timezone.utc),*page[ts]) for ts in sorted(page))
        time.sleep(1.15)
    return rows

def features(rows, periods):
    c = [x[4] for x in rows]
    emas = {}
    for p in periods:
        a = 2/(p+1)
        vals = [c[0]]
        for x in c[1:]:
            vals.append(a*x+(1-a)*vals[-1])
        emas[p] = vals
    tr = [rows[0][2]-rows[0][3]] + [max(x[2]-x[3],abs(x[2]-rows[i-1][4]),abs(x[3]-rows[i-1][4])) for i,x in enumerate(rows) if i]
    out = []
    for i,x in enumerate(rows):
        if i < WARM-1:
            out.append(None)
            continue
        d = [c[j]-c[j-1] for j in range(i-13,i+1)]
        up,down = sum(max(y,0) for y in d),sum(max(-y,0) for y in d)
        rsi = 100*up/(up+down) if up+down else 50
        vol = mean(y[5] for y in rows[i-20:i])
        out.append((rsi,mean(tr[i-13:i+1])/c[i],x[5]/vol if vol else 0))
    return emas,out

def signal(rows, feat, s, i):
    e, fs = feat
    if fs[i] is None: return False
    r,a,v = fs[i]
    if a < s["atr_min"] or v < s["volume"]: return False
    c = rows[i][4]
    fast,slow = e[s["fast"]][i],e[s["slow"]][i]
    if s["kind"] == "trend": return c > fast > slow and r >= s["rsi"]
    if s["kind"] == "breakout": return r >= s["rsi"] and c > max(x[2] for x in rows[i-s["fast"]:i])
    kind = s["kind"]
    if kind == "reversion": return c < fast and r <= s["rsi"]
    n, m = s["fast"], s["slow"]
    prev = rows[i-1][4]
    threshold = s["rsi"]
    if kind == "momentum":
        return c > rows[i-n][4] and c > rows[i-m][4] and r >= threshold
    if kind == "pullback":
        return fast > slow and prev <= e[n][i-1] and c > fast and r >= threshold
    if kind == "ema_cross":
        return fast > slow and e[n][i-1] <= e[m][i-1] and r >= threshold
    bars = rows[i-n:i]
    if kind == "false_break":
        floor = min(x[3] for x in bars)
        return rows[i][3] < floor < c and c > rows[i][1] and r <= threshold
    if kind == "vwap_reclaim":
        volume = sum(x[5] for x in bars)
        if not volume: return False
        level = sum((x[2]+x[3]+x[4])*x[5] for x in bars)/(3*volume)
        return prev <= level < c and c > slow and r >= threshold
    if kind == "band_return":
        center = sum(x[4] for x in bars)/n
        lower = center - 2*(sum((x[4]-center)**2 for x in bars)/n)**.5
        return prev < lower <= c and r <= threshold
    high = max(x[2] for x in bars)
    if kind == "squeeze":
        width = high - min(x[3] for x in bars)
        history = rows[i-m:i]
        total = max(x[2] for x in history)-min(x[3] for x in history)
        return width < .4*total and c > high and r >= threshold
    if kind == "range_expansion":
        avg = sum(x[2]-x[3] for x in bars)/n
        return c-rows[i][1] > 1.5*avg and c > slow and r >= threshold
    raise ValueError("Unknown rule")

def backtest(rows, feat, s, start, end, capital=100, fee=.0009, friction=.0005, session_bars=None):
    # Signal at previous close, entry next open; conservative stop first; gap-aware exits.
    cash,units,entry,peak,dd = capital,0,0,capital,0
    trades,wins,fees = 0,0,0
    basis = 0
    def exit_at(price):
        nonlocal cash,units,trades,wins,fees
        gross = units*price*(1-friction)
        charge = gross*fee
        net = gross-charge
        cash += net
        fees += charge
        wins += net > basis
        trades += 1
        units = 0
    for i in range(start,end):
        _,o,h,l,c,_ = rows[i]
        if not units and (not session_bars or i % session_bars) and rows[i-1][5] > 0 and signal(rows,feat,s,i-1):
            basis = cash*.25
            gross = basis/(1+fee)
            fees += gross*fee
            entry = o*(1+friction)
            units = gross/entry
            cash -= basis
        if units:
            stop,target = entry*(1-s["stop"]),entry*(1+s["target"])
            if o <= stop: exit_at(o)
            elif o >= target: exit_at(o)
            elif l <= stop: exit_at(stop)
            elif h >= target: exit_at(target)
        if units and (i == end-1 or (session_bars and (i+1) % session_bars == 0)): exit_at(c)
        eq = cash+units*c*(1-friction)*(1-fee)
        peak = max(peak,eq)
        dd = max(dd,1-eq/peak)
    return dict(net_pct=round(100*(cash/capital-1),5),max_drawdown_pct=round(100*dd,5),
                trades=trades,wins=wins,fees=round(fees,6))

def evaluate(rows, strategies, capital, fee, friction, days=90, holdout_days=30, session_bars=None):
    size = session_bars or 96
    if not 7 <= holdout_days < days <= 90 or len(rows) < WARM+days*size: raise ValueError("Insufficient history or invalid split")
    feat = features(rows,{s[k] for s in strategies for k in ("fast","slow")})
    end = len(rows)
    start = end-days*size
    split = end-holdout_days*size
    ranked = []
    for s in strategies:
        train = backtest(rows,feat,s,start,split,capital,fee,friction,session_bars)
        ranked.append((s,train))
    ranked.sort(key=lambda x:(x[1]["net_pct"],-x[1]["max_drawdown_pct"]),reverse=True)
    results = []
    seen = set()
    for s,train in ranked:
        if s["kind"] in seen: continue
        seen.add(s["kind"])
        if len(seen) > 2: break
        holdout = backtest(rows,feat,s,split,end,capital,fee,friction,session_bars)
        stress = backtest(rows,feat,s,split,end,capital,fee,friction*2,session_bars)
        windows = {str(d):backtest(rows,feat,s,end-d*size,end,capital,fee,friction,session_bars) for d in (7,30,90) if d <= days}
        passes = all(x["net_pct"]>0 and x["trades"]>=10 and x["max_drawdown_pct"]<=5 for x in (train,holdout,stress))
        results.append(dict(strategy=s,train=train,holdout=holdout,stress=stress,windows=windows,
                            status="RESEARCH_CANDIDATE" if passes else "REJECTED"))
    return dict(mode="RESEARCH_ONLY",session_bars=session_bars,fee_per_side=fee,friction_per_side=friction,
                training_candidates=len(ranked),training_ranking=[dict(name=s["name"],**r) for s,r in ranked],
                selected=results,train_days=days-holdout_days,holdout_days=holdout_days,holdout_note="Best per family, top two families selected on training only. Summary windows overlap.")

def self_test():
    t=datetime(2020,1,1,tzinfo=timezone.utc)
    rows=[(t+i*STEP,100,103,97,100,100) for i in range(WARM+90*96)]
    s=generate()[0]
    f=features(rows,{s["fast"],s["slow"]})
    assert not signal(rows,f,s,WARM)
    assert backtest(rows,f,s,WARM,len(rows))["trades"]==0
    # Manually injected causal signal, both TP and SL reached => stop first.
    e,fs=f
    e[s["fast"]][WARM-1]=99
    e[s["slow"]][WARM-1]=98
    fs[WARM-1]=(60,.01,2)
    result=backtest(rows,f,s,WARM,WARM+1)
    assert result["trades"]==1 and result["net_pct"]<0 and result["fees"]>0
    report=evaluate(rows,generate(),100,.0009,.0005)
    assert len(report["selected"])==2 and all(r["status"]=="REJECTED" for r in report["selected"])
    assert len(generate()) == 48 and len(KINDS) == 11
    assert len({x["strategy"]["kind"] for x in report["selected"]}) == 2
    assert session_lengths(rows[:26], "UTC,00:00,26") == 26
    try:
        session_lengths(rows[:10]+rows[11:27], "UTC,00:00,26")
    except ValueError:
        pass
    else:
        raise AssertionError("Session gap accepted")
    flat = [(x[0],100,100,100,100,100) for x in rows[:204]]
    assert backtest(flat,f,s,200,204,session_bars=4)["trades"] == 0
    e[s["fast"]][200],e[s["slow"]][200],fs[200] = 99,98,(60,.01,2)
    assert backtest(flat,f,s,200,204,session_bars=4)["trades"] == 1
    print("SELF_TEST_OK: no-signal, stop-first, fees, rejection")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group()
    source.add_argument("--csv"); source.add_argument("--symbol")
    p.add_argument("--cfd-session", help="CSV only. Zone,local start,bars per session. Days count complete sessions. Requires explicit costs and volume.")
    p.add_argument("--until", help="Exclusive end for public history, ISO timestamp with offset")
    p.add_argument("--strategies")
    p.add_argument("--capital",type=float,default=100)
    p.add_argument("--fee",type=float,default=None)
    p.add_argument("--friction",type=float,default=None)
    p.add_argument("--days",type=int,default=90)
    p.add_argument("--holdout-days",type=int,default=30)
    p.add_argument("--self-test",action="store_true")
    a=p.parse_args()
    if a.self_test: self_test(); return
    if not (a.csv or a.symbol): p.error("--csv or --symbol required")
    if a.until and not a.symbol: p.error("--until requires --symbol")
    if a.cfd_session and (not a.csv or a.fee is None or a.friction is None):
        p.error("CFD needs CSV, --fee and --friction per side")
    if a.fee is None: a.fee = .0009
    if a.friction is None: a.friction = .0005
    if not all(map(math.isfinite,(a.capital,a.fee,a.friction))) or a.capital<=0 or not 0<=a.fee<.1 or not 0<=a.friction<.1:
        p.error("Invalid costs/capital")
    if a.strategies:
        with open(a.strategies,encoding="utf-8") as f: strategies=[validate(s) for s in json.load(f)]
    else: strategies=generate()
    if not 2<=len(strategies)<=100 or len({s["name"] for s in strategies})!=len(strategies):
        p.error("Need 2-100 unique strategies")
    if not 7 <= a.holdout_days < a.days <= 90: p.error("Invalid days")
    rows = load_csv(a.csv,a.cfd_session) if a.csv else load_revolut(a.symbol,a.days,a.until)
    bars = session_lengths(rows,a.cfd_session) if a.cfd_session else None
    if bars and not any(x[5] for x in rows): p.error("Volume required")
    report = evaluate(rows,strategies,a.capital,a.fee,a.friction,a.days,a.holdout_days,bars)
    report.update(session=a.cfd_session, direction="LONG_ONLY", leverage=1)
    report.update(source="CSV" if a.csv else "REVOLUT_X_PUBLIC_EEA", symbol=a.symbol, first_candle=rows[0][0].isoformat(), last_candle=rows[-1][0].isoformat())
    print(json.dumps(report,indent=2))

if __name__=="__main__":
    main()

