"""Fixed historical PAPER-only mean-reversion hypothesis. No account/auth/order code.
Use only public EEA hourly bars. Latest observed spread is a historical proxy,
not evidence of historical execution or future profit. No short/borrow/leverage."""
import argparse, datetime as dt, hashlib, json, math, statistics, time
import urllib.request, urllib.parse, urllib.error
from decimal import Decimal, ROUND_FLOOR
from pathlib import Path
H=3600000; BLOCK=336*H; WARM=48
END=int(dt.datetime(2026,12,3,9,tzinfo=dt.timezone.utc).timestamp()*1000)
START=END-2*BLOCK; PAIRS=('PEPE/EUR','MON/USD','RARE/USD','BTC/EUR','ETH/EUR','SOL/EUR')
FEE=.0009; CAPITAL=10.; STRESS=.001
def utc(t): return dt.datetime.fromtimestamp(t/1000,dt.timezone.utc).isoformat()
def fetch(pair,a,b,interval=60):
    if pair not in PAIRS: raise ValueError('excluded pair')
    url='https://revx.revolut.com/api/1.0/public/candles/'+pair.replace('/','-')+'?'+urllib.parse.urlencode(dict(interval=interval,since=a,until=b-1,region='EEA'))
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'YARVIS-PAPER-mean-reversion/1','Accept':'application/json'}),timeout=15) as r: d=json.load(r)
            time.sleep(1.1)
            if d['metadata']['region']!='EEA' or int(d['metadata']['timestamp'])<b: raise ValueError('bad region or incomplete period')
            return d['data']
        except urllib.error.HTTPError as e:
            if e.code!=429 or attempt==2: raise
            time.sleep(3)
def add(rows,x,a,b,interval=H):
    t=int(x['start'])
    if not a<=t<b:return
    o,h,l,c,v=map(float,(x['open'],x['high'],x['low'],x['close'],x['volume']))
    if t%interval or not all(map(math.isfinite,(o,h,l,c,v))) or not 0<l<=min(o,c)<=max(o,c)<=h or v<0: raise ValueError('invalid bar')
    bar=(t,o,h,l,c,v)
    if t in rows and rows[t]!=bar: raise ValueError('conflicting bar')
    rows[t]=bar
def candles(pair):
    a=START-WARM*H; rows={}
    # Endpoint has previously returned ~744 hours at once; split into <=400.
    for t in range(a,END,400*H):
        b=min(t+400*H,END)
        for x in fetch(pair,t,b):add(rows,x,t,b)
    missing=[t for t in range(a,END,H) if t not in rows]; recovered=[]
    if len(missing)<=8:
        for t in missing:
            for x in fetch(pair,t-H,t+2*H): add(rows,x,t,t+H)
            if t in rows: recovered.append((utc(t),'refetch'));continue
            sub={}
            for x in fetch(pair,t,t+H,15):add(sub,x,t,t+H,H//4)
            if set(sub)==set(range(t,t+H,H//4)):
                q=[sub[t+j*H//4] for j in range(4)]
                rows[t]=(t,q[0][1],max(v[2] for v in q),min(v[3] for v in q),q[-1][4],sum(v[5] for v in q))
                recovered.append((utc(t),'4 source 15m bars'))
    return rows,recovered
def signal(cl):
    if len(cl)!=WARM:raise ValueError('bad warmup')
    m=statistics.mean(cl); sd=statistics.pstdev(cl)
    z=(cl[-1]-m)/sd if sd else 0.
    flat=abs(statistics.mean(cl[-24:])/statistics.mean(cl[:24])-1)<=.01
    return z,flat
def fills(price,spread,stress):
    return price*(1+spread)*(1+stress)*(1+FEE),price*(1-spread)*(1-stress)*(1-FEE)
def floorqty(n,step):
    s=Decimal(str(step)); return float((Decimal(str(n))/s).to_integral_value(rounding=ROUND_FLOOR)*s)
def simulate(rows,a,b,s,stress):
    needed=list(range(a-WARM*H,b,H)); missing=[utc(t) for t in needed if t not in rows]
    if missing:return {'status':'INCOMPLETE','missing_hours':len(missing),'first_missing':missing[:3]}
    bid,ask=float(s['bids'][0][0]),float(s['asks'][0][0]); spread=(ask-bid)/(ask+bid)
    step=float(s['step']); minqty=float(s['min_qty']); maxqty=float(s['max_qty']); minquote=float(s['min_quote'])
    cash=CAPITAL; qty=0.; peak=CAPITAL; dd=0.; gross=0.; trades=0; entered=0; entry_ref=0.; pnl=[]; reason={}; blocked=0
    def exit_at(price,why):
        nonlocal cash,qty,gross,trades
        proceeds=qty*fills(price,spread,stress)[1]; cash+=proceeds
        gross+=qty*(price-entry_ref); pnl.append(proceeds-cost); qty=0.; trades+=1
        reason[why]=reason.get(why,0)+1
    for t in range(a,b,H):
        _,o,hi,lo,c,v=rows[t]; cl=[rows[k][4] for k in range(t-WARM*H,t,H)]; z,flat=signal(cl)
        if qty:
            why='mean' if z>=0 else 'time' if t-entered>=24*H else 'stop_signal' if cl[-1]<=.98*entry_ref else ''
            if why:exit_at(o,why)
        elif z<=-2 and flat:
            buy,_=fills(o,spread,stress); q=floorqty(min(cash/buy,maxqty),step)
            if q>=minqty and q*o>=minquote and q*buy<=cash+1e-9:
                qty=q; cost=q*buy;cash-=cost; entered=t;entry_ref=o
            else: blocked+=1
        eq=cash+qty*fills(c,spread,stress)[1]
        peak=max(peak,eq);dd=max(dd,1-eq/peak)
    if qty:exit_at(rows[b-H][4],'period_end')
    buy=fills(rows[a][1],spread,stress)[0]; q=floorqty(min(CAPITAL/buy,maxqty),step)
    hold=CAPITAL-q*buy+q*fills(rows[b-H][4],spread,stress)[1]
    return {'status':'COMPLETE','net_pct':round(100*(cash/CAPITAL-1),6),'gross_reference_pct':round(100*gross/CAPITAL,6),'round_trips':trades,'winner_count':sum(p>0 for p in pnl),'max_close_drawdown_pct':round(100*dd,6),'hold_net_pct':round(100*(hold/CAPITAL-1),6),'cash_pct':0,'exit_reasons':reason,'blocked_entries':blocked}
def selftest():
    assert signal([1.]*48)==(0.,True)
    z,flat=signal([1.]*47+[.95]);assert z<-2 and flat
    buy,sell=fills(1,.001,0);assert buy>1>sell and fills(1,.001,.001)[1]<sell
    assert floorqty(1009,10)==1000 and floorqty(0.0059,.001)==.005
    s={'bids':[['.999','10000']],'asks':[['1.001','10000']],'step':'0.001','min_qty':'0.001','max_qty':'1000','min_quote':'.1'}
    a=START;b=a+4*H; rows={t:(t,1,1,1,1,1) for t in range(a-WARM*H,b,H)}
    assert simulate(rows,a,b,s,0)['net_pct']==0
    del rows[a]; assert simulate(rows,a,b,s,0)['status']=='INCOMPLETE'
    rows[a]=(a,1,1,1,1,1);rows[a-H]=(a-H,1,1,.95,.95,1)
    x=simulate(rows,a,b,s,0);assert x['round_trips']==1 and x['net_pct']<0
    print('7 assertions passed: closed signal, cost, stress, lot rounding, cash, missing data, delayed fill')
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--self-test',action='store_true');ap.add_argument('--book');ap.add_argument('--out');a=ap.parse_args()
    if a.self_test:selftest();return
    if not a.book or not a.out:ap.error('book/out required')
    raw=Path(a.book).read_bytes();book=json.loads(raw);snap={s['symbol']:s for s in book['samples']}
    out={'paper_only':True,'version':'fixed-mean-reversion-v1','spec':{'prior_closed_hours':48,'entry_z':-2,'range_limit':.01,'exit_z':0,'holding_limit_hours':24,'previous_close_stop_signal_pct':-2,'fee_per_side':FEE,'stress_extra_per_side':STRESS,'capital_quote_units':CAPITAL,'periods':[[utc(t),utc(t+BLOCK)] for t in (START,START+BLOCK)]},'book_sha256':hashlib.sha256(raw).hexdigest(),'limitations':['Static observed current spread proxy; historical spreads/depth unknown','No guaranteed fills; stop is next-open signal not guaranteed stop','No FX aggregation; paper only; no short/leverage','Historical test cannot establish future profitability'],'results':{}}
    for p in PAIRS:
        try:
            s=snap[p];rows,recovered=candles(p)
            r=[{'start':utc(t),'end':utc(t+BLOCK),'base':simulate(rows,t,t+BLOCK,s,0),'stress':simulate(rows,t,t+BLOCK,s,STRESS)} for t in (START,START+BLOCK)]
            complete=all(m['status']=='COMPLETE' for x in r for m in (x['base'],x['stress']))
            good=complete and all(m['round_trips']>0 and m['net_pct']>0 for x in r for m in (x['base'],x['stress']))
            out['results'][p]={'status':'HISTORY_ONLY_CANDIDATE' if good else 'REJECT_HISTORICAL' if complete else 'INCOMPLETE_BLOCKED','bars':len(rows),'bars_sha256':hashlib.sha256(json.dumps(sorted(rows.values())).encode()).hexdigest(),'recovered':recovered,'blocks':r}
        except Exception as ex:out['results'][p]={'status':'INCOMPLETE_BLOCKED','error':str(ex)}
        Path(a.out).write_text(json.dumps(out,indent=2)+'\n')
        print(p,json.dumps(out['results'][p]),flush=True)
if __name__=='__main__':main()
