"""Historical educational one-minute forecasting study, public GET only.
No personal holdings, order interface, live predictions or instructions."""
import math, json, statistics, hashlib, time, urllib.request, urllib.error, urllib.parse, argparse
from datetime import datetime,timezone
M=60000;DAY=1440*M
END=int(datetime(2026,12,4,tzinfo=timezone.utc).timestamp()*1000)
START=END-5*DAY; TRAIN_END=START+3*DAY
PAIRS=('BTC-USD','ETH-USD')
COSTS=(.0009,.0014,.0019)
MIN_TRAIN=1000
def utc(t):return datetime.fromtimestamp(t/1000,timezone.utc).isoformat()
def num(x):
    x=float(x)
    if not math.isfinite(x):raise ValueError('nonfinite')
    return x
def fetch(pair,a,b):
    if pair not in PAIRS:raise ValueError('public allowlist')
    url='https://revx.revolut.com/api/1.0/public/candles/'+pair+'?'+urllib.parse.urlencode({'interval':1,'since':a,'until':b-1,'region':'EEA'})
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'public-minute-study/1','Accept':'application/json'}),timeout=12) as f:r=json.load(f)
            time.sleep(1.15)
            if r['metadata']['region']!='EEA' or int(r['metadata']['timestamp'])<b:raise ValueError('invalid region or completion')
            return r['data']
        except urllib.error.HTTPError as e:
            if e.code!=429 or i==2:raise
            time.sleep(max(1.2,min(15,float(e.headers.get('Retry-After','3000'))/1000)))
def bars(pair):
    d={}
    for a in range(START,END,300*M):
        b=min(a+300*M,END)
        for x in fetch(pair,a,b):
            t=int(x['start'])
            if not a<=t<b:continue
            o,h,l,c,v=(num(x[k]) for k in ('open','high','low','close','volume'))
            if t%M or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:raise ValueError('invalid candle')
            row=(o,h,l,c,v)
            if t in d and row!=d[t]:raise ValueError('duplicate conflict')
            d[t]=row
    return d
def features(d,t):
    # Last used candle starts t-2m, closes t-1m. One full minute elapses
    # between feature availability and theoretical opening of one-minute hold.
    ts=[t-j*M for j in range(7,1,-1)]
    if any(u not in d for u in ts):return None
    r=[d[u] for u in ts];cl=[x[3] for x in r]
    v=[x[4] for x in r]
    return [math.log(cl[-1]/cl[-2]),math.log(cl[-1]/cl[-4]),math.log(cl[-1]/cl[0]),
       math.log(r[-1][1]/r[-1][2]),math.log((v[-1]+1e-12)/(statistics.fmean(v)+1e-12)),
       sum(x>0 for x in v)/len(v)]
def examples(d,a,b):
    rows=[];missing=0;no_trade=0
    for t in range(a,b-M,M):
        f=features(d,t)
        if f is None or t not in d or t+M not in d:missing+=1;continue
        y=d[t+M][0]/d[t][0]-1
        # Do not silently equate a mid-price synthetic candle to a tradable opening.
        vol=d[t][4]>0 and d[t+M][4]>0
        no_trade+=not vol
        rows.append((t,f,y,vol))
    return rows,missing,no_trade
def solve(A,b):
    m=[list(row)+[v] for row,v in zip(A,b)];n=len(m)
    for i in range(n):
        p=max(range(i,n),key=lambda j:abs(m[j][i]));m[i],m[p]=m[p],m[i]
        div=m[i][i]
        if abs(div)<1e-15:raise ValueError('singular ridge')
        m[i]=[x/div for x in m[i]]
        for j in range(n):
            if i==j:continue
            k=m[j][i];m[j]=[x-k*y for x,y in zip(m[j],m[i])]
    return [row[-1] for row in m]
def fit(rows):
    # Historical training only; fixed ridge penalty 1%, no hyperparameter search.
    xs=[f for _,f,y,v in rows];ys=[y for _,f,y,v in rows];n=len(xs)
    if n<MIN_TRAIN:raise ValueError('insufficient training windows')
    means=list(map(statistics.fmean,zip(*xs)))
    scales=[max(statistics.pstdev(c),1e-10) for c in zip(*xs)]
    z=[[1.]+[(x-m)/s for x,m,s in zip(f,means,scales)] for f in xs]
    p=len(z[0]);A=[[sum(row[i]*row[j] for row in z)/n+(.01 if i==j and i else 0) for j in range(p)] for i in range(p)]
    b=[sum(row[i]*y for row,y in zip(z,ys))/n for i in range(p)]
    co=solve(A,b)
    return lambda f:sum(x*y for x,y in zip(co,[1.]+[(x-m)/s for x,m,s in zip(f,means,scales)]))
def net(y,c):return (1+y)*(1-c)/(1+c)-1
def assess(rows,predict):
    forecasts=[(predict(f),y,v) for _,f,y,v in rows]
    r={'valid_windows':len(rows),'positive_volume_both_ends':sum(v for p,y,v in forecasts),'max_forecast_gross_pct':round(100*max((p for p,y,v in forecasts),default=0),8),'fee_cases':{}}
    for c in COSTS:
        candidates=[(p,y,v) for p,y,v in forecasts if net(p,c)>0]
        valid=[net(y,c) for p,y,v in candidates if v]
        # Report incomplete candidates separately; no optimistic substitution for missing volume.
        r['fee_cases'][str(c)]={'predicted_profitable_minutes':len(candidates),'unpriced_candidates_due_to_zero_volume':sum(not v for p,y,v in candidates),
          'evaluated_virtual_cycles':len(valid),'winning_virtual_cycles':sum(x>0 for x in valid),
          'net_pct_compounded_if_all_evaluable':round(100*(math.prod(1+x for x in valid)-1),8) if len(valid)==len(candidates) else None,
          'ex_post_profitable_eligible_minutes':sum(v and net(y,c)>0 for p,y,v in forecasts),
          'mean_actual_net_pct_evaluable_candidates':round(100*statistics.fmean(valid),8) if valid else None}
    return r
def selftest():
    assert net(0,.0009)<0 and net(.003,.0009)>0
    assert solve([[2.,0.],[0.,3.]],[4.,9.])==[2.,3.]
    d={j*M:(100.,101.,99.,100.,1.) for j in range(12)}
    assert features(d,7*M)==features({**d,7*M:(1000.,1000.,1000.,1000.,1.)},7*M)
    r=assess([(0,[0],.003,True),(M,[0],.003,False)],lambda f:.004)
    assert r['fee_cases']['0.0009']['net_pct_compounded_if_all_evaluable'] is None
    print('4 selftests passed',flush=True)
def run():
    selftest()
    result={'paper_only':True,'real_orders':0,'start_utc':utc(START),'train_end_utc':utc(TRAIN_END),'end_utc':utc(END),
      'holding_seconds':60,'cost_per_side':COSTS,'instrument_results':{},
      'limitations':'Historical OHLCV proxies, not live quotes or fills. One-minute delay after feature availability; one-minute open-to-open hold. Model locked before fetching. Positive volume is necessary but not sufficient for fill; no zero fill/imputation. Two fixed time holdouts, no user-specific candidate or predictions. No guarantees.'}
    for pair in PAIRS:
        try:
            d=bars(pair)
            train,mi,nv=examples(d,START,TRAIN_END)
            f=fit(train)
            blocks=[]
            for a in (TRAIN_END,TRAIN_END+DAY):
                r,m,z=examples(d,a,a+DAY)
                if len(r)<.8*1439:raise ValueError('insufficient holdout coverage')
                blocks.append({'start_utc':utc(a),'missing_windows':m,'zero_volume_windows':z,**assess(r,f)})
            result['instrument_results'][pair]={'status':'HISTORICAL_EVALUATED','bars':len(d),'train_windows':len(train),'train_missing':mi,
              'train_zero_volume':nv,'sha256':hashlib.sha256(json.dumps(d,sort_keys=True,separators=(',',':')).encode()).hexdigest(),'holdouts':blocks}
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError,OSError) as e:
            result['instrument_results'][pair]={'status':'DATA_UNAVAILABLE','reason':type(e).__name__+': '+str(e)[:180]}
        print(pair,result['instrument_results'][pair]['status'],flush=True)
    print('PUBLIC_MINUTE_RESULT='+json.dumps(result,sort_keys=True,separators=(',',':')),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--selftest',action='store_true');a=p.parse_args()
    if a.selftest:selftest()
    else:run()
