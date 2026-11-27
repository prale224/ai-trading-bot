"""Public EEA BTC/EUR depth observation. Example: python -m tools.btc_paper_book sell 100"""
import argparse
import json
from datetime import datetime, timezone
from decimal import Decimal
from urllib.error import HTTPError
from urllib.request import urlopen

URL = 'https://revx.revolut.com/api/1.0/public/order-book/BTC-EUR?region=EEA'


def observe(payload, side, euros, now):
    metadata = payload['metadata']
    stamp = datetime.fromisoformat(metadata['timestamp'].replace('Z', '+00:00'))
    age = (now - stamp).total_seconds()
    if metadata['region'] != 'EEA' or not 0 <= age <= 30:
        raise ValueError('Region ili svežina snimka nisu potvrđeni')
    levels = {}
    for key in ('bids', 'asks'):
        levels[key] = []
        for row in payload['data'][key]:
            price, qty = Decimal(row['p']), Decimal(row['q'])
            if (row['aid'], row['pc'], row['qc']) != ('BTC','EUR','BTC'):
                raise ValueError('Nepodudaranje para')
            if not all(v.is_finite() and v > 0 for v in (price, qty)):
                raise ValueError('Neispravna cena ili količina')
            levels[key].append((price, qty))
        levels[key].sort(reverse=key == 'bids')
    bid, ask = levels['bids'][0][0], levels['asks'][0][0]
    if bid >= ask:
        raise ValueError('Neispravan raspon')
    remaining, units = euros, Decimal(0)
    for price, qty in levels['asks' if side == 'buy' else 'bids']:
        value = min(remaining, price * qty)
        units += value / price
        remaining -= value
        if remaining == 0:
            break
    if remaining:
        raise ValueError('Nedovoljna dubina za ceo iznos')
    return dict(snapshot_utc=stamp.isoformat(), observed_utc=now.isoformat(), bid=bid,
                ask=ask, spread=ask-bid, side=side, gross_eur=euros,
                average_price=euros/units, modeled_fee_eur=euros*Decimal('.0009'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('side', choices=('buy','sell'))
    parser.add_argument('euros', type=Decimal, help='Bruto vrednost bez naknade')
    args = parser.parse_args()
    if not args.euros.is_finite() or args.euros <= 0:
        parser.error('Iznos mora biti pozitivan')
    try:
        with urlopen(URL, timeout=15) as response:
            payload = json.load(response)
        print(json.dumps(observe(payload, args.side, args.euros, datetime.now(timezone.utc)), default=str))
    except HTTPError as error:
        raise SystemExit(f'HTTP {error.code}. Retry-After: {error.headers.get("Retry-After", "nije naveden")}')
