"""Offline long-only variant of O5eC5lY7ZXY. UTC range, one trade/day.
python yarvis_range5.py fetch   # public data
python yarvis_range5.py         # offline replay
"""
import json,sys,subprocess
from pathlib import Path

END=1797120000000
STEP=300000
DAY=288*STEP
SYMS=('BTC','ETH','SOL')


def fetch():
    for root in ('five','rev5'):
        Path(root).mkdir(exist_ok=True)
        args=['curl','-sS','--max-time','30','--retry','2','--retry-delay','2','--rate','42/m' if root=='rev5' else '4/s']
        for i in range(10):
            end=str(END-i*1000*STEP-1)
            url=('https://revx.revolut.com/api/1.0/public/candles/{BTC,ETH,SOL}-EUR?interval=5&region=EEA&until='
                 if root=='rev5' else 'https://data-api.binance.vision/api/v3/klines?symbol={BTC,ETH,SOL}USDT&interval=5m&limit=1000&endTime=')
            args.extend([url+end,'-o',root+'/#1_'+str(i)])
        subprocess.run(args,check=True)


def load(root,s):
    bars={}
    for i in range(10):
        data=json.loads(Path(root,s+'_'+str(i)).read_text())
        if root=='rev5':
            assert data['metadata']['region']=='EEA'
            data=[[x[k] for k in ('start','open','high','low','close','volume')] for x in data['data']]
        for x in data:
            assert x[0] not in bars and x[0]%STEP==0
            bars[x[0]]=tuple(map(float,x[1:6]))
    return bars


def trade(day):
    floor=min(x[2] for x in day[:48])
    stop=None
    for i in range(48,287):
        o,h,l,c,v=day[i]
        if not v:
            continue
        if c<floor:
            stop=min(stop or l,l)
        elif stop is not None and c>floor:
            stop=min(stop,l)
            entry=day[i+1][0]
            if entry<=stop or not day[i+1][4]:
                return None
            target=entry+2*(entry-stop)
            for o,h,l,c,v in day[i+1:]:
                if not v:
                    continue
                if l<=stop:
                    return entry,min(stop,o),stop
                if h>=target:
                    return entry,target,stop
            return entry,c,stop
    return None


def replay(trades,cost):
    balance=50
    wins=0
    for entry,exit_price,stop in trades:
        net=lambda p:p*(1-cost)/(entry*(1+cost))-1
        fraction=min(1,.01/(1-stop*(1-.0019)/(entry*(1+.0019))))
        balance*=1+fraction*net(exit_price)
        wins+=net(exit_price)>0
    return wins,round(balance,2)


if __name__=='__main__':
    if 'fetch' in sys.argv:
        fetch()
    for root in ('rev5','five'):
        for s in SYMS:
            bars=load(root,s)
            trades=[]
            for start in range(END-28*DAY,END,DAY):
                day=[bars[t] for t in range(start,start+DAY,STEP)]
                r=trade(day)
                if r:
                    trades.append(r)
            print(root,s,len(trades),replay(trades,0),replay(trades,.0019))
