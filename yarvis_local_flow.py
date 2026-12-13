"""Small EEA tape sanity check. Not a portfolio. Requires research.jsonl
and trades/BASE with public trades/all responses for BASE-EUR."""
import json
from pathlib import Path
from statistics import mean

quotes={}
for line in open('research.jsonl'):
    snap=json.loads(line)
    quotes[snap['as_of_ms']]={q['symbol']:q for q in snap['quotes']}
times=sorted(quotes)
points=[]
count=0
for f in Path('trades').iterdir():
    trades=json.loads(f.read_text())['data']
    s=f.name+'-EUR'
    count+=len(trades)
    assert all(r['region']=='EEA' and r['symbol']==f.name+'/EUR' for r in trades)
    for i,t in enumerate(times[:-4]):
        if not min(x['timestamp'] for x in trades)<=t-300000 or t>max(x['timestamp'] for x in trades):
            continue
        tape=[x for x in trades if t-300000<x['timestamp']<=t]
        if len(tape)<3 or any(s not in quotes[u] for u in times[i:i+5]):
            continue
        a,b=times[i+1],times[i+4]
        if a-t>360000 or not 840000<=b-a<=960000:
            continue
        delta=sum(float(x['quantity'])*(1 if x['side']=='buy' else -1) for x in tape)
        net=quotes[b][s]['bid']*.9986/(quotes[a][s]['ask']*1.0014)-1
        points.append((s,delta,net))
print(count,len(points),len(set(x[0] for x in points)))
for positive in [True,False]:
    values=[v for s,d,v in points if (d>0)==positive]
    if values:
        print(positive,len(values),sum(v>0 for v in values),100*mean(values))
