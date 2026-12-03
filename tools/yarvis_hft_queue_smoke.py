"""HftBacktest 2.4.4 offline synthetic queue regression, not market P&L.
No exchange, account, network, or authenticated order methods are used.
Actual Revolut REST snapshots do not supply complete tick-level history.
"""
import numpy as np
import hftbacktest as h
def main():
    both=h.EXCH_EVENT|h.LOCAL_EVENT
    t=1_000_000_000
    events=[
        (h.DEPTH_EVENT|h.BUY_EVENT,t,100.,5.),
        (h.DEPTH_EVENT|h.SELL_EVENT,t+1_000_000,101.,5.),
        (h.TRADE_EVENT|h.SELL_EVENT,t+1_000_000_000,100.,1.),
        (h.TRADE_EVENT|h.SELL_EVENT,t+2_000_000_000,99.,1.),
        (h.DEPTH_EVENT|h.BUY_EVENT,t+3_000_000_000,99.,4.),
    ]
    rows=np.array([(both|kind,ts,ts,p,q,0,0,0.) for kind,ts,p,q in events],dtype=h.event_dtype)
    asset=(h.BacktestAsset().data(rows).linear_asset(1.)
        .constant_order_latency(1_000_000,1_000_000).risk_adverse_queue_model()
        .no_partial_fill_exchange().trading_value_fee_model(0.,.0009)
        .tick_size(1.).lot_size(1.))
    backtest=h.HashMapMarketDepthBacktest([asset])
    try:
        assert backtest.elapse(10_000_000)==0
        assert backtest.depth(0).best_bid==100. and backtest.depth(0).best_ask==101.
        assert backtest.submit_buy_order(0,1,100.,1.,h.GTX,h.LIMIT,False)==0
        assert backtest.elapse(1_100_000_000)==0 and backtest.position(0)==0.
        assert backtest.elapse(1_000_000_000)==0 and backtest.position(0)==1.
        print("HftBacktest",h.__version__,"PASS: queue not filled at touch; simulated fill after trade-through")
    finally:backtest.close()
if __name__=="__main__":main()
