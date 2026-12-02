"""PAPER research features from the 24 hourly bars preceding a decision."""
from math import isfinite, log
from statistics import pstdev

HOUR = 3600000


def features(rows, decision_ms):
    if decision_ms % HOUR:
        raise ValueError("decision must be on the hour")
    start = decision_ms - 24 * HOUR
    history = sorted((r for r in rows if start <= r["start"] < decision_ms),
                     key=lambda r: r["start"])
    if [r["start"] for r in history] != list(range(start, decision_ms, HOUR)):
        raise ValueError("missing or duplicate hour")
    closes = [float(r["close"]) for r in history]
    volumes = [float(r["volume"]) for r in history]
    if any(not isfinite(c) or c <= 0 for c in closes):
        raise ValueError("invalid close")
    if any(not isfinite(v) or v < 0 for v in volumes):
        raise ValueError("invalid volume")
    returns = [log(b / a) for a, b in zip(closes, closes[1:])]
    average_volume = sum(volumes[:-1]) / 23
    return dict(momentum_12h=closes[-1] / closes[-13] - 1,
                hourly_log_volatility=pstdev(returns),
                volume_ratio=volumes[-1] / average_volume if average_volume else None,
                above_sma24=closes[-1] > sum(closes) / 24)
