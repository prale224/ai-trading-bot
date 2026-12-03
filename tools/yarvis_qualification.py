"""Fixed historical falsification of YARVIS candidates. PAPER ONLY.
No authentication, private account data, transfer or order method. Never live-enable.
The extra historical window predates the previously reported Nov 5-Dec 3 tests.
No parameter search; historical checks are NOT prospective proof.
"""
from __future__ import annotations
import argparse, datetime as dt, hashlib, json, math, statistics, time
import urllib.parse, urllib.request, urllib.error
from pathlib import Path

HOUR=3600000; DAY=24*HOUR; BLOCK=14*DAY
START=int(dt.datetime(2026,9,10,7,tzinfo=dt.timezone.utc).timestamp()*1000)
END=START+4*BLOCK
FEES=(.0019,.003)  # modeled all-in per side, not the user's actual futures fee
SPOT=('BTC-EUR','ETH-EUR','SOL-EUR','PEPE-EUR')
FUT='MON-USDT-SWAP'
VERSION='qualification-20261203-v1'


def utc(t):return dt.datetime.fromtimestamp(t/1000,dt.timezone.utc).isoformat()
def fmt(n):return round(n,6)
def digest(data):return hashlib.sha256(json.dumps(data,separators=(',',':'),sort_keys=True).encode()).hexdigest()


def fetch(host,path,params):
    if host not in ('https://www.okx.com','https://revx.revolut.com'):raise ValueError('invalid public host')
    allowed={'/api/v5/market/history-candles','/api/v5/market/history-mark-price-candles','/api/v5/public/funding-rate-history'}
    if host.endswith('okx.com') and path not in allowed:raise ValueError('not public research path')
    if host.endswith('revolut.com') and path not in {'/api/1.0/public/candles/'+s for s in SPOT}:raise ValueError('not approved public path')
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


def okx_bars(path,start,end,mark=False):
    out={};cursor=end;limit=100 if mark else 300
    for _ in range(60):
        page=fetch('https://www.okx.com','/api/v5/market/'+path,{'instId':FUT,'after':cursor,'bar':'1H','limit':limit})['data']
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


def okx_funding(start,end):
    rates={};cursor=end
    for _ in range(60):
        page=fetch('https://www.okx.com','/api/v5/public/funding-rate-history',{'instId':FUT,'after':cursor,'limit':100})['data']
        if not page:break
        oldest=min(int(x['fundingTime']) for x in page)
        if oldest>=cursor:raise ValueError('funding pagination not progressing')
        for x in page:
            t=int(x['fundingTime'])
            if start-8*HOUR<=t<end:
                if x['instId']!=FUT or t%HOUR:raise ValueError('funding symbol or time mismatch')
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


def revx_bars(symbol,start,end):
    rows={}; reloaded=[]; aggregated=[]
    def page(interval,a,b):
        payload=fetch('https://revx.revolut.com','/api/1.0/public/candles/'+symbol,{'interval':interval,'since':a,'until':b-1,'region':'EEA'})
        if payload['metadata']['region']!='EEA' or int(payload['metadata']['timestamp'])<b:raise ValueError('region or completion mismatch')
        return payload['data']
    def add(x):insert(rows,valid_bar(x['start'],x['open'],x['high'],x['low'],x['close'],x['volume']))
    for a in range(start,end,200*HOUR):
        b=min(a+200*HOUR,end)
        for x in page(60,a,b):
            if a<=int(x['start'])<b:add(x)
    missing=[t for t in range(start,end,HOUR) if t not in rows]
    if len(missing)>8:raise ValueError(f'{symbol}: {len(missing)} missing hours; first {utc(missing[0])}')
    for t in missing:
        # Retry exact hour rather than impute a price. If 60m candle remains missing,
        # require all four genuine 15m source bars before OHLCV aggregation.
        for x in page(60,t-HOUR,t+2*HOUR):
            if int(x['start'])==t:add(x)
        if t in rows:
            reloaded.append(utc(t));continue
        sub={}
        for x in page(15,t,t+HOUR):
            stamp=int(x['start']);o,h,l,c,v=map(float,(x['open'],x['high'],x['low'],x['close'],x['volume']))
            if not t<=stamp<t+HOUR:continue
            if (stamp-t)%900000 or not all(math.isfinite(a) for a in (o,h,l,c,v)) or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:raise ValueError('invalid source 15m bar')
            value=(stamp,o,h,l,c,v)
            if stamp in sub and sub[stamp]!=value:raise ValueError('contradictory source 15m bar')
            sub[stamp]=value
        if set(sub)==set(range(t,t+HOUR,900000)):
            bars=[sub[x] for x in sorted(sub)]
            insert(rows,valid_bar(t,bars[0][1],max(x[2] for x in bars),min(x[3] for x in bars),bars[-1][4],sum(x[5] for x in bars)))
            aggregated.append(utc(t))
    still_missing=[utc(t) for t in range(start,end,HOUR) if t not in rows]
    return rows, {'exact_refetch':reloaded,'actual_15m_aggregations':aggregated,'missing':still_missing}


def simulate_perp(rows,marks,rates,start,end,cost,allow_short=True):
    """Same locked SMA24/72 and 0.5%/0.15% bands; independent implementation.
    Position sizes are idealized fractional no leverage. Funding uses mark open proxy.
    Trades at OHLC open/close are not fills; separate observed intrabar adverse risk.
    """
    eq=peak=100.;position=0;q=0.;last=None;entry=0.;n=w=0;fund=0.;longp=shortp=0.;dd=worst=0.;fees=0.
    def track(value):
        nonlocal peak,dd
        peak=max(peak,value);dd=max(dd,1-value/peak)
    def close(price):
        nonlocal eq,n,w,longp,shortp,fees
        f=q*price*cost;eq-=f;fees+=f;pl=eq-entry;n+=1;w+=pl>0
        if position==1:longp+=pl
        else:shortp+=pl
        track(eq)
    for i,(t,o,h,l,c,v) in enumerate(rows):
        if not start<=t<end:continue
        if i<72:raise ValueError('warmup missing')
        if last is not None:eq+=position*q*(o-last)
        if position and t in rates:
            x=-position*q*marks[t][1]*rates[t];eq+=x;fund+=x
        track(eq)
        closes=[r[4] for r in rows[i-72:i]]
        gap=statistics.fmean(closes[-24:])/statistics.fmean(closes)-1
        if gap>=.005:target=1
        elif allow_short and gap<=-.005:target=-1
        elif position==1 and gap>.0015:target=1
        elif position==-1 and gap<-.0015:target=-1
        else:target=0
        if target!=position:
            if position:close(o)
            position=target;q=0.
            if position:
                if eq<=0:raise ValueError('capital exhausted')
                if v<=0:raise ValueError('unpriced theoretical entry')
                entry=eq;q=eq/(o*(1+cost));f=q*o*cost;eq-=f;fees+=f;track(eq)
        # Mark extreme is not an exact intrabar execution trace; conservative proxy.
        if position:
            adverse=marks[t][3] if position==1 else marks[t][2]
            worst=max(worst,1-(eq+position*q*(adverse-o))/peak)
        eq+=position*q*(c-o);track(eq);last=c
    if last is None:raise ValueError('no completed bars')
    if position:close(last)
    return {'net_pct':fmt(eq-100),'max_marked_drawdown_pct':fmt(100*dd),'adverse_intrabar_proxy_pct':fmt(100*worst),
        'fees_quote':fmt(fees),'actual_rate_funding_pnl_quote':fmt(fund),'closed_trades':n,'winning_trades':w,
        'long_pnl_quote':fmt(longp),'short_pnl_quote':fmt(shortp)}


def spot_daily(tables,start,end,cost):
    """One asset or EUR cash. Pre-fixed seven-day return > 1%, 3d SMA > 14d.
    Switch once daily at block-start-aligned hour, next open. No USD conversion.
    Cost is per leg, not live pricing. Whole virtual EUR 30, no leverage.
    """
    cash=30.;units=0.;pos=None;peak=30.;dd=0.;closed=wins=0;fees=0.;entry=0.;alloc={p:0 for p in SPOT};alloc['CASH']=0
    maps={s:{x[0]:x for x in r} for s,r in tables.items()}
    def target(t):
        candidates=[]
        for s in SPOT:
            prev=[maps[s][u][4] for u in range(t-336*HOUR,t,HOUR)]
            momentum=prev[-1]/prev[-169]-1
            if momentum>.01 and statistics.fmean(prev[-72:])>statistics.fmean(prev):candidates.append((momentum,s))
        return max(candidates)[1] if candidates else None
    def close(t,closing=False):
        nonlocal cash,units,pos,closed,wins,fees
        r=maps[pos][t];p=r[4] if closing else r[1]
        if r[5]<=0:raise ValueError('unpriced spot exit OHLCV')
        gross=units*p;f=gross*cost;fees+=f;cash+=gross-f;closed+=1;wins+=cash>entry;units=0.;pos=None
    for t in range(start,end,HOUR):
        if (t-start)%DAY==0:
            desired=target(t)
            if desired!=pos:
                if pos:close(t)
                if desired:
                    r=maps[desired][t]
                    if r[5]<=0:raise ValueError('unpriced spot entry OHLCV')
                    entry=cash;units=cash/(r[1]*(1+cost));fees+=units*r[1]*cost;cash=0.;pos=desired
        alloc[pos or 'CASH']+=1
        value=cash+(units*maps[pos][t][4]*(1-cost) if pos else 0.)
        peak=max(peak,value);dd=max(dd,1-value/peak)
    if pos:close(end-HOUR,True)
    holds={s:fmt((maps[s][end-HOUR][4]*(1-cost)/(maps[s][start][1]*(1+cost))-1)*100) for s in SPOT}
    return {'net_pct':fmt((cash/30-1)*100),'max_marked_drawdown_pct':fmt(dd*100),'closed_trades':closed,'winning_trades':wins,
        'fee_quote':fmt(fees),'hours_by_allocation':alloc,'hold_net_pct':holds}


def gate(blocks):
    # A deliberately conservative engineering gate, NOT a recommendation or live permission.
    assert len(blocks)==4
    reasons=[]
    if any(b['base']['net_pct']<=0 for b in blocks):reasons.append('nonpositive base historical block')
    if any(b['stress']['net_pct']<=0 for b in blocks):reasons.append('nonpositive stressed historical block')
    if any(b['stress']['max_marked_drawdown_pct']>15 for b in blocks):reasons.append('stressed marked drawdown above 15%')
    if sum(b['stress']['closed_trades'] for b in blocks)<12:reasons.append('fewer than 12 closed trades in extra history')
    return {'status':'REJECT_HISTORICAL' if reasons else 'HISTORICAL_SCREEN_ONLY','reasons':reasons,
        'live_enabled':False,'prospective_evidence_required':True}


def outcome():
    out={'version':VERSION,'paper_only':True,'start_utc':utc(START),'end_exclusive_utc':utc(END),
        'block_days':14,'base_cost_each_leg':FEES[0],'stress_cost_each_leg':FEES[1],
        'limitations':'Retrospective extra history, not a prospective guarantee, open-price model; actual trade eligibility, historical depth, account fee, lot steps and funding mark exactness not verified.',
        'futures':{},'spot':{}}
    try:
        bars=okx_bars('history-candles',START-72*HOUR,END)
        m=okx_bars('history-mark-price-candles',START,END,True);marks={r[0]:r for r in m};rates=okx_funding(START,END)
        blocks=[]
        for a in range(START,END,BLOCK):
            b=a+BLOCK
            blocks.append({'start_utc':utc(a),'end_utc':utc(b),'base':simulate_perp(bars,marks,rates,a,b,FEES[0]),
                'stress':simulate_perp(bars,marks,rates,a,b,FEES[1]),'long_cash':simulate_perp(bars,marks,rates,a,b,FEES[0],False)})
        out['futures']={'instrument':FUT,'quote':'USDT','closed_eval_hours':(END-START)//HOUR,'warmup_hours':72,
            'mark_hours':len(m),'funding_records':len(rates),'public_data_sha256':digest([bars,m,rates]),'blocks':blocks,'gate':gate(blocks)}
    except (ValueError,KeyError,IndexError,TypeError,ArithmeticError,OSError) as e:out['futures']={'status':'UNAVAILABLE','reason':str(e)[:240]}
    try:
        fetched={s:revx_bars(s,START-336*HOUR,END) for s in SPOT};blocks=[]
        coverage={s:fetched[s][1] for s in SPOT}
        for a in range(START,END,BLOCK):
            b=a+BLOCK
            try:
                tables={s:complete(fetched[s][0],a-336*HOUR,b) for s in SPOT}
                blocks.append({'start_utc':utc(a),'end_utc':utc(b),'base':spot_daily(tables,a,b,FEES[0]),'stress':spot_daily(tables,a,b,FEES[1])})
            except ValueError as err:
                blocks.append({'start_utc':utc(a),'end_utc':utc(b),'status':'UNAVAILABLE','reason':str(err)})
        qualified=gate(blocks) if all('base' in b for b in blocks) else {'status':'INCOMPLETE_BLOCKED','reasons':['missing independent block'], 'live_enabled':False, 'prospective_evidence_required':True}
        out['spot']={'pairs':SPOT,'quote':'EUR','planned_eval_hours_per_pair':(END-START)//HOUR,'warmup_hours':336,
            'coverage':coverage,'public_data_sha256':digest({s:sorted(fetched[s][0].values()) for s in SPOT}),'blocks':blocks,'gate':qualified}
    except (ValueError,KeyError,IndexError,TypeError,ArithmeticError,OSError) as e:out['spot']={'status':'UNAVAILABLE','reason':str(e)[:240]}
    return out


def selftest():
    t=START-72*HOUR; end=START+12*HOUR
    def bars(d):return [(x,100+i*d,100+i*d,100+i*d,100+i*d,1) for i,x in enumerate(range(t,end,HOUR))]
    flat=bars(0);up=bars(.5);down=bars(-.5)
    def sim(rs,fee=.0019,short=True,rates=None):return simulate_perp(rs,{r[0]:r for r in rs},rates or {},START,end,fee,short)
    assert sim(flat)['net_pct']==0
    assert sim(up)['net_pct']>0 and sim(down)['net_pct']>0
    assert sim(down,short=False)['net_pct']==0
    assert sim(up,.003)['net_pct']<sim(up)['net_pct']
    assert sim(down,rates={START+HOUR:-.01})['net_pct']<sim(down)['net_pct']
    try:complete({r[0]:r for r in up[1:]},t,end)
    except ValueError:pass
    else:raise AssertionError('accepted missing hour')
    k=START-336*HOUR; e=START+2*DAY
    steady={s:[(x,100,100,100,100,1) for x in range(k,e,HOUR)] for s in SPOT}
    assert spot_daily(steady,START,e,.0019)['net_pct']==0
    trend={s:[(x,100+i*.5,100+i*.5,100+i*.5,100+i*.5,1) for i,x in enumerate(range(k,e,HOUR))] for s in SPOT}
    assert spot_daily(trend,START,e,.0019)['closed_trades']==1
    assert spot_daily(trend,START,e,.003)['net_pct']<spot_daily(trend,START,e,.0019)['net_pct']
    good={'base':{'net_pct':1},'stress':{'net_pct':1,'max_marked_drawdown_pct':1,'closed_trades':4}}
    assert gate([good]*4)['status']=='HISTORICAL_SCREEN_ONLY' and not gate([good]*4)['live_enabled']
    bad={**good,'stress':{'net_pct':-1,'max_marked_drawdown_pct':1,'closed_trades':4}}
    assert gate([good]*3+[bad])['status']=='REJECT_HISTORICAL'
    print('11 deterministic checks passed — causal signals, cost, funding, coverage and no live permission')


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--self-test',action='store_true');p.add_argument('--output',type=Path);a=p.parse_args()
    if a.self_test:selftest();return
    result=outcome();raw=json.dumps(result,indent=2)
    if a.output:
        with a.output.open('x',encoding='utf-8') as f:f.write(raw+'\n')
    print('YARVIS_QUALIFICATION='+json.dumps(result,separators=(',',':')))
    if all(result[x].get('status')=='UNAVAILABLE' for x in ('futures','spot')):raise SystemExit(2)
if __name__=='__main__':main()
