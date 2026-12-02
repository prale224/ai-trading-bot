"""Prospective PAPER study registered 2026-12-02 before first decision.
Four independent pairs BTC, ETH, SOL and XRP against EUR. Each starts with
100 EUR in the instrument at first open. Compare momentum-12 with and without
a volume entry filter, passive holding and EUR. One fixed filter per pair,
no tuning. Baseline simulator costs: 9 bp fee and 2.5 bp slippage each side.
Evaluate weekly on identical complete hours. First decision 2026-12-03 00 UTC.
Exclude a pair from a window if required volume or any hourly bar is missing.
"""
from datetime import datetime, timezone

from research.closed_features import features

START_MS = int(datetime(2026, 12, 3, tzinfo=timezone.utc).timestamp() * 1000)
PAIRS = ("BTC-EUR", "ETH-EUR", "SOL-EUR", "XRP-EUR")


def target(rows, decision_ms, holding, volume_filter):
    if decision_ms < START_MS:
        raise ValueError("cohort has not started")
    indicators = features(rows, decision_ms)
    if indicators["volume_ratio"] is None:
        raise ValueError("relative volume unavailable for paired comparison")
    positive = indicators["momentum_12h"] > 0
    if volume_filter and not holding:
        return positive and indicators["volume_ratio"] >= 1
    return positive
