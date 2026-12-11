from yarvis_fast_quotes import choose, clean
from yarvis_fast_scalp import quote
from yarvis_candle_research import simulate, prepare, INTERVAL_MS
import pandas as pd
import pytest


def test_broad_capture_but_strict_entry_filter():
    rows=[dict(symbol=f"T{i}-EUR",bid=99.7,ask=100.0,spread_bps=30,quote_volume_24h=30000) for i in range(20)]
    rows.append(dict(rows[0],symbol="XRP-EUR"))
    market=dict(source="REVOLUT_PUBLIC_EEA",as_of_ms=1000000,tickers=rows)
    watch=choose(market)
    assert len(watch)==20 and "XRP-EUR" not in watch
    status,tape=clean(market,1000001,watch,0)
    assert status=="OK" and tape["complete"]
    value=tape["quotes"]["T0-EUR"]
    assert quote(value) is None and quote(value,wide=True)
    assert quote(value[:3],wide=True) is None


def test_ohlc_stop_first_and_fee_model():
    a=0;d=INTERVAL_MS
    f=pd.DataFrame([
      dict(open=100,high=100,low=99,close=100,volume=10,breakout=True,score=.1),
      dict(open=100,high=104,low=97,close=101,volume=10,breakout=False,score=.1),
    ],index=[a,a+d])
    r=simulate({"ETH":f},("breakout",6,.006),a,a+2*d,.0024)
    assert r["trades"]==1 and r["targets"]==0
    assert r["net_eur"]==pytest.approx(-.15)


def test_missing_bars_are_not_fabricated():
    raw=[dict(start=0,open=100,high=101,low=99,close=100,volume=10),
         dict(start=2*INTERVAL_MS,open=100,high=101,low=99,close=100,volume=10)]
    f=prepare(raw)
    assert len(f)==3 and pd.isna(f.loc[INTERVAL_MS,"close"])
