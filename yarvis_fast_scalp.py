"""Fixed, isolated PAPER replay of persisted five-second bid/ask observations.

Not an execution engine. No network, account data, or actual orders. The
retrospective and prospectively frozen cohorts are never pooled.
"""
import math
from collections import deque
from datetime import datetime, timezone

from yarvis_fast_quotes import EXCLUDED, MAX_GAP_MS

VERSION = 1
# Frozen before inspecting the fast archive results.
FORWARD_START_MS = int(datetime(2026, 12, 11, 20, 50, tzinfo=timezone.utc).timestamp() * 1000)
NOTIONAL = 25.0
FEE, SLIPPAGE = .0009, .0005
LOOKBACK_MS = 30000
HOLD_MS = 60000
TARGET, STOP = .005, .004
PROFILES = ("momentum", "reclaim")
PERCENT2_START_MS = int(datetime(2026, 12, 11, 20, 53, tzinfo=timezone.utc).timestamp() * 1000)
WIDE_START_MS = int(datetime(2026, 12, 11, 21, 9, tzinfo=timezone.utc).timestamp() * 1000)


def quote(value, wide=False):
    try:
        bid, ask, spread = value[:3]
        if len(value)>3 and value[3]<(25000 if wide else 100000):return None
        if wide and len(value)<4:return None
        if all(math.isfinite(x) for x in (bid, ask, spread)) and 0 < bid <= ask and 0 <= spread <= (50 if wide else 20):
            return bid, ask
    except (ValueError, TypeError):
        pass
    return None


def eligible(symbol):
    base, sep, currency = symbol.rpartition("-")
    return sep and currency == "EUR" and base and base not in EXCLUDED


def net_return(entry_ask, exit_bid):
    return exit_bid * (1 - FEE - SLIPPAGE) / (entry_ask * (1 + FEE + SLIPPAGE)) - 1


def signal(history, kind):
    """Use only observed, contiguous quotes, including the current one."""
    if len(history) < 4 or history[-1][0] - history[0][0] < LOOKBACK_MS:
        return False
    prices = [(bid + ask) / 2 for _, bid, ask in history]
    first, last = prices[0], prices[-1]
    if kind == "momentum":
        return last / first - 1 >= .003 and last > max(prices[:-1])
    trough = min(prices[1:-1])
    return trough / first - 1 <= -.003 and last / trough - 1 >= .002 and last > prices[-2]


def replay(rows, kind, begin_ms, end_ms, target=TARGET, hold_ms=HOLD_MS, wide=False, ranked=False):
    """One position at a time; signal then next eligible quote, never same tick."""
    hist = {}
    pending = pos = None
    last_stamp = 0
    signals = entries = invalid = canceled = wins = closed = 0
    pnl = gain = loss = peak = drawdown = 0.0
    last_exit = 0
    recent = []
    targets = targets_last_hour = 0
    for row in rows:
        stamp = row["stamp"]
        if stamp < begin_ms or stamp >= end_ms or stamp <= last_stamp:
            continue
        gap = bool(row.get("gap") or (last_stamp and stamp - last_stamp > MAX_GAP_MS))
        last_stamp = stamp
        observed = {s: q for s, value in row["quotes"].items()
                    if eligible(s) and (q := quote(value, wide)) is not None}
        if gap:
            hist.clear()
        for sym in list(hist):
            if sym not in observed:
                del hist[sym]
        for sym, (bid, ask) in observed.items():
            h = hist.setdefault(sym, deque())
            if h and stamp - h[-1][0] > MAX_GAP_MS:
                h.clear()
            h.append((stamp, bid, ask))
            while len(h) > 1 and stamp - h[1][0] >= LOOKBACK_MS:
                h.popleft()
        if pos:
            sym, opened, ask = pos
            exit_bid = raw_bid(row["quotes"].get(sym))
            if gap or exit_bid is None:
                invalid += 1
                pos = None
                last_exit = stamp
            else:
                r = net_return(ask, exit_bid)
                reason = "TARGET" if r >= target else "STOP" if r <= -STOP else "TIME" if stamp-opened >= hold_ms else None
                if reason:
                    value = NOTIONAL * r
                    pnl += value
                    gain += max(0, value)
                    loss += max(0, -value)
                    closed += 1
                    wins += value > 0
                    peak = max(peak, pnl)
                    drawdown = max(drawdown, peak-pnl)
                    recent.append(dict(symbol=sym, entry_ms=opened, exit_ms=stamp,
                                       net_eur=round(value, 6), reason=reason))
                    if reason == "TARGET":
                        targets += 1
                        targets_last_hour += int(stamp >= end_ms - 3600000)
                    recent = recent[-10:]
                    pos = None
                    last_exit = stamp
        if pending:
            sym, observed_at = pending
            pending = None
            if not gap and sym in observed and 0 < stamp-observed_at <= MAX_GAP_MS:
                pos = (sym, stamp, observed[sym][1])
                entries += 1
            else:
                canceled += 1
        if not pos and not pending and not gap and stamp-last_exit >= HOLD_MS:
            candidates = [s for s in sorted(hist) if signal(hist[s], kind)]
            if candidates:
                signals += 1
                if ranked:
                    def score(sym):
                        h = hist[sym]
                        mids = [(b+a)/2 for _, b, a in h]
                        baseline = mids[0] if kind == "momentum" else min(mids[:-1])
                        bid, ask = observed[sym]
                        return mids[-1]/baseline - 1 - (ask-bid)/mids[-1]
                    candidates.sort(key=lambda sym: (-score(sym), sym))
                pending = (candidates[0], stamp)
    # Missing observations cannot be treated as a profitable close or a zero loss.
    # Any incomplete trade remains separately counted, including at the boundary.
    incomplete = invalid + int(pos is not None)
    status = ("INSUFFICIENT_SAMPLE" if closed < 30 else
              "INCOMPLETE_COVERAGE" if incomplete > .05 * entries else
              "POSITIVE_OBSERVED_ONLY" if pnl > 0 else "NEGATIVE_OR_FLAT")
    return dict(target_net_pct=round(target*100, 6), max_hold_seconds=hold_ms//1000, target_hits=targets, target_hits_last_hour=targets_last_hour, target_hit_pct=round(100*targets/closed,2) if closed else None, signals=signals, entries=entries, closed=closed, wins=wins,
                invalid_trades=invalid, open_at_boundary=int(pos is not None),
                canceled_entries=canceled, net_eur=round(pnl, 6),
                mean_eur=round(pnl/closed, 6) if closed else None,
                profit_factor=round(gain/loss, 4) if loss else None,
                max_closed_drawdown_eur=round(drawdown, 6), status=status,
                recent=recent)


def report(rows, now_ms):
    rows = list(rows)
    if len(rows)>=100:
        import json
        try:
            from yarvis_lead_lag import study
            print("YARVIS_LEAD_LAG_V1: "+json.dumps(study(rows,now_ms),allow_nan=False),flush=True)
        except Exception as exc:
            print("YARVIS_LEAD_LAG_ERROR",type(exc).__name__,flush=True)
        try:
            from yarvis_grid import replay_grid
            print("YARVIS_GRID_V1: "+json.dumps(replay_grid(rows,now_ms),allow_nan=False),flush=True)
        except Exception as exc:
            print("GRID_REPLAY_ERROR",type(exc).__name__,flush=True)
        print("YARVIS_SWING_V1: "+json.dumps(swing_study(rows,now_ms),separators=(",",":"),allow_nan=False),flush=True)
    start = rows[0]["stamp"] if rows else now_ms
    historical = {p: replay(rows, p, start, min(FORWARD_START_MS, now_ms+1)) for p in PROFILES}
    forward = {p: replay(rows, p, max(start, FORWARD_START_MS), now_ms+1) for p in PROFILES}
    # Freeze the user-requested 2% arms separately; do not pool with prior data.
    for p in PROFILES:
        for seconds in (60, 300):
            name=f"{p}_net2pct_{seconds}s"
            historical[name]=replay(rows,p,start,min(PERCENT2_START_MS,now_ms+1),target=.02,hold_ms=seconds*1000)
            forward[name]=replay(rows,p,max(start,PERCENT2_START_MS),now_ms+1,target=.02,hold_ms=seconds*1000)
    for p in PROFILES:
        name=f"{p}_wide_net2pct_300s"
        forward[name]=replay(rows,p,max(start,WIDE_START_MS),now_ms+1,target=.02,hold_ms=300000,wide=True)
    ranked_start = int(datetime(2026, 12, 18, 19, 0, tzinfo=timezone.utc).timestamp()*1000)
    for p in PROFILES:
        for ranked in (False, True):
            name = f"{p}_matched_{'ranked' if ranked else 'alphabetical'}"
            forward[name] = replay(rows, p, max(start, ranked_start), now_ms+1, ranked=ranked)
    return dict(mode="PAPER_ONLY", version=3, ranked_start_ms=ranked_start, as_of_ms=now_ms, wide_start_ms=WIDE_START_MS,
                archive_start_ms=start, forward_start_ms=FORWARD_START_MS, percent2_forward_start_ms=PERCENT2_START_MS,
                samples=len(rows), notional_eur=NOTIONAL, per_side_fee=FEE,
                per_side_slippage=SLIPPAGE, cash_baseline_eur=0,
                historical_replay=historical, forward=forward,
                note="Rolling retained quote archive, not actual fills. Fixed 30s signal, next quote entry, 0.5% reference target (60s), alongside 2% net targets (60s/300s), modeled 0.4% stop. Gap/vanished quotes invalidate the trade; net excludes invalid/open trades, never qualifies if coverage is poor. Historical data and post-freeze observations are distinct. Wide forward cohort allows 25k quoted volume and 50bps spread; legacy cohorts retain stricter limits. No orders." )

def raw_bid(value):
    """Liquidation uses a valid bid even if entry liquidity has disappeared."""
    try:
        b, a = value[:2]
        if math.isfinite(b) and math.isfinite(a) and 0 < b <= a:
            return b
    except (TypeError, ValueError):
        pass
    return None



class Rotation:
    """Independent 25 EUR books. Rank every ten UTC minutes, fill next tick."""
    def __init__(self):
        self.slot = None
        self.books = {k:dict(pos=None, pending=None, pnl=[], invalid=0,
                             canceled=0, mark=0.) for k in ('leader','laggard')}

    def tick(self,t,tape,gap,history):
        slot = t//600000
        boundary = slot != self.slot
        self.slot = slot
        ranks = []
        if boundary and not gap:
            for s,h in history.items():
                if eligible(s) and 600000 <= t-h[0][0] <= 615000:
                    ranks.append((h[-1][1]/h[0][1]-1,s))
        for key,b in self.books.items():
            if b['pos']:
                sym,ask = b['pos']
                bid = raw_bid(tape.get(sym))
                if gap or bid is None:
                    b['invalid'] += 1
                    b.update(pos=None,mark=0.)
                else:
                    b['mark'] = NOTIONAL*net_return(ask,bid)
                    if boundary or b['mark'] <= -.008*NOTIONAL:
                        b['pnl'].append(b['mark'])
                        b.update(pos=None,mark=0.)
            sym = b['pending']
            if sym:
                b['pending'] = None
                p = quote(tape.get(sym))
                if gap or not p or boundary:
                    b['canceled'] += 1
                else:
                    b.update(pos=(sym,p[1]),mark=NOTIONAL*net_return(p[1],p[0]))
            if len(ranks)>=3:
                score,s = (max if key=='leader' else min)(ranks)
                if (score if key=='leader' else -score) >= .003:
                    b['pending'] = s

    def summary(self):
        return {k:dict(closed=len(b['pnl']),wins=sum(v>0 for v in b['pnl']),
                       net_eur=round(sum(b['pnl']),5),invalid=b['invalid'],
                       canceled=b['canceled'],open=int(bool(b['pos'])),
                       pending=int(bool(b['pending'])),marked_eur=round(sum(b['pnl'])+b['mark'],5))
                for k,b in self.books.items()}


class Paired:
    """Independent paper events, possibly overlapping across symbols."""
    def __init__(self):
        self.active, self.cool, self.done = {}, {}, []
        self.invalid = self.cancel = 0

    def tick(self,t,tape,gap,choice):
        for sym,event in list(self.active.items()):
            v = tape.get(sym)
            if event is None:
                p = quote(v)
                if gap or not p:
                    self.cancel += 1
                    del self.active[sym]
                else:
                    self.active[sym] = (t,p[1],0.,{})
                continue
            start,ask,peak,exits = event
            bid = raw_bid(v)
            if gap or bid is None:
                self.invalid += 1
            else:
                net = net_return(ask,bid)
                peak = max(peak,net)
                common = net <= -.008 or t-start >= 1800000
                triggers = dict(fast=net <= -STOP or net >= TARGET or t-start >= HOLD_MS,
                                fixed=common,trail=common or (peak >= .006 and net <= peak-.003))
                for k,hit in triggers.items():
                    if hit and k not in exits:
                        exits[k] = (bid/ask-1,net)
                if len(exits)<3:
                    self.active[sym] = (start,ask,peak,exits)
                    continue
                self.done.append(exits)
            del self.active[sym]
            self.cool[sym] = t+60000
        if choice and not gap:
            sym = choice[1]
            if sym not in self.active and t >= self.cool.get(sym,0):
                self.active[sym] = None

    def summary(self):
        n = len(self.done)
        out = dict(n=n,invalid=self.invalid,canceled=self.cancel,unfinished=len(self.active))
        for k in ('fast','fixed','trail'):
            out[k] = dict(wins=sum(x[k][1]>0 for x in self.done))
            for i,label in enumerate(('gross_pct','net_pct')):
                out[k][label] = round(100*sum(x[k][i] for x in self.done)/n,5) if n else None
        return out

def swing_study(rows, now_ms):
    """Disjoint chronological blocks. One 25 EUR paper position per rule."""
    names = ('fast_60', 'fast_trail', 'pullback', 'rebound')
    out = dict(mode='PAPER_ONLY', execution_allowed=False, notional_eur=NOTIONAL,
               version=1, per_side_cost=FEE+SLIPPAGE)
    rows = [r for r in rows if r['stamp'] <= now_ms]
    cut = len(rows)*7//10
    for block, data in [('early', rows[:cut]), ('late', rows[cut:])]:
        books = {k:dict(pos=None, pending=None, cool=0, trades=[], gaps=0,
                        canceled=0, stops=0, trails=0, wide=0) for k in names}
        history = {}
        rotation = Rotation()
        paired = Paired()
        last = 0
        for row in data:
            t = row['stamp']
            if t <= last:
                continue
            gap = row.get('gap') or (last and t-last > MAX_GAP_MS)
            last = t
            tape = row['quotes']
            if gap:
                history.clear()
            for key, book in books.items():
                if book['pos']:
                    sym, opened, ask, peak = book['pos']
                    bid = raw_bid(tape.get(sym))
                    if gap or bid is None:
                        book['gaps'] += 1
                        book.update(pos=None, cool=t+60000)
                        continue
                    net = net_return(ask,bid)
                    peak = max(peak,net)
                    book['pos'] = sym, opened, ask, peak
                    fast = key == 'fast_60'
                    stop = net <= (-STOP if fast else -.008)
                    trail = not fast and peak >= .006 and net <= peak-.003
                    if stop or trail or (fast and net >= TARGET) or t-opened >= (60000 if fast else 1800000):
                        book['trades'].append(NOTIONAL*net)
                        book['stops'] += int(stop)
                        book['trails'] += int(trail and not stop)
                        book['wide'] += int(quote(tape[sym]) is None)
                        book.update(pos=None, cool=t+60000)
                if book['pending']:
                    sym = book['pending']
                    book['pending'] = None
                    price = quote(tape.get(sym))
                    if not gap and price:
                        book['pos'] = sym,t,price[1],0.
                    else:
                        book['canceled'] += 1
            q = {s:p for s,v in tape.items() if eligible(s) and (p:=quote(v))}
            for s in history.keys()-q.keys():
                del history[s]
            choices = {}
            for s,(bid,ask) in q.items():
                h = history.setdefault(s,deque(maxlen=150))
                mid = (bid+ask)/2
                h.append((t,mid))
                while len(h)>1 and h[1][0]<=t-600000:
                    h.popleft()
                if gap or len(h)<4:
                    continue
                def consider(k,score):
                    if k not in choices or (score,s)>choices[k]:
                        choices[k]=(score,s)
                if t-h[0][0] >= 30000:
                    small = []
                    for ts,p in reversed(h):
                        small.append(p)
                        if ts<=t-30000:
                            break
                    if len(small)>=4 and mid/small[-1]>=1.003 and mid>max(small[1:]):
                        for k in names[:2]:
                            consider(k,mid/small[-1]-ask/bid)
                if t-h[0][0]<600000 or ask/bid>1.0015:
                    continue
                start = h[0][1]
                hi = max(p for ts,p in h if ts<t-60000)
                low = min(p for ts,p in h if ts>=t-60000)
                if mid<=h[-2][1] or mid/low<1.001:
                    continue
                if hi/start>=1.006 and .992<=mid/hi<=.998 and mid>start:
                    consider('pullback',mid/start-ask/bid)
                if low/start<=.99 and mid/low>=1.002 and mid/start<=.996:
                    consider('rebound',mid/low-ask/bid)
            rotation.tick(t,tape,gap,history)
            paired.tick(t,tape,gap,choices.get('fast_60'))
            for k,(_,s) in choices.items():
                book=books[k]
                if not book['pos'] and t>=book['cool']:
                    book['pending']=s
        result={}
        for k,b in books.items():
            pos=b['pos']
            mark=0.
            if pos:
                s,_,ask,_=pos
                mark=NOTIONAL*net_return(ask,raw_bid(data[-1]['quotes'][s]))
            vals=b['trades']
            result[k]=dict(closed=len(vals),wins=sum(x>0 for x in vals),
                           realized_eur=round(sum(vals),5),open=int(bool(pos)),
                           marked_eur=round(sum(vals)+mark,5),invalid=b['gaps'],
                           wide_exits=b['wide'],trails=b['trails'],stops=b['stops'],
                           canceled=b['canceled'])
        out[block]=dict(rotation=rotation.summary(),paired=paired.summary(),samples=len(data),start=data[0]['stamp'] if data else None,
                        end=last,results=result)
    return out

