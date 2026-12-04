"""Anonymous fixed-period educational historical study. Public GET only; no accounts, keys or orders. Not executable trade advice."""
from __future__ import annotations
import argparse, datetime as dt, hashlib, json, math, statistics, time
import urllib.parse, urllib.request, urllib.error
from pathlib import Path

HOUR=3600000; DAY=24*HOUR; BLOCK=28*DAY
END=int(dt.datetime(2026,12,4,tzinfo=dt.timezone.utc).timestamp()*1000)
START=END-3*BLOCK
FEES=(.001,.0025,.005)
ASSETS=('BTC','ETH')
VERSION='public-carry-study-20261204'
CAPITAL=100.



def utc(t):return dt.datetime.fromtimestamp(t/1000,dt.timezone.utc).isoformat()
def fmt(n):return round(n,6)
def digest(data):return hashlib.sha256(json.dumps(data,separators=(',',':'),sort_keys=True).encode()).hexdigest()


def fetch(host,path,params):
    if host != 'https://www.okx.com':raise ValueError('invalid public host')
    allowed={'/api/v5/market/history-candles','/api/v5/market/history-mark-price-candles','/api/v5/public/funding-rate-history'}
    if host.endswith('okx.com') and path not in allowed:raise ValueError('not public research path')
    url=host+path+'?'+urllib.parse.urlencode(params)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'YARVIS-PAPER-qualification/1','Accept':'application/json'}),timeout=15) as response:
                data=json.load(response)
            time.sleep(1.1 if 'revolut' in host else .25)
            if host.endswith('okx.com') and data.get('code')!='0':raise ValueError('OKX public response code '+str(data.get('code')))
            return data
        except urllib.error.HTTPError as e:
            if e.code!=429 or attempt==2:raise
            raw=e.headers.get('Retry-After')
            try:delay=float(raw)/(1000 if 'revolut' in host else 1) if raw else 3
            except ValueError:delay=3
            if delay>30:raise
            time.sleep(max(1.1,delay))
    raise RuntimeError('request failed')


def valid_bar(ts,o,h,l,c,v=1):
    t=int(ts); o,h,l,c,v=map(float,(o,h,l,c,v))
    if t%HOUR or not all(math.isfinite(x) for x in (o,h,l,c,v)) or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:raise ValueError('invalid OHLCV')
    return t,o,h,l,c,v


def insert(rows,r):
    if r[0] in rows and rows[r[0]]!=r:raise ValueError('contradictory duplicate bar')
    rows[r[0]]=r


def complete(rows,start,end):
    want=list(range(start,end,HOUR))
    missing=[t for t in want if t not in rows]
    if missing:raise ValueError(f'missing {len(missing)} closed hours; first {utc(missing[0])}')
    return [rows[t] for t in want]


def okx_bars(path,start,end,instrument,mark=False):
    out={};cursor=end;limit=100 if mark else 300
    for _ in range(60):
        page=fetch('https://www.okx.com','/api/v5/market/'+path,{'instId':instrument,'after':cursor,'bar':'1H','limit':limit})['data']
        if not page:break
        stamps=[int(x[0]) for x in page]
        if min(stamps)>=cursor:raise ValueError('pagination not progressing')
        for x in page:
            t=int(x[0]);
            if not start<=t<end:continue
            if x[-1]!='1':raise ValueError('unconfirmed candle')
            insert(out,valid_bar(*x[:5],1 if mark else x[5]))
        cursor=min(stamps)
        if cursor<=start:break
    return complete(out,start,end)


def okx_funding(start,end,instrument):
    rates={};cursor=end
    for _ in range(60):
        page=fetch('https://www.okx.com','/api/v5/public/funding-rate-history',{'instId':instrument,'after':cursor,'limit':100})['data']
        if not page:break
        oldest=min(int(x['fundingTime']) for x in page)
        if oldest>=cursor:raise ValueError('funding pagination not progressing')
        for x in page:
            t=int(x['fundingTime'])
            if start-8*HOUR<=t<end:
                if x['instId']!=instrument or t%HOUR:raise ValueError('funding symbol or time mismatch')
                r=float(x['realizedRate'])  # settled, not predicted funding
                if not math.isfinite(r) or abs(r)>.2:raise ValueError('invalid finalized rate')
                if t in rates and r!=rates[t]:raise ValueError('funding duplicate conflict')
                rates[t]=r
        cursor=oldest
        if oldest<=start-8*HOUR:break
    ts=sorted(rates)
    if not ts or ts[0]>start or ts[-1]<end-8*HOUR or any(b-a>8*HOUR for a,b in zip(ts,ts[1:])):
        raise ValueError('funding coverage incomplete, no zero filling')
    return rates


def block(spot,perp,marks,rates,a,b,cost):
    # Fractional 100 hypothetical units; spot asset and equal-quantity derivative hedge.
    # All initial costs included; collateral is reserved, no external borrowing assumed.
    s0,p0=spot[a][1],perp[a][1]
    sf,pf=spot[b-HOUR][4],perp[b-HOUR][4]
    q=CAPITAL/((s0+p0)*(1+cost))
    entryfee=q*(s0+p0)*cost
    reserve=CAPITAL-q*s0-entryfee
    exitfee=q*(sf+pf)*cost
    fund=0.; n=0; peak=CAPITAL; dd=0.; min_margin=1.
    for t in range(a,b,HOUR):
        # At entry timestamp skip settlement; conservative assumption of entering after it.
        if t>a and t in rates:
            fund+=q*marks[t][1]*rates[t];n+=1
        s,p,m=spot[t],perp[t],marks[t]
        if s[5]<=0 or p[5]<=0:raise ValueError('zero trade volume')
        # Gross conservative mark high checks separate collateral risk; not exchange liquidation formula.
        worst=m[2]
        min_margin=min(min_margin,(reserve+fund+q*(p0-worst))/(q*worst))
        combined=reserve+q*s[4]+q*(p0-m[4])+fund-q*(s[4]+m[4])*cost
        peak=max(peak,combined);dd=max(dd,1-combined/peak)
    basis=q*((sf-s0)-(pf-p0))
    net=basis+fund-entryfee-exitfee
    return {'net_pct':fmt(net),'funding_quote':fmt(fund),'basis_pnl_quote':fmt(basis),
        'modeled_cost_quote':fmt(entryfee+exitfee),'funding_settlements':n,
        'spot_change_pct':fmt(100*(sf/s0-1)),'marked_drawdown_pct':fmt(100*dd),
        'minimum_margin_proxy_pct':fmt(100*min_margin),
        'margin_proxy_breached':min_margin<.1}

def run():
    result={'version':VERSION,'historical_simulation_only':True,'start_utc':utc(START),
            'end_exclusive_utc':utc(END),'block_days':28,'capital_quote':100,
            'cost_each_leg_each_side':FEES,'instruments':{},
            'limitations':'Fixed-date hypothetical hold, prices are hourly open/close proxies, realized funding times mark-open proxy, no execution or account data; margin proxy is not actual exchange liquidation check. Positive historical blocks are not proof of future returns.'}
    for asset in ASSETS:
        try:
            sp=okx_bars('history-candles',START,END,asset+'-USDT')
            pe=okx_bars('history-candles',START,END,asset+'-USDT-SWAP')
            ma=okx_bars('history-mark-price-candles',START,END,asset+'-USDT-SWAP',True)
            fu=okx_funding(START,END,asset+'-USDT-SWAP')
            spot,perp,marks=({r[0]:r for r in x} for x in (sp,pe,ma))
            blocks=[]
            for a in range(START,END,BLOCK):
                b=a+BLOCK
                blocks.append({'start':utc(a),'end_exclusive':utc(b),'cost_cases':{
                    str(cost):block(spot,perp,marks,fu,a,b,cost) for cost in FEES}})
            complete_pass=all(x['cost_cases'][str(FEES[-1])]['net_pct']>0 and not x['cost_cases'][str(FEES[-1])]['margin_proxy_breached'] for x in blocks)
            result['instruments'][asset]={'status':'HISTORICAL_SCREEN_ONLY' if complete_pass else 'FAILED_STRESS_SCREEN',
                'hours':len(sp),'funding_record_count':len(fu),'sha256':digest([sp,pe,ma,fu]),'blocks':blocks}
        except (ValueError,KeyError,IndexError,TypeError,ArithmeticError,OSError) as e:
            result['instruments'][asset]={'status':'DATA_UNAVAILABLE','reason':str(e)[:240]}
        print(asset,result['instruments'][asset]['status'],flush=True)
    return result

def selftest():
    a=0;b=2*HOUR
    spot={t:(t,100.,100.,100.,100.,10.) for t in range(a,b,HOUR)}
    x=block(spot,spot,spot,{HOUR:.01},a,b,.001)
    assert abs(x['net_pct']-(.5-.2)/1.001)<.000002,x
    assert x['funding_settlements']==1 and x['minimum_margin_proxy_pct']>90
    y=block(spot,spot,spot,{},a,b,.005)
    assert y['net_pct']<0 and not y['margin_proxy_breached'],y
    print('Selftest OK')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--selftest',action='store_true');p.add_argument('--output',type=Path);args=p.parse_args()
    if args.selftest:selftest()
    else:
        r=run(); raw=json.dumps(r,separators=(',',':'),sort_keys=True)
        if args.output:args.output.write_text(raw+'\n')
        print('PUBLIC_CARRY_RESULT='+raw,flush=True)
