"""Isolated spot PAPER hypothesis, inspired by ScienceDirect PII S0927539823000956
(cross-predictability theme only, not a replication). No exchange interface.
Use disjoint time blocks, paired fills, and a fixed prospective boundary.
"""
from collections import deque
from math import isfinite

START = 1797706800000  # 2026-12-19 19:00 UTC
ETH = "ETH-EUR"
FOLLOW = ("SOL-EUR", "ADA-EUR", "SUI-EUR", "DOGE-EUR")
COST = .0014
SIZE = 25.


def price(row, name, entry=True):
    q = row["quotes"].get(name)
    if not q or len(q)<4 or not all(isfinite(x) for x in q[:4]):
        return None
    b,a,_,v = q[:4]
    if not 0 < b <= a or (entry and (a/b > 1.0015 or v < 100000)):
        return None
    return q


def change(old, new, name):
    a,b = price(old,name),price(new,name)
    if a and b:
        return (b[0]+b[1])/(a[0]+a[1])-1


def block(rows):
    out = {}
    for key in ("eth_up","eth_down"):
        out[key] = dict(signals=0, closed=0, invalid=0, canceled=0, cash_eur=0.,
                        follower=dict(net=0., wins=0, peak=0., drawdown=0.),
                        eth=dict(net=0., wins=0, peak=0., drawdown=0.))
    history = deque()
    active = None
    last = None
    for row in rows:
        t = row["stamp"]
        if last is not None and t <= last:
            continue
        if row.get("gap") or (last is not None and t-last>15000):
            if active:
                stats["invalid" if entry else "canceled"] += 1
                for side in ("follower","eth"):
                    stats[side].pop("marked",None)
            active = None
            history.clear()
        last = t
        history.append(row)
        while history and history[0]["stamp"] < t-70000:
            history.popleft()
        if active:
            quotes = [price(row,s,not entry) for s in (active,ETH)]
            if not all(quotes):
                if entry:
                    for side in ("follower","eth"):
                        stats[side].pop("marked",None)
                stats["invalid" if entry else "canceled"] += 1
                active = None
                continue
            if not entry:
                entry = [q[1] for q in quotes]
                opened = t
            for side,q,ask in zip(("follower","eth"),quotes,entry):
                leg = stats[side]
                net = SIZE*(q[0]*(1-COST)/(ask*(1+COST))-1)
                equity = leg["net"]+net
                leg["peak"] = max(leg["peak"],equity)
                leg["drawdown"] = max(leg["drawdown"],leg["peak"]-equity)
                leg["marked"] = equity
                if t-opened >= 180000:
                    leg["net"] = equity
                    leg["wins"] += int(net>0)
            if t-opened >= 180000:
                stats["closed"] += 1
                active = None
            continue
        old = history[0]
        if t-old["stamp"] < 60000:
            continue
        move = change(old,row,ETH)
        if move is None or abs(move)<.001:
            continue
        choices = []
        for s in FOLLOW:
            m = change(old,row,s)
            if m is not None and abs(m)<=abs(move)/2:
                choices.append((abs(m),s))
        if choices:
            active = min(choices)[1]
            stats = out["eth_up" if move>0 else "eth_down"]
            stats["signals"] += 1
            entry = None
    if active:
        stats["unfinished"] = active
    for stats in out.values():
        for side in ("follower","eth"):
            leg = stats[side]
            for k,v in leg.items():
                leg[k] = round(v,6)
    return out


def study(rows, now):
    rows = list(rows)
    return dict(mode="PAPER_ONLY", execution_allowed=False, start_ms=START,
                as_of=now, size=SIZE, per_side=COST,
                replay=block(r for r in rows if r["stamp"]<START and r["stamp"]<=now),
                forward=block(r for r in rows if START<=r["stamp"]<=now))
