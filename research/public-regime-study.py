"""Public historical educational minute regime study, no real orders or recommendations.
Dates and discrete categories frozen before data retrieval. No personal account.
"""
from pathlib import Path
import importlib.util, datetime as dt, math, statistics, json, hashlib
s=importlib.util.spec_from_file_location('minute',Path(__file__).with_name('public-minute-study.py'))
m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
M=m.M;DAY=m.DAY
m.END=int(dt.datetime(2026,11,29,tzinfo=dt.timezone.utc).timestamp()*1000)
m.START=m.END-5*DAY;m.TRAIN_END=m.START+3*DAY
PAIRS=m.PAIRS
TRAIN_MIN=25;COSTS=m.COSTS

def feature(d,t):
    # All 21 bars are known one full minute before theoretical entry.
    ts=[t-j*M for j in range(22,1,-1)]
    if any(u not in d for u in ts):return None
    r=[d[u] for u in ts]
    closes=[x[3] for x in r];rt=[math.log(b/a) for a,b in zip(closes,closes[1:])]
    vol=max(statistics.pstdev(rt),1e-7)
    shock=sum(rt[-3:])/(vol*math.sqrt(3))
    v=[x[4] for x in r]
    volume_ratio=(statistics.fmean(v[-5:])+1e-12)/(statistics.fmean(v[:-5])+1e-12)
    return vol,shock,volume_ratio

def samples(d,a,b):
    rows=[];missing=0
    for t in range(a,b-M,M):
        f=feature(d,t)
        if f is None or t not in d or t+M not in d:missing+=1;continue
        y=d[t+M][0]/d[t][0]-1
        v=d[t][4]>0 and d[t+M][4]>0
        rows.append((t,f,y,v))
    return rows,missing

def threshold(rows):
    vs=sorted(f[0] for _,f,y,v in rows)
    if not vs:raise ValueError('no train')
    return vs[len(vs)//2],vs[int(.8*len(vs))]

def group(f,levels):
    vol,z,vr=f
    regime=0 if vol<levels[0] else 1 if vol<levels[1] else 2
    move=0 if z< -1.5 else 1 if z< -.5 else 2 if z<.5 else 3 if z<1.5 else 4
    return regime,move,int(vr>=1.5)

def net(y,c):return m.net(y,c)
def qualify(a,b,levels,c):
    # Two independent chronological train halves must favor the same group;
    # reject low counts and require one-sided lower confidence heuristic > 0.
    def gather(rows):
        out={}
        for _,f,y,v in rows:
            if v:out.setdefault(group(f,levels),[]).append(net(y,c))
        return out
    x=gather(a);y=gather(b);valid=set();largest=None
    for k,rs in x.items():
        qs=y.get(k,[])
        if min(len(rs),len(qs))<TRAIN_MIN:continue
        lower=lambda v:statistics.fmean(v)-1.645*statistics.stdev(v)/math.sqrt(len(v))
        bound=min(lower(rs),lower(qs))
        largest=bound if largest is None else max(largest,bound)
        if bound>0:valid.add(k)
    return valid,largest

def evaluate(rows,levels,c,chosen):
    cand=[(y,v) for _,f,y,v in rows if group(f,levels) in chosen]
    evals=[net(y,c) for y,v in cand if v]
    return {'valid_windows':len(rows),'both_volume_windows':sum(v for _,f,y,v in rows),
      'selected_historical_windows':len(cand),'unpriced_candidates':sum(not v for y,v in cand),'evaluated_cycles':len(evals),
      'positive_cycles':sum(x>0 for x in evals),'net_pct_compounded_if_complete':round(100*(math.prod(1+x for x in evals)-1),8) if len(evals)==len(cand) else None,
      'mean_net_pct_evaluable':round(100*statistics.fmean(evals),8) if evals else None}

def selftest():
    a=[(i,(.01,2.,2.),.005,True) for i in range(30)]
    b=[(i+30,(.01,2.,2.),.005,True) for i in range(30)]
    lev=(.005,.008);ch,_=qualify(a,b,lev,.0009)
    assert group(a[0][1],lev) in ch
    assert not qualify(a,[(i,f,-y,v) for i,f,y,v in b],lev,.0009)[0]
    assert evaluate([(0,a[0][1],.005,False)],lev,.0009,ch)['net_pct_compounded_if_complete'] is None
    print('3 regime tests passed',flush=True)
def run():
    selftest()
    r={'paper_only':True,'real_orders':0,'start_utc':m.utc(m.START),'train_end_utc':m.utc(m.TRAIN_END),'end_utc':m.utc(m.END),'holding_seconds':60,
      'cost_per_side':COSTS,'minimum_train_per_half':TRAIN_MIN,'instruments':{},
      'limits':'Historical open prices, not actionable quotes; positive trade volume necessary not sufficient. One-minute decision buffer. Separate fixed train halves, volatility bins fixed from first train half, directional/volume groups fixed. Confidence bound is a heuristic under dependence; no multiple-testing corrected inference. No user account or real orders.'}
    for p in PAIRS:
        try:
            d=m.bars(p);a,ma=samples(d,m.START,m.START+3*DAY//2);b,mb=samples(d,m.START+3*DAY//2,m.TRAIN_END)
            if min(len(a),len(b))<1500:raise ValueError('training missing')
            levels=threshold(a);test=[samples(d,t,t+DAY) for t in (m.TRAIN_END,m.TRAIN_END+DAY)]
            if any(len(x)<1200 for x,_ in test):raise ValueError('holdout coverage')
            cases={}
            for c in COSTS:
                ch,lb=qualify(a,b,levels,c)
                cases[str(c)]={'qualifying_train_groups':len(ch),'highest_training_lower_bound_pct':round(lb*100,8) if lb is not None else None,
                  'holdouts':[{'start_utc':m.utc(t),'missing_windows':mi,**evaluate(x,levels,c,ch)} for t,(x,mi) in zip((m.TRAIN_END,m.TRAIN_END+DAY),test)]}
            r['instruments'][p]={'status':'HISTORICAL_EVALUATED','bars':len(d),'training_windows':[len(a),len(b)],'fee_cases':cases,
              'sha256':hashlib.sha256(json.dumps(d,sort_keys=True,separators=(',',':')).encode()).hexdigest()}
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError,OSError) as e:r['instruments'][p]={'status':'DATA_UNAVAILABLE','reason':type(e).__name__+': '+str(e)[:180]}
        print(p,r['instruments'][p]['status'],flush=True)
    print('PUBLIC_REGIME_RESULT='+json.dumps(r,sort_keys=True,separators=(',',':')),flush=True)
if __name__=='__main__':run()
