"""Close-based double top/bottom hypotheses, fixed 24-hour lookback.
Require two strict local extrema, relative height difference <= 1%,
at least three hours apart and an intervening retracement of at least 1%.
Emit only on the first neckline break after the second extremum.
"""
from decimal import Decimal
from research.closed_features import HOUR


def detect(rows, decision_ms, pattern):
    if pattern not in ("double_top", "double_bottom") or decision_ms % HOUR:
        raise ValueError("invalid pattern or decision time")
    start = decision_ms - 24 * HOUR
    history = sorted((r for r in rows if start <= r["start"] < decision_ms),
                     key=lambda r: r["start"])
    if [r["start"] for r in history] != list(range(start, decision_ms, HOUR)):
        raise ValueError("incomplete history")
    prices = [Decimal(str(r["close"])) for r in history]
    if any(not p.is_finite() or p <= 0 for p in prices):
        raise ValueError("invalid close")
    oriented = prices if pattern == "double_top" else [-p for p in prices]
    peaks = [i for i in range(1, 23) if oriented[i-1] < oriented[i] > oriented[i+1]]
    if len(peaks) < 2:
        return False
    a, b = peaks[-2:]
    if b-a < 3 or abs(prices[a]-prices[b]) > min(prices[a], prices[b])*Decimal(".01"):
        return False
    neckline = min(oriented[a+1:b])
    retreat = min(oriented[a], oriented[b]) - neckline
    return (retreat >= min(prices[a], prices[b])*Decimal(".01")
            and all(p >= neckline for p in oriented[b+1:-1]) and oriented[-1] < neckline)
