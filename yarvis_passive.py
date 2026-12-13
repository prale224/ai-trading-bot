"""Research only. Run after yarvis_range5.py fetch. No credentials or order API.
Three equal cash sleeves, no borrowing. Flat at UTC day boundaries.
Passive fills are scenarios, not measured queue positions or actual executions.
"""
import json,sys,subprocess
from pathlib import Path
from math import floor, ceil, isfinite, prod
from yarvis_range5 import load, END, DAY, STEP, SYMS

STEPS = {'BTC':(.01,1e-8),'ETH':(.01,1e-8),'SOL':(.001,1e-6)}
MODES = ('tight','wide','flow')
COST = .0019  # forced exit: 9 bp taker plus assumed 10 bp friction


def check(bar):
    o,h,l,c,v = bar
    if not (all(map(isfinite,bar)) and 0<l<=min(o,c)<=max(o,c)<=h and v>=0):
        raise ValueError('bad OHLCV')


def sleeve(bars,symbol,mode,through,flow,start,cash,hold=12):
    tick,lot=STEPS[symbol]
    initial=cash
    qty=0
    age=buys=sells=forced=halt=stops=0
    width=.002 if mode=='tight' else .004
    for i in range(288):
        t=start+i*STEP
        o,h,l,c,v=bars[t]
        prev=bars[t-STEP][3] if i else None
        if qty:
            age+=1
            ask=ceil(entry*(1+2*width)/tick)*tick
            stop=entry*.985
            # Adverse path first. A stop on entry candle is handled below.
            if v and l<=stop:
                cash+=qty*min(o,stop)*(1-COST)
                qty=0
                forced+=1
                stops+=1
            elif v and h>=ask*(1+through) and v>=qty*10:
                cash+=qty*ask
                qty=0
                sells+=1
            elif v and (age>=hold or i>=285):
                cash+=qty*c*(1-COST)
                qty=0
                forced+=1
        elif i and i<285 and bars[t-STEP][4]>0 and v:
            # Only completed Binance hours, delayed a further five minutes.
            hour=(t-STEP)//3600000*3600000-3600000
            if mode=='flow' and flow.get(hour,0)<.5:
                continue
            bid=floor(prev*(1-width)/tick)*tick
            size=floor(cash*.5/bid/lot)*lot if bid>0 else 0
            if o>bid and size*bid>=.1 and v>=10*size and l<=bid*(1-through):
                entry=bid
                qty=size
                cash-=qty*entry
                age=0
                buys+=1
                if l<=entry*.985:
                    cash+=qty*min(o,entry*.985)*(1-COST)
                    qty=0
                    forced+=1
                    stops+=1
        if cash < -1e-8 or qty<0:
            raise ValueError('negative balance')
        if not qty and cash<=initial*.98:
            halt=1
            break
    if qty:
        raise ValueError('no volume for final exit')
    return cash,buys,sells,forced,halt,stops


def choose(history):
    if min(map(len,history.values()))<7:
        return None
    scores={m:prod(h[-7:]) for m,h in history.items()}
    best=max(scores,key=scores.get)
    return best if scores[best]>1 else None


def run(data,flows,through,hold=12):
    history={m:[] for m in MODES}
    money={m:50. for m in (*MODES,'rotate')}
    peak=money.copy()
    dd=dict.fromkeys(money,0.)
    counts={m:[0]*5 for m in money}
    active=dict.fromkeys(money,0)
    for d in range(28):
        t=END-(28-d)*DAY
        choice=choose(history)
        for m in money:
            rule=choice if m=='rotate' else m
            if rule is None:
                continue
            active[m]+=1
            before=money[m]
            results=[sleeve(data[s],s,rule,through,flows[s],t,before/3,hold) for s in SYMS]
            money[m]=sum(r[0] for r in results)
            counts[m]=[n+sum(r[i+1] for r in results) for i,n in enumerate(counts[m])]
            peak[m]=max(peak[m],money[m])
            dd[m]=max(dd[m],1-money[m]/peak[m])
            if m in history:
                history[m].append(money[m]/before)
        if d in (13,27):
            for m in money:
                print(hold,through,d+1,m,round(money[m],3),round(dd[m]*100,2),active[m],counts[m])


if __name__=='__main__':
    if 'fetch' in sys.argv:
        Path('flow').mkdir(exist_ok=True)
        subprocess.run(['curl','-fsS','--rate','2/s','https://data-api.binance.vision/api/v3/klines?symbol={BTC,ETH,SOL}USDT&interval=1h&limit=1000&endTime='+str(END-1),'-o','flow/#1'],check=True)
    data={s:load('rev5',s) for s in SYMS}
    flows={}
    for s,bars in data.items():
        for t in range(END-28*DAY,END,STEP):
            check(bars[t])
        raw=json.loads(Path('flow',s).read_text())
        flows[s]={b[0]:float(b[10])/float(b[7]) for b in raw if float(b[7]) and b[6]==b[0]+3599999}
        if any(h not in flows[s] or not 0<=flows[s][h]<=1 for h in range(END-673*3600000,END,3600000)):
            raise ValueError('insufficient flow')
    for scenario in (0,.0005,.0015):
        for hold in (12,48):
            run(data,flows,scenario,hold)
