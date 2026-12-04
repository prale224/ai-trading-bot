"""Anonymous educational observation of public spot quotes, no order or account methods.
Compare 3- and 4-leg closed conversion cycles. Freeze market graph on first sample.
No live signals: output aggregate statistics only. Not executable or trade recommendations.
"""
import json, math, time, argparse, hashlib, statistics
import urllib.request, urllib.error
from datetime import datetime,timezone
ROOT='https://revx.revolut.com/api/1.0/public/'
PATHS={'configuration/pairs?region=EEA','tickers?region=EEA'}
SAMPLES=45
COSTS=(0.,.0009,.0019)
def get(path):
    assert path in PATHS
    for attempt in range(3):
        try:
            t=time.monotonic()
            with urllib.request.urlopen(urllib.request.Request(ROOT+path,headers={'Accept':'application/json','User-Agent':'public-cycle-research/1'}),timeout=15) as f:
                d=json.load(f)
            return d,round(1000*(time.monotonic()-t),2)
        except urllib.error.HTTPError as e:
            if e.code!=429 or attempt==2:raise
            time.sleep(max(1.2,min(20,float(e.headers.get('Retry-After','3000'))/1000)))
def edges(config,payload):
    meta=payload['metadata']; t=int(meta['timestamp'])
    if meta.get('region','EEA')!='EEA' or not -2000<=time.time()*1000-t<=15000:
        raise ValueError('stale or mismatched public snapshot')
    table={}; skipped=0; excluded=0; pairs=0
    for x in payload['data']:
        try:
            sym=x['symbol'];a,b=sym.split('/')
            if 'XRP' in (a,b):excluded+=1;continue
            c=config[sym]
            if c['status']!='active' or c['base']!=a or c['quote']!=b or x['region']!='EEA' or a==b:continue
            bid,ask=float(x['bid']),float(x['ask'])
            if not all(map(math.isfinite,(bid,ask))) or not 0<bid<=ask:raise ValueError()
            if (a,b) in table or (b,a) in table:raise ValueError('duplicate market')
            table[a,b]=bid;table[b,a]=1/ask; pairs+=1
        except (KeyError,TypeError,ValueError):skipped+=1
    return t,table,pairs,skipped,excluded

def cycles(graph,length):
    adj={}
    for a,b in graph:adj.setdefault(a,set()).add(b)
    ans=[]
    for root in sorted(adj):
        def dfs(path):
            if len(path)==length:
                if root in adj.get(path[-1],set()):
                    ans.append(tuple(zip(path,path[1:]+[root])))
                return
            for nxt in sorted(adj.get(path[-1],set())):
                # Canonical rotation, count both directions.
                if nxt>root and nxt not in path:dfs(path+[nxt])
        dfs([root])
    return ans

def gross(g,c):return math.prod(g[e] for e in c)
def net(mult,k,c):return mult*(1-c)**k-1
def summary(samples,paths):
    output={}
    for length,cs in paths.items():
        per={str(f):{'observations':0,'positive_same_snapshot':0,'snapshots_with_positive':0,'best_same_snapshot_pct':None,
            'delayed_eligible':0,'delayed_evaluated':0,'delayed_positive':0,'best_delayed_pct':None} for f in COSTS}
        for i,(_,g) in enumerate(samples):
            valid=[(c,gross(g,c)) for c in cs if all(e in g for e in c)]
            for f in COSTS:
                k=per[str(f)];k['observations']+=len(valid); positives=[]
                for c,m in valid:
                    n=100*net(m,length,f)
                    if k['best_same_snapshot_pct'] is None or n>k['best_same_snapshot_pct']:k['best_same_snapshot_pct']=n
                    if n>1e-8:positives.append(c)
                k['positive_same_snapshot']+=len(positives);k['snapshots_with_positive']+=bool(positives)
                if i+length>=len(samples):continue
                k['delayed_eligible']+=len(positives)
                for c in positives:
                    # First hypothetical execution at next sample, then one leg on each later sample.
                    # Require a valid quote and successive timestamps (not stale or gaps).
                    part=samples[i+1:i+length+1]
                    if any(b[0]-a[0]>5000 or b[0]<=a[0] for a,b in zip(samples[i:i+length],part)):continue
                    if any(e not in x[1] for e,x in zip(c,part)):continue
                    value=100*net(math.prod(x[1][e] for e,x in zip(c,part)),length,f)
                    k['delayed_evaluated']+=1;k['delayed_positive']+=value>1e-8
                    if k['best_delayed_pct'] is None or value>k['best_delayed_pct']:k['best_delayed_pct']=value
        for v in per.values():
            for key in ('best_same_snapshot_pct','best_delayed_pct'):
                if v[key] is not None:v[key]=round(v[key],8)
        output[str(length)]={'distinct_directed_cycles':len(cs),'fee_cases':per}
    return output

def selftest():
    g={('A','B'):2,('B','A'):.49,('B','C'):2,('C','B'):.49,('C','A'):.26,('A','C'):3.8}
    c=cycles(g,3);assert len(c)==2 and len(cycles(g,4))==0
    assert max(gross(g,x) for x in c)==1.04
    x=summary([(i*1000,g) for i in range(5)],{3:c})['3']['fee_cases']['0.0009']
    assert x['positive_same_snapshot']==5 and x['delayed_evaluated']==2 and x['delayed_positive']==2,x
    assert net(1,3,.0009)<0
    print('Tests passed: conversion orientation, duplicate rotations, fees, next-snapshot execution',flush=True)

def run():
    cfg,_=get('configuration/pairs?region=EEA');time.sleep(1.2)
    rows=[]; lat=[]; pair_counts=[]; invalid=[]; excluded=[]; errors=[]; hashes=[]
    paths=None
    for n in range(SAMPLES):
        try:
            raw,ms=get('tickers?region=EEA')
            t,g,p,b,x=edges(cfg,raw)
            if rows and t<=rows[-1][0]:raise ValueError('nonprogressing snapshot time')
            if not g:raise ValueError('no valid market data')
            if paths is None:paths={k:cycles(g,k) for k in (3,4)}
            rows.append((t,g));lat.append(ms);pair_counts.append(p);invalid.append(b);excluded.append(x)
            hashes.append(hashlib.sha256(json.dumps(raw,sort_keys=True,separators=(',',':')).encode()).hexdigest())
        except (ValueError,OSError,KeyError,TypeError) as e:errors.append(str(e)[:140])
        if (n+1)%15==0:print('Collected',len(rows),'valid snapshots of',n+1,flush=True)
        if n+1<SAMPLES:time.sleep(1.2)
    if not rows:raise RuntimeError('No valid market observations: '+str(errors[:3]))
    result={'paper_only':True,'real_orders':0,'source':'Anonymous Revolut X public EEA tickers and active pair configuration',
      'snapshots_requested':SAMPLES,'snapshots_valid':len(rows),'errors':errors,'seconds_observed':(rows[-1][0]-rows[0][0])/1000,
      'first_utc':datetime.fromtimestamp(rows[0][0]/1000,timezone.utc).isoformat(),'last_utc':datetime.fromtimestamp(rows[-1][0]/1000,timezone.utc).isoformat(),
      'median_request_ms':statistics.median(lat),'min_active_pairs':min(pair_counts),'max_active_pairs':max(pair_counts),
      'max_invalid_quotes':max(invalid),'min_xrp_excluded':min(excluded),'snapshot_hashes':hashes,
      'figures':summary(rows,paths),
      'limits':'Public quote snapshot, not depth or fills. Frozen graph; XRP excluded. Immediate cycle assumes each bid/ask is available. Delayed test uses later observed snapshots, one leg per sampling interval, imperfect proxy. Cost 0 optimistic bound, 0.09% taker assumption, 0.19% stress each leg. Sample is brief and not proof of future profit or trade compatibility.'}
    print('CYCLE_STUDY_RESULT='+json.dumps(result,separators=(',',':'),sort_keys=True),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--selftest',action='store_true');a=p.parse_args()
    if a.selftest:selftest()
    else:run()
