"""Offline diagnostic after yarvis_volume.py. Binance spot USDT hourly bars
map to EEA EUR by ticker only. Test fixed thresholds, no orders."""
from pathlib import Path
from math import prod
import csv,json,subprocess
from yarvis_volume import H, factor, portfolio


def collect(end):
    Path('flow').mkdir(exist_ok=True)
    symbols = sorted(p.name.split('-')[0] for p in Path('hourly').glob('*-EUR.json')
                     if p.name.split('-')[0] not in ('XPR','XRP','USDC'))
    url='https://data-api.binance.vision/api/v3/klines?symbol={'+','.join(symbols)+'}USDT'
    subprocess.run(['curl','-sS','--rate','4/s',url+f'&interval=1h&limit=1000&endTime={end-1}',
                    '-o','flow/#1'],check=True)


def ratios(end):
    out={}
    for path in Path('flow').iterdir():
        bars=json.loads(path.read_text())
        if not isinstance(bars,list):
            print('unavailable',path)
            continue
        for b in bars:
            if b[6]+1!=b[0]+H or b[6]>=end or not float(b[7]):
                continue
            ratio=float(b[10])/float(b[7])
            if not 0<=ratio<=1:
                raise ValueError(path)
            out[path.name+'-EUR',b[0]]=ratio
    return out


def evaluate(rows):
    picks=portfolio(rows)
    if any(not r['gross'] for r in picks):
        raise ValueError('incomplete')
    net=sorted(factor(float(r['gross']),.001) for r in picks)
    return len(picks),sum(v>1 for v in net),round(50*prod(net),2),round(50*prod(net[:-1]),2),round(
        50*prod(factor(float(r['gross']),.003) for r in picks),2)


if __name__=='__main__':
    end=json.loads(Path('tickers.json').read_text())['metadata']['timestamp']//H*H
    if not Path('flow').exists():
        collect(end)
    flow=ratios(end)
    print(len(flow),len({s for s,t in flow}))
    with open('events.csv',encoding='utf-8-sig') as f:
        rows=[dict(r,t=int(r['t']),turnover=float(r['turnover']),rvol=float(r['rvol']))
              for r in csv.DictReader(f) if r['quote']=='EUR' and r['side']=='dip'
              and float(r['turnover'])>=100000 and float(r['rvol'])>=2]
    for sample in ['early','late']:
        pool=[r for r in rows if r['sample']==sample]
        matched=[r for r in pool if (r['symbol'],r['t']) in flow]
        print(sample,len(pool),len(matched),'original',evaluate(pool))
        for threshold in (0,.50,.55):
            print(threshold,evaluate([r for r in matched if flow[r['symbol'],r['t']]>=threshold]))
