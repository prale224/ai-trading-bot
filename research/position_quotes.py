"""Pure PAPER comparison of public EEA tickers. All values use the pair's quote currency."""
from datetime import datetime, timezone
from decimal import Decimal as D

PAIRS = ("PEPE/EUR", "MON/USD", "RARE/USD")
FEE = D(".0009")
SLIP = D(".00025")


def compare(payload, received, previous, quantities):
    stamp = datetime.fromtimestamp(payload["metadata"]["timestamp"]/1000, timezone.utc)
    age = (received-stamp).total_seconds()
    if not 0 <= age <= 30:
        raise ValueError("ticker timestamp outside freshness window")
    result = {}
    for symbol in PAIRS:
        matches = [r for r in payload["data"] if r["symbol"] == symbol and r["region"] == "EEA"]
        if len(matches) != 1:
            raise ValueError(f"expected one EEA ticker for {symbol}")
        row, = matches
        old = previous[symbol]
        bid, ask, last, low, high, volume, quote_volume = (D(row[k]) for k in
            ("bid", "ask", "last_price", "low_24h", "high_24h", "volume_24h", "quote_volume_24h"))
        if not all(x.is_finite() for x in (bid, ask, last, low, high, volume, quote_volume)):
            raise ValueError("nonfinite ticker")
        if not (0 < bid < ask and last > 0 and 0 < low <= high and min(volume, quote_volume) >= 0):
            raise ValueError("invalid quote")
        old_bid, old_ask = D(old["bid"]), D(old["ask"])
        spread = (ask-bid)*200/(bid+ask)
        prior_spread = (old_ask-old_bid)*200/(old_bid+old_ask)
        move = (last/D(old["last_price"])-1)*100
        qty = D(quantities[symbol])
        sale_gross = qty*bid*(1-SLIP)
        buy_cost = qty*old_ask*(1+SLIP)*(1+FEE)
        sale_net = sale_gross*(1-FEE)
        result[symbol] = dict(quote=row, spread=ask-bid, spread_pct=spread,
            previous_spread_pct=prior_spread, last_change_pct=move, example_units=qty,
            modeled_sale_fee=sale_gross*FEE, modeled_net_sale=sale_net,
            modeled_prior_buy_cost=buy_cost, modeled_roundtrip_pl=sale_net-buy_cost,
            price_alert=abs(move)>=5, spread_alert=spread>=2*prior_spread and spread-prior_spread>=D(".25"))
    return dict(snapshot_utc=stamp.isoformat(), received_utc=received.isoformat(),
                age_seconds=age, pairs=result)
