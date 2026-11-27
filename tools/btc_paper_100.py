"""BTC/EUR PAPER. Python 3.10+. Primer: python btc_paper_100.py 2026-11-20T18:00Z
Računa samo završene sate (podrazumevano do 168). Ponovljeno pokretanje ponavlja obračun od početka.
"""
import argparse
import json
import time
from datetime import datetime, timezone
from decimal import Decimal as D
from urllib.error import HTTPError
from urllib.request import urlopen

HOUR = 3600000
CAPITAL = D(100)
FEE = D('.0009')
SLIP = D('.00025')
URL = 'https://revx.revolut.com/api/1.0/public/candles/BTC-EUR'


def candles(start, end):
    url = f'{URL}?interval=60&region=EEA&since={start}&until={end-1}'
    with urlopen(url, timeout=30) as response:
        payload = json.load(response)
    if payload['metadata']['region'] != 'EEA':
        raise ValueError('Pogrešan region')
    rows = {}
    for row in payload['data']:
        t = row['start']
        if t in rows and row != rows[t]:
            raise ValueError(f'Konflikt sveća {t}')
        rows[t] = row
    times = sorted(rows)
    if times != list(range(start, end, HOUR)):
        raise ValueError('Nepotpun ili neočekivan niz satnih oznaka')
    result = []
    for t in times:
        o, h, l, c = (D(rows[t][k]) for k in ('open','high','low','close'))
        if not all(p.is_finite() for p in (o,h,l,c)) or not 0 < l <= min(o,c) <= max(o,c) <= h:
            raise ValueError(f'Neispravna cena {t}')
        result.append((o,c))
    return result


def target_btc(history, holding, rule, band):
    if rule == 'momentum':
        return history[-1] > history[-13]  # Promena za 12 završenih sati
    if rule == 'confirmed_breakout':
        # Dva zatvaranja iznad istog prethodnog raspona; izlaz bez čekanja potvrde.
        if holding:
            return history[-1] >= min(history[-21:-1])
        return min(history[-2:]) > max(history[-22:-2])
    if rule == 'breakout':
        previous = history[-21:-1]
        if history[-1] > max(previous):
            return True
        if history[-1] < min(previous):
            return False
        return holding
    if rule != 'sma':
        raise ValueError(f'Nepoznato pravilo {rule}')
    factor = 1-band if holding else 1+band
    return sum(history[-6:])*4 > sum(history)*factor


def simulate(rows, band, rule='sma', slip=SLIP, risk_stop=None):
    """Opcioni prag pada u EUR. Izlaz na narednom otvaranju, zatim ostaje EUR."""
    if len(rows) <= 24:
        raise ValueError('Potrebni su istorija i barem jedan završen sat')
    stopped = False
    units = CAPITAL / rows[24][0]
    initial = units
    cash = fees = drawdown = D(0)
    peak = CAPITAL
    trades = 0
    closes = [c for _, c in rows]
    for i in range(24, len(rows)):
        o, c = rows[i]
        want_btc = not stopped and target_btc(closes[i-24:i], bool(units), rule, band)
        if want_btc != bool(units):
            if units:
                gross = units * o * (1-slip)
                fee = gross * FEE
                cash, units = gross-fee, D(0)
            else:
                gross = cash / (1+FEE)
                fee = gross * FEE
                units, cash = gross / (o*(1+slip)), D(0)
            fees += fee
            trades += 1
        equity = cash + units*c
        peak = max(peak,equity)
        drawdown = max(drawdown,peak-equity)
        if risk_stop is not None and drawdown >= risk_stop:
            stopped = True
    return equity, initial*closes[-1], trades, fees, drawdown


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('start', help='Početak u UTC, npr. 2026-11-20T18:00Z')
    parser.add_argument('--weeks', type=int, choices=range(1, 13), default=1,
                        help='Broj nedelja uz neprekidan obračun (1 do 12)')
    parser.add_argument('--stress', action='store_true', help='Odstupanje izvršenja 0,10%% po strani')
    parser.add_argument('--risk-stop', type=D, help='Pauza nakon pada od vrha u EUR')
    args = parser.parse_args()
    if args.risk_stop is not None and (not args.risk_stop.is_finite() or args.risk_stop <= 0):
        parser.error('Prag pada mora biti pozitivan i konačan')
    dt = datetime.fromisoformat(args.start.replace('Z','+00:00'))
    if dt.tzinfo is None or dt.astimezone(timezone.utc).strftime('%M%S%f') != '0000000000':
        parser.error('Navedi pun sat i vremensku zonu')
    start = int(dt.timestamp()*1000)
    end = min(start + args.weeks*168*HOUR, int(time.time()*1000)//HOUR*HOUR)
    if end <= start:
        print('Još nema završenih sati testa.')
        return
    rows = []
    for page in range(start-24*HOUR, end, 168*HOUR):
        rows.extend(candles(page, min(end, page+168*HOUR)))
    print('Završeni sati:', len(rows)-24)
    strategies = [('Osnovni','sma',D(0)), ('Filter','sma',D('.0025')),
                  ('Momentum 12h','momentum',D(0)), ('Proboj 20h','breakout',D(0)),
                  ('Potvrđeni proboj 20h','confirmed_breakout',D(0))]
    print(f'Svaka strategija počinje sa zasebnih {CAPITAL} EUR u BTC.')
    for label, rule, band in strategies:
        v, hold, trades, fees, dd = simulate(rows, band, rule,
                                             D('.001') if args.stress else SLIP, args.risk_stop)
        print(f'{label}: {v:.4f} EUR | neto {v-CAPITAL:+.4f} | držanje {hold:.4f} | '
              f'razlika {v-hold:+.4f} | nalozi {trades} | naknade {fees:.4f} | pad {dd:.4f}')


if __name__ == '__main__':
    try:
        main()
    except HTTPError as error:
        raise SystemExit(f'HTTP {error.code}. Retry-After: {error.headers.get("Retry-After", "nije naveden")}')
