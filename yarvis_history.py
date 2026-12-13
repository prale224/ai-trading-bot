"""Public Revolut X hourly research cache. Run in a new directory per snapshot."""
import json, time, subprocess, re
from pathlib import Path

BASE = 'https://revx.revolut.com/api/1.0/public/'
def request(path):
    body = subprocess.check_output(['curl','-fsS','--max-time','35',BASE+path])
    return json.loads(body)

def collect():
    cache = Path('tickers.json')
    if not cache.exists():
        cache.write_text(json.dumps(request('tickers')))
    tick = json.loads(cache.read_text())
    symbols = {x['symbol'].replace('/','-') for x in tick['data'] if x['region']=='EEA'}
    config = Path('pairs.json')
    if not config.exists():
        config.write_text(json.dumps(request('configuration/pairs?region=EEA')))
    active = {s.replace('/','-') for s,x in json.loads(config.read_text()).items()
              if x['status']=='active'}
    if active != symbols:
        print('Inventory mismatch', sorted(active ^ symbols), flush=True)
        symbols |= active
    root = Path('hourly')
    root.mkdir(exist_ok=True)
    for attempt in range(4):
        missing = []
        for s in sorted(symbols, key=lambda s:(not s.endswith('-EUR'),s)):
            if not re.fullmatch('[A-Z0-9]+-[A-Z0-9]+',s):
                raise ValueError(s)
            file = root/(s+'.json')
            try:
                obj = json.loads(file.read_text())
                if obj['metadata']['region']=='EEA' and obj['data']:
                    continue
            except (FileNotFoundError, KeyError, ValueError):
                pass
            missing.append(s)
        print(len(symbols), 'missing',len(missing),flush=True)
        if not missing:
            return
        if attempt==3:
            raise RuntimeError(missing)
        time.sleep(2**attempt)
        args = ['curl','--rate','52/m','-fsS','--max-time','35']
        for s in missing:
            args.extend(['-o',str(root/(s+'.json')),BASE+'candles/'+s+'?interval=60&region=EEA'])
        subprocess.run(args,check=False)  # validate all responses next pass

if __name__ == '__main__':
    collect()
