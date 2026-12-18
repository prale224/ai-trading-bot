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
            if gap or sym not in observed:
                invalid += 1
                pos = None
                last_exit = stamp
            else:
                r = net_return(ask, observed[sym][0])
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
