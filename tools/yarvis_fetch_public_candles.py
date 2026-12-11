"""Download public Revolut X EEA OHLCV, no keys; rate limited, fixed study universe."""
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from argparse import ArgumentParser
from yarvis_candle_research import SYMBOLS


def collect(dest, end, interval, days):
    dest.mkdir(parents=True, exist_ok=True)
    step=interval*60000
    end=end//step*step
    start=end-days*86400000
    (dest/"metadata.json").write_text(json.dumps(dict(start=start,end=end,symbols=SYMBOLS,interval=interval)))
    batch=step*900
    for sym in SYMBOLS:
        rows={}
        for a in range(start,end,batch):
            b=min(a+batch,end)
            u=f"https://revx.revolut.com/api/1.0/public/candles/{sym}-EUR?interval={interval}&since={a}&until={b}&region=EEA"
            for attempt in range(3):
                time.sleep(1.1)
                try:
                    with urllib.request.urlopen(u,timeout=15) as response:
                        d=json.load(response)
                    if d.get("metadata",{}).get("region")!="EEA":raise ValueError("WRONG_REGION")
                    rows.update({x["start"]:x for x in d["data"] if a<=x["start"]<b})
                    break
                except urllib.error.HTTPError as e:
                    if e.code!=429 or attempt==2:raise
                    time.sleep(max(2,float(e.headers.get("Retry-After","2000"))/1000))
            else:raise RuntimeError("DOWNLOAD_FAILED")
        (dest/(sym+".json")).write_text(json.dumps([rows[k] for k in sorted(rows)]))
        print(sym,len(rows),flush=True)


if __name__=="__main__":
    p=ArgumentParser()
    p.add_argument("dest",type=Path)
    p.add_argument("--end-ms",type=int,required=True)
    p.add_argument("--interval",type=int,choices=[5,60],required=True)
    p.add_argument("--days",type=int,required=True)
    a=p.parse_args()
    if not 1<=a.days<=90:p.error("days must be 1–90")
    collect(a.dest,a.end_ms,a.interval,a.days)
