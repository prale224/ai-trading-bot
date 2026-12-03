"""Prospective PAPER-only replay of public Revolut X EEA order books.
No accounts, credentials, order placement, borrowed assets, leverage or FX conversion.
Record observed books, never manufacture missing ones. Scores are counterfactual,
not executable or realized P&L. All amounts in each pair's quote currency.
"""
from __future__ import annotations
import argparse
import datetime as dt
import json
import time
import urllib.error
import urllib.request
from decimal import Decimal, ROUND_FLOOR
from pathlib import Path

D = Decimal
HOUR = 3_600_000
START = int(dt.datetime(2026, 12, 3, 9, tzinfo=dt.timezone.utc).timestamp() * 1000)
END = START + 14 * 24 * HOUR
PAIRS = ('PEPE/EUR', 'MON/USD', 'RARE/USD', 'BTC/EUR', 'ETH/EUR', 'SOL/EUR')
CAPITAL = D('10')
BASE_FEE = D('0.0009')  # research assumption, not verified account-specific fee
BUFFER = D('0.001')   # per-side adverse price stress (no fills guaranteed)
THRESHOLD = D('0.0075')  # fixed before forward cohort, never fit to observations
VERSION = 'book-forward-v1'


def dec(n):
    x = D(str(n))
    if not x.is_finite():
        raise ValueError('non-finite decimal')
    return x


def positive(n):
    x = dec(n)
    if x <= 0:
        raise ValueError('nonpositive number')
    return x


def now_ms():
    return int(time.time() * 1000)


def request(path):
    # Exact fixed public endpoints below; only GET, no auth headers.
    for attempt in range(3):
        try:
            req = urllib.request.Request('https://revx.revolut.com/api/' + path,
                headers={'User-Agent': 'YARVIS-PAPER-book-forward/1.0', 'Accept': 'application/json'})
            with urllib.request.urlopen(req, timeout=12) as response:
                data = json.load(response)
            time.sleep(1.1)
            return data
        except urllib.error.HTTPError as ex:
            if ex.code != 429 or attempt == 2:
                raise
            try:
                wait = max(1.1, float(ex.headers.get('Retry-After', '1000')) / 1000)
            except ValueError:
                wait = 3.0
            if wait > 30:
                raise
            time.sleep(wait)
    raise RuntimeError('unreachable')


def book_levels(raw, side):
    rows = [(positive(x['price']), positive(x['quantity'])) for x in raw]
    if not rows or len({x[0] for x in rows}) != len(rows):
        raise ValueError('empty/duplicate price levels')
    if rows != sorted(rows, reverse=(side == 'bids')):
        raise ValueError('unsorted order book')
    return rows


def validate(raw, symbol, cfg, observed, fetch_ms):
    if symbol not in PAIRS or cfg['status'] != 'active':
        raise ValueError('pair excluded or inactive')
    meta = raw['metadata']
    stamp = int(meta['timestamp'])
    if meta['region'] != 'EEA' or not -2000 <= observed - stamp <= 30_000 or not 0 <= fetch_ms <= 30_000:
        raise ValueError('wrong region, stale book or excessive latency')
    body = raw['data']
    # Endpoint path is exact symbol; fail if an explicit symbol disagrees.
    for location in (meta, body):
        if 'symbol' in location and str(location['symbol']).replace('-', '/') != symbol:
            raise ValueError('symbol mismatch')
    bids, asks = (book_levels(body[s], s) for s in ('bids', 'asks'))
    if bids[0][0] >= asks[0][0]:
        raise ValueError('crossed/locked book')
    step, min_qty, max_qty, min_quote = [positive(cfg[k]) for k in ('base_step','min_order_size','max_order_size','min_order_size_quote')]
    if min_qty > max_qty:
        raise ValueError('invalid quantity bounds')
    return {'version': VERSION, 'symbol': symbol, 'region': 'EEA', 'exchange_ms': stamp,
        'observed_ms': observed, 'fetch_ms': fetch_ms,
        'bids': [[str(p), str(q)] for p,q in bids], 'asks': [[str(p),str(q)] for p,q in asks],
        'step': str(step), 'min_qty': str(min_qty), 'max_qty': str(max_qty), 'min_quote': str(min_quote)}


def capture():
    cfg = request('1.0/public/configuration/pairs?region=EEA')
    out = {'version': VERSION, 'paper_only': True, 'captured_ms': now_ms(), 'samples': [], 'errors': {}}
    for symbol in PAIRS:
        try:
            t = time.monotonic()
            raw = request(f'2.0/public/order-book/{symbol.replace("/","-")}?limit=20&region=EEA')
            out['samples'].append(validate(raw, symbol, cfg[symbol], now_ms(), int((time.monotonic()-t)*1000)))
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as err:
            out['errors'][symbol] = f'{type(err).__name__}: {str(err)[:120]}'
    return out


def levels(sample, side):
    return [(positive(p), positive(q)) for p,q in sample[side]]


def clean(sample):
    if sample['version'] != VERSION or sample['symbol'] not in PAIRS or sample['region'] != 'EEA':
        raise ValueError('invalid tape version/symbol/region')
    raw = {'metadata': {'timestamp': sample['exchange_ms'], 'region': sample['region']}, 'data': {
        s: [{'price':p, 'quantity':q} for p,q in sample[s]] for s in ('bids','asks')}}
    cfg = {'status':'active','base_step':sample['step'],'min_order_size':sample['min_qty'],
        'max_order_size':sample['max_qty'],'min_order_size_quote':sample['min_quote']}
    return validate(raw, sample['symbol'], cfg, int(sample['observed_ms']), int(sample['fetch_ms']))


def floor_step(q, step):
    return (q/step).to_integral_value(rounding=ROUND_FLOOR)*step


def walk(rows, qty):
    if qty <= 0:
        raise ValueError('quantity not positive')
    left, gross = qty, D(0)
    for p,q in rows:
        take = min(q,left)
        gross += take*p
        left -= take
        if left == 0:
            return gross
    raise ValueError('insufficient depth')


def sell(sample, qty, fee, buffer):
    if qty <= 0 or floor_step(qty,positive(sample['step'])) != qty or not positive(sample['min_qty']) <= qty <= positive(sample['max_qty']):
        raise ValueError('invalid sell size')
    gross=walk(levels(sample,'bids'),qty)
    if gross < positive(sample['min_quote']):
        raise ValueError('below minimum quote')
    return gross*(1-buffer)*(1-fee)


def buy(sample, cash, fee, buffer):
    rows = levels(sample,'asks')
    remaining=cash/((1+fee)*(1+buffer))
    qty=D(0)
    for p,q in rows:
        use=min(remaining, p*q)
        qty += use/p
        remaining -= use
        if remaining == 0:
            break
    qty=floor_step(min(qty,positive(sample['max_qty'])),positive(sample['step']))
    if qty < positive(sample['min_qty']):
        raise ValueError('below minimum quantity')
    gross=walk(rows,qty)
    if gross < positive(sample['min_quote']):
        raise ValueError('below minimum quote')
    cost=gross*(1+fee)*(1+buffer)
    if cost > cash:
        raise ValueError('cost exceeds virtual cash')
    # Verify liquidation estimate is possible before simulating entry.
    sell(sample,qty,fee,buffer)
    return qty,cost


def mid(s):
    return (positive(s['bids'][0][0])+positive(s['asks'][0][0]))/2


def slot(s):
    return s['exchange_ms']//HOUR


def consecutive(a,b):
    return slot(b)-slot(a)==1 and 45*60_000 <= b['exchange_ms']-a['exchange_ms'] <= 75*60_000


def prepare(tapes, start=START, end=END):
    """Only exact duplicates are deduped; contradictory duplicate timestamps fail."""
    per = {s:{} for s in PAIRS}
    for tape in tapes:
        if tape['version'] != VERSION or tape['paper_only'] is not True:
            raise ValueError('wrong tape schema')
        for row in tape['samples']:
            s = clean(row)
            t=s['exchange_ms']
            if not start<=t<end:
                continue
            same = per[s['symbol']].get(slot(s))
            if same and t == same['exchange_ms'] and s != same:
                raise ValueError('contradictory duplicate book')
            # Earliest prospectively observed snapshot per hour, never best price.
            if same is None or t < same['exchange_ms']:
                per[s['symbol']][slot(s)]=s
    return {k:[v[i] for i in sorted(v)] for k,v in per.items()}


def replay(samples, strategy, buffer):
    if strategy not in ('hold','momentum','protection'):
        raise ValueError('unknown strategy')
    if not samples:
        return {'status':'WAIT_FOR_OBSERVATION'}
    cash,qty=CAPITAL,D(0)
    peak=CAPITAL; max_dd=D(0); buys=sells=skipped=gaps=unpriced=0
    previous_entry=None; completed_pnl=D(0)
    marks=[]
    for i,s in enumerate(samples):
        target = None
        if i==0 and strategy in ('hold','protection'):
            target=True
        elif i>0 and not consecutive(samples[i-1],s):
            gaps+=1
        elif i>=3 and strategy!='hold' and all(consecutive(samples[j-1],samples[j]) for j in range(i-2,i+1)):
            # Signal from prior 3 observations only; current price used solely to
            # price hypothetical execution, not choose direction or optimize rules.
            ret=mid(samples[i-1])/mid(samples[i-3])-1
            if strategy=='momentum':
                if ret>=THRESHOLD: target=True
                elif ret<=0: target=False
            else: # Sell existing virtual inventory to cash, NEVER short spot.
                if ret<=-THRESHOLD: target=False
                elif ret>=THRESHOLD: target=True
        try:
            if target is True and qty==0:
                q,cost=buy(s,cash,BASE_FEE,buffer)
                # Do not enter active strategies if observed round-trip cost
                # consumes threshold. Initial hold/protection are equal baselines.
                if i!=0 and (1-sell(s,q,BASE_FEE,buffer)/cost)>=THRESHOLD:
                    skipped+=1
                else:
                    previous_entry=cost; qty=q; cash-=cost; buys+=1
            elif target is False and qty>0:
                proceeds=sell(s,qty,BASE_FEE,buffer)
                cash+=proceeds; completed_pnl+=proceeds-previous_entry
                qty=D(0); previous_entry=None; sells+=1
        except (ValueError, ArithmeticError):
            skipped+=1
        try:
            value=cash+(sell(s,qty,BASE_FEE,buffer) if qty else 0)
            peak=max(peak,value); max_dd=max(max_dd,(peak-value)/peak)
            marks.append(value)
        except (ValueError, ArithmeticError):
            marks.append(None); unpriced+=1
    last=marks[-1]
    return {'status':'UNPRICED' if last is None else 'PAPER_MARKED', 'observations':len(samples),
            'buy_count':buys,'sell_count':sells,'skipped_cost_size_depth':skipped,'gaps':gaps,
            'unpriced_marks':unpriced,'cash_quote':str(cash),'units':str(qty),
            'closed_round_trip_pnl_quote':str(completed_pnl),
            'net_if_liquidated_quote':None if last is None else str(last-CAPITAL),
            'net_if_liquidated_pct':None if last is None else str((last/CAPITAL-1)*100),
            'observed_max_drawdown_pct':str(max_dd*100)}


def score(tapes,start=START,end=END):
    per=prepare(tapes,start,end)
    return {'version':VERSION,'paper_only':True,'start_ms':start,'end_ms':end,
        'fee_model_each_side':str(BASE_FEE), 'stress_each_side':str(BUFFER),
        'fixed_signal_threshold_pct':str(THRESHOLD*100),'capital_per_pair_quote':str(CAPITAL),
        'note':'No actual fills. USD and EUR never summed. Observed drawdown omits moves between books.',
        'pairs':{symbol:{'observations':len(samples), 'first_ms':samples[0]['exchange_ms'] if samples else None,
            'last_ms':samples[-1]['exchange_ms'] if samples else None,
            'base':{k:replay(samples,k,D(0)) for k in ('hold','momentum','protection')},
            'stress':{k:replay(samples,k,BUFFER) for k in ('hold','momentum','protection')}}
                for symbol,samples in per.items()}}


def demo_book(t,midprice=100, bidqty='20', askqty='20', symbol='MON/USD'):
    return validate({'metadata':{'timestamp':t,'region':'EEA'},'data':{'bids':[{'price':str(D(str(midprice))*D('.999')),'quantity':bidqty}],
        'asks':[{'price':str(D(str(midprice))*D('1.001')),'quantity':askqty}]}},symbol,
        {'status':'active','base_step':'0.0001','min_order_size':'0.0001','max_order_size':'10000','min_order_size_quote':'0.1'},t,100)


def self_test():
    d=demo_book(START)
    q,cost=buy(d,CAPITAL,BASE_FEE,D(0))
    assert D(0)<cost<=CAPITAL and sell(d,q,BASE_FEE,D(0))<cost
    assert sell(d,q,BASE_FEE,BUFFER)<sell(d,q,BASE_FEE,D(0))
    assert replay([d], 'momentum',BUFFER)['buy_count']==0
    flat=[demo_book(START+i*HOUR) for i in range(5)]
    assert replay(flat,'momentum',D(0))['buy_count']==0
    up=[demo_book(START+i*HOUR,100+i*2) for i in range(7)]
    assert replay(up[:3],'momentum',D(0))['buy_count']==0
    assert replay(up,'momentum',D(0))['buy_count']==1
    assert dec(replay(up,'momentum',D(0))['net_if_liquidated_quote'])>0
    down=[demo_book(START+i*HOUR,100-i*3) for i in range(6)]
    assert replay(down,'momentum',D(0))['buy_count']==0
    assert replay(down,'protection',D(0))['sell_count']==1
    assert dec(replay(down,'protection',D(0))['net_if_liquidated_quote'])>dec(replay(down,'hold',D(0))['net_if_liquidated_quote'])
    gap=up[:3]+up[4:5]
    assert replay(gap,'momentum',D(0))['buy_count']==0 and replay(gap,'momentum',D(0))['gaps']==1
    tapes=[{'version':VERSION,'paper_only':True,'samples':[d,d,up[1]]}]
    assert len(prepare(tapes)['MON/USD'])==2
    try:prepare(tapes+[{'version':VERSION,'paper_only':True,'samples':[demo_book(START,101)]}])
    except ValueError:pass
    else:raise AssertionError('duplicate conflict not caught')
    for bad in [dict(d,region='UK'),dict(d,observed_ms=START+31000),dict(d,symbol='XRP/EUR'),dict(d,asks=[['90','20']])]:
        try:clean(bad)
        except ValueError:pass
        else:raise AssertionError('invalid tape accepted')
    thin=demo_book(START,bidqty='0.0001')
    try:buy(thin,CAPITAL,BASE_FEE,D(0))
    except ValueError:pass
    else:raise AssertionError('thin liquidity accepted')
    print('18 deterministic assertions passed (costs, depth, gaps, causal signals, exclusions, duplicates)')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--self-test',action='store_true'); p.add_argument('--capture',type=Path)
    p.add_argument('--score',nargs='+',type=Path); a=p.parse_args()
    if a.self_test:self_test();return
    if a.capture:
        snap=capture()
        # Exclusive create prevents silent replacement of an observation.
        with a.capture.open('x',encoding='utf-8') as f:json.dump(snap,f,indent=2)
        print(json.dumps({'version':VERSION,'valid_books':len(snap['samples']),'errors':snap['errors'],
            'cost_diagnostic':{s['symbol']:diagnostic(s) for s in snap['samples']}},indent=2))
        if not snap['samples']:raise SystemExit(2)
    elif a.score:
        print(json.dumps(score([json.loads(x.read_text(encoding='utf-8')) for x in a.score]),indent=2))
    else:p.error('choose --self-test, --capture or --score')


def diagnostic(s):
    result={}
    for name,buf in [('base',D(0)),('stress',BUFFER)]:
        try:
            q,cost=buy(s,CAPITAL,BASE_FEE,buf); proceeds=sell(s,q,BASE_FEE,buf)
            result[name]={'round_trip_loss_pct':str((1-proceeds/cost)*100),'break_even_price_move_pct':str((cost/proceeds-1)*100)}
        except (ValueError,ArithmeticError) as ex:result[name]={'unavailable':str(ex)}
    return result

if __name__=='__main__':main()
