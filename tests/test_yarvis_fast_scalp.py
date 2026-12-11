"""Deterministic tests of research math, time ordering and gap invalidation."""
import pytest

from yarvis_fast_scalp import FORWARD_START_MS, net_return, replay, report
from yarvis_fast_quotes import Tape


def row(stamp, price, symbol="ABC-EUR", gap=False):
    return {"stamp": stamp, "gap": gap,
            "quotes": {symbol: [price * .9995, price * 1.0005, 10]}}


def path(start=FORWARD_START_MS, symbol="ABC-EUR"):
    # Signal at 30s; next quote opens at 35s, and later quote reaches target.
    prices = [100, 100.07, 100.14, 100.21, 100.28, 100.35, 100.42,
              100.5, 101.5]
    return [row(start + i * 5000, price, symbol) for i, price in enumerate(prices)]


def test_next_quote_fill_and_costs():
    rows = path()
    r = replay(rows, "momentum", FORWARD_START_MS, rows[-1]["stamp"]+1)
    assert r["closed"] == 1
    trade = r["recent"][0]
    assert trade["entry_ms"] == FORWARD_START_MS + 35000
    assert trade["exit_ms"] == FORWARD_START_MS + 40000
    assert trade["net_eur"] == pytest.approx(25 * net_return(100.5*1.0005, 101.5*.9995), abs=1e-6)
    assert r["status"] == "INSUFFICIENT_SAMPLE"
    assert r["net_eur"] > 0  # synthetic fixture, not a market result


def test_flat_price_loses_after_costs():
    assert net_return(100.05, 99.95) < 0


def test_gap_invalidates_and_does_not_book_profit():
    rows = path()
    rows[-1]["gap"] = True
    r = replay(rows, "momentum", FORWARD_START_MS, rows[-1]["stamp"]+1)
    assert r["closed"] == 0 and r["invalid_trades"] == 1
    assert r["net_eur"] == 0


@pytest.mark.parametrize("symbol", ["XRP-EUR", "XPR-EUR", "BTC-EUR", "ABC-USD"])
def test_excluded_assets(symbol):
    rows = path(symbol=symbol)
    r = replay(rows, "momentum", FORWARD_START_MS, rows[-1]["stamp"]+1)
    assert r["entries"] == 0


def test_no_time_leakage_and_distinct_cohorts():
    past = path(FORWARD_START_MS - 100000)
    future = path()
    r = report(past + future, future[-1]["stamp"])
    assert r["historical_replay"]["momentum"]["closed"] == 1
    assert r["forward"]["momentum"]["closed"] == 1
    prefix = report(past + future[:-1], future[-2]["stamp"])
    assert prefix["forward"]["momentum"]["closed"] == 0
    assert prefix["forward"]["momentum"]["open_at_boundary"] == 1


def test_tape_replay_reads_actual_persisted_rows(tmp_path):
    tape = Tape(str(tmp_path / "tape.sqlite3"))
    r = dict(symbol="ABC-EUR",bid=99.9,ask=100.1,spread_bps=20,quote_volume_24h=200000)
    stamp = FORWARD_START_MS
    for i in range(3):
        market = dict(source="REVOLUT_PUBLIC_EEA",as_of_ms=stamp+i*5000,tickers=[r])
        tape.select(market)
        assert tape.ingest(market,stamp+i*5000+100)
    rows = tape.replay_rows()
    assert [r["stamp"] for r in rows] == [stamp,stamp+5000,stamp+10000]
