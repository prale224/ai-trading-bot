"""Research only. Adapted from RIP Backtest OFV specification, not a video transcript.
Binance USDT spot. 2026-11-15 to 12-12, 14:30 UTC (09:30 NY).
One long per weekday, independent 50 USDT per asset. No leverage.
"""
from pathlib import Path
import json,sys,subprocess
from datetime import datetime,timezone

START=1797085800000
SYMS=('BTC','ETH','SOL')


def fetch():
    Path('min1').mkdir(exist_ok=True)
    args=['curl','-fsS','--max-time','25','--rate','4/s']
    for i in range(28):
        args.extend(['https://data-api.binance.vision/api/v3/klines?symbol={BTC,ETH,SOL}USDT&interval=1m&limit=390&startTime='+str(START-i*86400000),'-o','min1/#1_'+str(i)])
    subprocess.run(args,check=True)


def trade(b):
    top=max(x[1] for x in b[:5])
    for i in range(5,len(b)-2):
        if b[i][3]<=top or b[i-1][3]>top or b[i+1][2]<=b[i-1][1]:
            continue
        entry=b[i+2][0]
        stop=b[i][2]
        if entry<=stop:
            return None
        target=entry+2*(entry-stop)
        for o,h,l,c in b[i+2:]:
            if l<=stop:
                return entry,min(stop,o),stop
            if h>=target:
                return entry,target,stop
        return entry,b[-1][3],stop
    return None


def replay(sym):
    gross=net=50
    n=w=0
    fee=.0019
    for i in reversed(range(28)):
        t=START-i*86400000
        if datetime.fromtimestamp(t/1000,timezone.utc).weekday()>=5:
            continue
        data=json.loads(Path('min1',sym+'_'+str(i)).read_text())
        if len(data)!=390 or any(x[0]!=t+60000*j or float(x[5])<=0 for j,x in enumerate(data)):
            raise ValueError((sym,t))
        r=trade([tuple(map(float,x[1:5])) for x in data])
        if r:
            a,b,s=r
            q=(1-fee)/(1+fee)
            size=min(1,.01/(1-s/a*q))
            gross*=1+size*(b/a-1)
            net*=1+size*(b/a*q-1)
            n+=1
            w+=b/a*q>1
    return n,w,round(gross,2),round(net,2)


if __name__=='__main__':
    if 'fetch' in sys.argv:
        fetch()
    for sym in SYMS:
        print(sym,replay(sym))
