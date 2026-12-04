"""Public-data educational prospective observation only. No private accounts or orders."""
import time, json, math, urllib.parse, urllib.request
from pathlib import Path
from datetime import datetime, timezone
ASSETS=('BTC','ETH')
CAPITAL=100.
COSTS=(.001,.0025,.005)
HOUR=3600000
BASE=Path('research/public-carry-forward-baseline-20261204.json')
ALLOWED={'/api/v5/market/ticker','/api/v5/public/funding-rate-history','/api/v5/market/history-mark-price-candles'}
def now():return int(time.time()*1000)
def utc(x):return datetime.fromtimestamp(x/1000,timezone.utc).isoformat()
def request(path,**params):
    assert path in ALLOWED
    url='https://www.okx.com'+path+'?'+urllib.parse.urlencode(params)
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'Public-carry-observer/1','Accept':'application/json'}),timeout=15) as r:
        payload=json.load(r)
    if payload['code']!='0' or not payload['data']:raise ValueError('public endpoint unavailable')
    return payload['data']
def tick(symbol):
    x=request('/api/v5/market/ticker',instId=symbol)[0]
    t=int(x['ts']); bid=float(x['bidPx']);ask=float(x['askPx'])
    valid=x['instId']==symbol and 0<bid<=ask and all(map(math.isfinite,(bid,ask))) and -2000<=now()-t<=15000
    if not valid:raise ValueError('stale or invalid public quote: '+symbol)
    return {'ts':t,'bid':bid,'ask':ask}
def snapshot():
    o={}
    for a in ASSETS:
        s=tick(a+'-USDT');p=tick(a+'-USDT-SWAP')
        if abs(s['ts']-p['ts'])>10000:raise ValueError('quotes not synchronized')
        o[a]={'spot':s,'perp':p,'observed_ts':max(s['ts'],p['ts'])}
    return o
def funding(a,start,end):
    # Only settled funding. Mark hourly open is a documented measurement proxy.
    if end-start>8*24*HOUR:raise ValueError('observation window exceeded')
    records=request('/api/v5/public/funding-rate-history',instId=a+'-USDT-SWAP',limit=100)
    floor=(start//HOUR)*HOUR
    if min(int(r['fundingTime']) for r in records)>start:raise ValueError('funding history begins after baseline')
    rates={}
    for r in records:
        t=int(r['fundingTime'])
        if not start<t<=end:continue
        if r['instId']!=a+'-USDT-SWAP' or t%HOUR:raise ValueError('unexpected settlement timestamp or symbol')
        rate=float(r['realizedRate'])
        if not math.isfinite(rate):raise ValueError('invalid settled rate')
        if t in rates and rate!=rates[t]:raise ValueError('conflicting rate')
        rates[t]=rate
    times=[start]+sorted(rates)+[end]
    if any(y-x>8*HOUR+120000 for x,y in zip(times,times[1:])):raise ValueError('missing settled funding history')
    if not rates:return []
    marks={}
    cursor=(end//HOUR+1)*HOUR
    for _ in range(4):
        page=request('/api/v5/market/history-mark-price-candles',instId=a+'-USDT-SWAP',bar='1H',limit=100,after=cursor)
        old=min(int(r[0]) for r in page)
        if old>=cursor:raise ValueError('mark pagination stuck')
        for row in page:
            t=int(row[0])
            if t in rates:
                mark=float(row[1])
                if not math.isfinite(mark) or mark<=0:raise ValueError('invalid mark')
                marks[t]=mark
        cursor=old
        if old<=floor:break
    if set(marks)!=set(rates):raise ValueError('missing funding price proxy')
    return [{'ts':t,'rate':rates[t],'mark_open_proxy':marks[t]} for t in sorted(rates)]
def compare(b,e,f,cost):
    s0,p0=b['spot']['ask'],b['perp']['bid']
    sb,pa=e['spot']['bid'],e['perp']['ask']
    q=CAPITAL/((s0+p0)*(1+cost))
    entry_cost=q*(s0+p0)*cost
    exit_cost=q*(sb+pa)*cost
    fund=q*sum(fx['rate']*fx['mark_open_proxy'] for fx in f)
    price_pnl=q*((sb-s0)+(p0-pa))
    collateral=CAPITAL-q*s0-entry_cost
    return {'net_if_closed_pct':round(price_pnl+fund-entry_cost-exit_cost,8),
            'mark_to_quote_price_pnl_pct':round(price_pnl,8),'hypothetical_funding_pct':round(fund,8),
            'modeled_round_trip_cost_pct':round(entry_cost+exit_cost,8),
            'separate_collateral_proxy_pct':round(100*(collateral+fund+q*(p0-pa))/(q*pa),6)}
def evaluate(b,e):
    result={}
    for a in ASSETS:
        f=funding(a,b[a]['observed_ts'],e[a]['observed_ts'])
        result[a]={'elapsed_seconds':(e[a]['observed_ts']-b[a]['observed_ts'])/1000,'settled_count':len(f),'settlements':f,
                   'cost_cases':{str(c):compare(b[a],e[a],f,c) for c in COSTS}}
    return result
def selftest():
    t={'spot':{'ask':101.,'bid':99.},'perp':{'ask':101.,'bid':99.}}
    r=compare(t,t,[],.001)
    assert r['net_if_closed_pct']<0 and r['hypothetical_funding_pct']==0
    print('selftest ok')
if __name__=='__main__':
    selftest()
    if BASE.exists():
        base=json.loads(BASE.read_text())['baseline']
        end=snapshot()
    else:
        base=snapshot()
        print('BASELINE_UTC='+utc(max(x['observed_ts'] for x in base.values())),flush=True)
        time.sleep(12)
        end=snapshot()
    result={'paper_only':True,'baseline':base,'observation':end,'observations':evaluate(base,end),'virtual_units':CAPITAL,
            'limits':'Top-of-book quote proxy, fractional sizes, hypothetical fees, settled funding rate times hourly mark open; no execution, depth or liquidation assurance; no real funds. No account API.'}
    print('CARRY_FORWARD_RESULT='+json.dumps(result,separators=(',',':'),sort_keys=True),flush=True)
