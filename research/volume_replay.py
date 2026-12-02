"""Replay one registered volume cohort on bars from public_candles.fetch_closed."""
from decimal import Decimal as D

from research.closed_features import HOUR
from research.volume_cohort import PAIRS, START_MS, target


def replay(pair, rows, end_ms):
    if pair not in PAIRS or end_ms <= START_MS or end_ms % HOUR:
        raise ValueError("invalid cohort interval")
    if [r["start"] for r in rows] != list(range(START_MS-24*HOUR, end_ms, HOUR)):
        raise ValueError("incomplete cohort grid")
    initial = D(100)
    opening = D(str(rows[24]["open"]))
    initial_units = initial / opening
    accounts = {}
    for name in ("momentum", "volume", "hold", "eur"):
        units = initial_units if name != "eur" else D(0)
        cash = initial if name == "eur" else D(0)
        fees = drawdown = D(0)
        peak = initial
        orders = 0
        for i in range(24, len(rows)):
            row = rows[i]
            if name in ("momentum", "volume"):
                want = target(rows[i-24:i], row["start"], bool(units), name == "volume")
                price = D(str(row["open"]))
                if want != bool(units):
                    if want:
                        gross = cash / D("1.0009")
                        units, cash = gross / (price * D("1.00025")), D(0)
                    else:
                        gross = units * price * D(".99975")
                        cash, units = gross * D(".9991"), D(0)
                    fees += gross * D(".0009")
                    orders += 1
            equity = cash + units * D(str(row["close"]))
            peak = max(peak, equity)
            drawdown = max(drawdown, peak - equity)
        accounts[name] = dict(equity=equity, net=equity-initial, fees=fees,
                              drawdown=drawdown, orders=orders)
    return accounts
