"""Independent public-market PAPER execution experiment. No account or order APIs.
Generic 100 quote-unit virtual portfolio, fixed historical-on-arrival rule.
Public GET-only; no credentials, signals or real-order functions.
"""
import argparse, hashlib, json, math, statistics, time, urllib.request, urllib.error, urllib.parse
from datetime import datetime, timezone

HOST='https://revx.revolut.com/api/'
PAIRS=('BTC-USD','ETH-USD')
SAMPLES=32
WAIT_MS=15000
HOLD_MS=30000
CAPITAL=100.
QUOTE_SIZE=25.
COSTS=(0.,.0005)
TAKER=.0009
LAST_CALL=0.
def now():return int(time.time()*1000)
def utc(t):return datetime.fromtimestamp(t/1000,timezone.utc).isoformat()
def num(x):
    n=float(x)
    if not math.isfinite(n) or n<=0:raise ValueError('invalid number')
    return n
def fetch(path,params):
    global LAST_CALL
    allowed={'2.0/public/order-book/'+p for p in PAIRS}|{'1.0/public/trades/all'}
    if path not in allowed:raise ValueError('public allowlist')
    for attempt in range(3):
        time.sleep(max(0,1.15-(time.monotonic()-LAST_CALL)))
        LAST_CALL=time.monotonic()
        try:
            req=urllib.request.Request(HOST+path+'?'+urllib.parse.urlencode(params),headers={'User-Agent':'public-maker-study/1','Accept':'application/json'})
            with urllib.request.urlopen(req,timeout=12) as f:d=json.load(f)
            ms=round((time.monotonic()-LAST_CALL)*1000,2)
            return d,ms
        except urllib.error.HTTPError as e:
            if e.code!=429 or attempt==2:raise
            time.sleep(max(1.2,min(15,float(e.headers.get('Retry-After','3000'))/1000)))
def book(pair):
    r,ms=fetch('2.0/public/order-book/'+pair,{'region':'EEA','limit':20})
    stamp=int(r['metadata']['timestamp'])
    observed=now()
    if r['metadata']['region']!='EEA' or not -2000<=observed-stamp<=5000 or ms>2500:raise ValueError('stale book')
    levels={}
    for side in ('bids','asks'):
        x=[(num(v['price']),num(v['quantity'])) for v in r['data'][side]]
        if not x or len(set(p for p,q in x))!=len(x):raise ValueError('invalid book levels')
        if x!=sorted(x,reverse=side=='bids'):raise ValueError('unsorted book')
        levels[side]=x
    if levels['bids'][0][0]>=levels['asks'][0][0]:raise ValueError('crossed book')
    return {'t':observed,'source_t':stamp,'latency_ms':ms,**levels}
def tape(pair,start,end):
    records={};cursor=None;seen=set();pages=0
    for _ in range(25):
        p={'symbol':pair,'start_date':start,'end_date':end,'region':'EEA','limit':100}
        if cursor:p['cursor']=cursor
        r,_=fetch('1.0/public/trades/all',p);pages+=1
        m=r['metadata']
        if int(m['timestamp'])<end:raise ValueError('tape not finalized')
        for x in r['data']:
            if x['region']!='EEA' or x['symbol']!=pair.replace('-','/') or not start<=int(x['timestamp'])<=end:raise ValueError('tape symbol/region/range')
            k=x['id']
            if not isinstance(k,str) or not k:raise ValueError('missing event id')
            val=(int(x['timestamp']),num(x['price']),num(x['quantity']))
            if k in records and records[k]!=val:raise ValueError('conflicting trade')
            records[k]=val
        cursor=m.get('next_cursor')
        if not cursor:
            return sorted(records.values()),pages
        if cursor in seen:raise ValueError('repeated cursor')
        seen.add(cursor)
    raise ValueError('tape page cap; incomplete')
def liquidate(row,qty,taker_cost):
    left=qty;proceeds=0.
    for price,volume in row['bids']:
        take=min(left,volume);left-=take;proceeds+=take*price
        if left<1e-10:return proceeds*(1-taker_cost)
    raise ValueError('insufficient visible exit depth')
def simulate(rows,trades,passive_cost,queue_stress):
    # Strictly future prints crossing the quote; queue stress deducts all displayed
    # ahead volume from cumulative crossing volume, even when cancellations likely occur.
    # It deliberately does not call touch or a disappearing level a fill.
    cash=CAPITAL;qty=0.;entry_cost=0.;entered=0;quote=None;peak=CAPITAL;dd=0.
    closed=[];attempts=0;entries=0;passive_exits=0;forced_exits=0;expired=0;markouts=[]
    fee=TAKER+passive_cost;prev=rows[0]['t'];index=0
    for i,row in enumerate(rows):
        t=row['t'];bid=row['bids'][0][0];ask=row['asks'][0][0];mid=(bid+ask)/2
        interval=[]
        while index<len(trades) and trades[index][0]<=t:
            x=trades[index];index+=1
            if x[0]>prev:interval.append(x)
        if quote:
            side,price,amount,active,until,ahead,acc=quote
            for ts,p,vol in interval:
                if not active<ts<=until:continue
                if (p<price if side=='buy' else p>price):
                    acc+=vol
                    if acc+1e-12>=amount+ahead:
                        if side=='buy':
                            qty=amount;entry_cost=qty*price*(1+passive_cost);cash-=entry_cost;entered=ts;entries+=1
                            if cash< -1e-8:raise ValueError('negative cash')
                            markouts.append(100*(mid/price-1))
                        else:
                            proceeds=qty*price*(1-passive_cost);cash+=proceeds;closed.append(proceeds-entry_cost);qty=0.;passive_exits+=1
                            markouts.append(100*(price/mid-1))
                        quote=None;break
            if quote:
                if t>=until:expired+=1;quote=None
                else:quote=(side,price,amount,active,until,ahead,acc)
        if qty and (t-entered>=HOLD_MS or i==len(rows)-1):
            proceeds=liquidate(row,qty,fee);cash+=proceeds;closed.append(proceeds-entry_cost);qty=0.;quote=None;forced_exits+=1
        # Verify same best-price quote across two observations. Do not fill same tick.
        if quote is None and 0<i<len(rows)-1:
            side='sell' if qty else 'buy'
            key='asks' if qty else 'bids'
            price,visible=row[key][0]
            if price==rows[i-1][key][0][0]:
                amount=qty if qty else min(QUOTE_SIZE,cash)/(price*(1+passive_cost))
                if amount>0:
                    ahead=visible if queue_stress else 0.
                    quote=(side,price,amount,t+500,t+500+WAIT_MS,ahead,0.);attempts+=1
        mark=cash+(liquidate(row,qty,fee) if qty else 0.)
        peak=max(peak,mark);dd=max(dd,1-mark/peak)
        prev=t
    return {'hypothetical_quote_attempts':attempts,'estimated_passive_entries':entries,'estimated_passive_exits':passive_exits,
      'modeled_taker_liquidations':forced_exits,'expired_quotes':expired,'closed_virtual_cycles':len(closed),'winning_cycles':sum(x>0 for x in closed),
      'net_pct':round((cash/CAPITAL-1)*100,8),'max_marked_drawdown_pct':round(dd*100,8),
      'mean_observation_markout_pct':round(statistics.fmean(markouts),8) if markouts else None,
      'final_inventory':qty,'actual_profit':None}
def selftest():
    rows=[{'t':t*1000,'bids':[(100.,.1),(99.,5.)],'asks':[(101.,.1),(102.,5.)]} for t in range(10)]
    # No fills on touches, no same-quote-time fills, and nonzero visible queue must be overcome.
    x=simulate(rows,[(2000,100.,10.)],0.,True);assert x['estimated_passive_entries']==0
    x=simulate(rows,[(1000,99.,10.)],0.,True);assert x['estimated_passive_entries']==0
    x=simulate(rows,[(2000,99.,.26)],0.,True);assert x['estimated_passive_entries']==0
    x=simulate(rows,[(2000,99.,.36),(3000,102.,.36)],0.,True);assert x['estimated_passive_entries']==1 and x['estimated_passive_exits']==1 and x['net_pct']>0,x
    x=simulate(rows,[(2000,99.,.36)],.0005,True);assert x['modeled_taker_liquidations']==1 and x['net_pct']<0 and x['final_inventory']==0,x
    assert abs(liquidate(rows[0],.2,0)-19.9)<1e-9
    try:liquidate(rows[0],100,0);raise AssertionError('expected depth failure')
    except ValueError:pass
    print('7 PAPER assertions passed',flush=True)
def run():
    result={'paper_only':True,'real_orders':0,'samples_target_per_market':SAMPLES,'instrument_results':{},
      'limits':'Public order book snapshots and later trade tape, not real fills. Queue stress requires crossing volume greater than displayed ahead and virtual quantity; conservative proxy, not exact queue. Fractional virtual sizes, no venue eligibility checked. End/timeout inventory liquidated with displayed depth and modeled fees. Short sample is not evidence of reliable future return.'}
    for pair in PAIRS:
        try:
            rows=[]
            for i in range(SAMPLES):
                r=book(pair)
                if rows and (r['source_t']<=rows[-1]['source_t'] or not 0<r['t']-rows[-1]['t']<=5000):
                    raise ValueError('nonprogressing or gapped book')
                rows.append(r)
            time.sleep(2)
            trades,pages=tape(pair,rows[0]['t'],rows[-1]['t'])
            models={}
            for name,stress in [('strict_crossing',False),('queue_stress',True)]:
                models[name]={str(c):simulate(rows,trades,c,stress) for c in COSTS}
            result['instrument_results'][pair]={'status':'PAPER_EVALUATED','valid_books':len(rows),'trades':len(trades),'tape_pages':pages,
              'start_utc':utc(rows[0]['t']),'end_utc':utc(rows[-1]['t']),'seconds':(rows[-1]['t']-rows[0]['t'])/1000,
              'median_latency_ms':statistics.median(r['latency_ms'] for r in rows),
              'median_spread_pct':round(100*statistics.median((r['asks'][0][0]-r['bids'][0][0])/((r['asks'][0][0]+r['bids'][0][0])/2) for r in rows),8),
              'data_sha256':hashlib.sha256(json.dumps([rows,trades],sort_keys=True,separators=(',',':')).encode()).hexdigest(),'models':models}
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError,OSError) as e:
            result['instrument_results'][pair]={'status':'DATA_UNAVAILABLE','reason':type(e).__name__+': '+str(e)[:180]}
        print(pair,result['instrument_results'][pair]['status'],flush=True)
    print('PUBLIC_MAKER_RESULT='+json.dumps(result,separators=(',',':'),sort_keys=True),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--selftest',action='store_true');a=p.parse_args()
    if a.selftest:selftest()
    else:run()
