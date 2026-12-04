"""Finite anonymous public quote observation. No account access or execution.
Pre-fixed lead-lag hypothesis; report aggregate model statistics, never live signals."""
import json, math, statistics, time, urllib.request, urllib.parse, hashlib
from datetime import datetime,timezone
from concurrent.futures import ThreadPoolExecutor
PAIRS=('BTC-USD','ETH-USD')
SAMPLES=72
COSTS=(0.,.0009,.0019)
# Fixed non-overlapping windows: reference move > 0.05%, while target lag >= 0.03%.
LOOKBACK=3; HORIZON=5
REV='https://revx.revolut.com/api/1.0/public/tickers?'+urllib.parse.urlencode({'region':'EEA','symbols':','.join(PAIRS)})
COIN={p:'https://api.exchange.coinbase.com/products/'+p+'/ticker' for p in PAIRS}
URLS={REV,*COIN.values()}
def get(url):
    if url not in URLS:raise ValueError('public allowlist')
    start=time.monotonic()
    req=urllib.request.Request(url,headers={'Accept':'application/json','User-Agent':'anonymous-lead-lag-research/1'})
    with urllib.request.urlopen(req,timeout=8) as response:r=json.load(response)
    return r,round((time.monotonic()-start)*1000,2),int(time.time()*1000)
def quote(b,a):
    b=float(b);a=float(a)
    if not all(map(math.isfinite,(b,a))) or not 0<b<=a:raise ValueError('invalid bid/ask')
    return b,a,(b+a)/2
def snap(pool):
    f=pool.submit(get,REV);c={p:pool.submit(get,COIN[p]) for p in PAIRS}
    r,ms,t=f.result(); stamp=int(r['metadata']['timestamp'])
    if not -2000<=t-stamp<=4000 or ms>2500:raise ValueError('stale target quote')
    target={}
    for x in r['data']:
        p=x['symbol'].replace('/','-')
        if p in PAIRS and x['region']=='EEA':
            if p in target:raise ValueError('duplicate target')
            target[p]=quote(x['bid'],x['ask'])
    if set(target)!=set(PAIRS):raise ValueError('target universe incomplete')
    out={}
    for p in PAIRS:
        d,lat,ct=c[p].result()
        trade=int(datetime.fromisoformat(d['time'].replace('Z','+00:00')).timestamp()*1000)
        if not -2000<=ct-trade<=15000 or lat>2500 or abs(ct-t)>2000:raise ValueError('stale or unsynchronized reference')
        out[p]={'ref':quote(d['bid'],d['ask']),'target':target[p],'ref_request_ms':lat}
    return {'t':stamp,'observed':t,'target_request_ms':ms,'pairs':out}
def corr(a,b):
    if len(a)<3 or statistics.pstdev(a)==0 or statistics.pstdev(b)==0:return None
    return round(statistics.correlation(a,b),6)
def score(rows,p):
    data=[r['pairs'][p] for r in rows];n=len(data)
    stats={'aligned_1step_return_correlation':None,'reference_leads_1step_correlation':None,'target_leads_1step_correlation':None,
      'nonoverlapping_windows':0,'qualifying_windows':0,'positive_reference_shocks':0,'correct_upward_target_move':0,'hypothetical_paper_cycles':0,
      'fee_cases':{str(c):{'net_pct_compounded':0.,'positive_cycles':0,'mean_cycle_pct':None} for c in COSTS}}
    ref=[d['ref'][2] for d in data];tar=[d['target'][2] for d in data]
    rr=[math.log(b/a) for a,b in zip(ref,ref[1:])];tt=[math.log(b/a) for a,b in zip(tar,tar[1:])]
    stats['aligned_1step_return_correlation']=corr(rr,tt)
    stats['reference_leads_1step_correlation']=corr(rr[:-1],tt[1:])
    stats['target_leads_1step_correlation']=corr(tt[:-1],rr[1:])
    results={c:[] for c in COSTS}
    for i in range(LOOKBACK,n-HORIZON-1,LOOKBACK+HORIZON+1):
        # Fixed observation times, no overlap. Later entry and exit, not same tick.
        if any(not 0<rows[j+1]['t']-rows[j]['t']<=4000 for j in range(i-LOOKBACK,i+HORIZON+1)):continue
        stats['nonoverlapping_windows']+=1
        x=ref[i]/ref[i-LOOKBACK]-1;y=tar[i]/tar[i-LOOKBACK]-1
        if abs(x)<.0005 or abs(x-y)<.0003 or x*(x-y)<=0:continue
        stats['qualifying_windows']+=1
        if x<=0:continue
        stats['positive_reference_shocks']+=1
        entry=i+1;exit=i+HORIZON+1
        stats['correct_upward_target_move']+=tar[exit]>tar[entry]
        stats['hypothetical_paper_cycles']+=1
        for c in COSTS:
            results[c].append(data[exit]['target'][0]*(1-c)/(data[entry]['target'][1]*(1+c))-1)
    for c,rs in results.items():
        stats['fee_cases'][str(c)]={'net_pct_compounded':round(100*(math.prod(1+x for x in rs)-1),8),'positive_cycles':sum(x>0 for x in rs),'mean_cycle_pct':round(100*statistics.fmean(rs),8) if rs else None}
    return stats
def selftest():
    rows=[]
    for i in range(14):
        m=100*(1.001 if i>=3 else 1);a=100*(1.001 if i>=5 else 1)
        rows.append({'t':i*1000,'pairs':{'BTC-USD':{'ref':(m-.001,m+.001,m),'target':(a-.001,a+.001,a)}}})
    x=score(rows,'BTC-USD')
    assert x['hypothetical_paper_cycles']==1 and x['fee_cases']['0.0']['positive_cycles']==1 and x['fee_cases']['0.0009']['positive_cycles']==0,x
    print('Selftest passed',flush=True)
def main():
    selftest();rows=[];err=[]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i in range(SAMPLES):
            start=time.monotonic()
            try:
                r=snap(pool)
                if rows and r['t']<=rows[-1]['t']:raise ValueError('nonprogressing source time')
                rows.append(r)
            except (OSError,ValueError,KeyError,TypeError) as e:err.append(str(e)[:140])
            if (i+1)%18==0:print('Valid',len(rows),'of',i+1,flush=True)
            if i+1<SAMPLES:time.sleep(max(0,1.25-(time.monotonic()-start)))
    if len(rows)<50:raise RuntimeError('insufficient synchronized observations: '+str(err[:3]))
    r={'paper_only':True,'real_orders':0,'valid_snapshots':len(rows),'requested':SAMPLES,'errors':err,'duration_seconds':(rows[-1]['t']-rows[0]['t'])/1000,
       'start_utc':datetime.fromtimestamp(rows[0]['t']/1000,timezone.utc).isoformat(),
       'median_target_request_ms':statistics.median(x['target_request_ms'] for x in rows),
       'results':{p:score(rows,p) for p in PAIRS},'sha256':hashlib.sha256(json.dumps(rows,sort_keys=True,separators=(',',':')).encode()).hexdigest(),
       'limits':'Same currency public reference vs target quotes, no execution/depth information. Public ticker timestamp and last-trade timestamp are imperfect synchronization proxies. Top-of-book paper entries use later sample, fees modeled, fixed short sample and rule, correlation not causation or profit.'}
    print('PUBLIC_LEADLAG_RESULT='+json.dumps(r,separators=(',',':'),sort_keys=True),flush=True)
if __name__=='__main__':main()
