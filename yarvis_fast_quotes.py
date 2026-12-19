"""Bounded public EEA quote tape. Research only; no order/account access."""
import json
import math
import sqlite3
import time
from pathlib import Path
from yarvis_research import STABLE, PROTECTED

INTERVAL=5
MAX_PAIRS=80
COLLECTION_MIN_VOL=0
COLLECTION_MAX_SPREAD=150
MAX_AGE_MS=15000
MAX_GAP_MS=15000
RETENTION_MS=86400000
EXCLUDED=set(STABLE)|set(PROTECTED)|{"BTC","XRP","XPR"}

def eligible(r):
    try:
        base,quote=r["symbol"].split("-")
        return (quote=="EUR" and base not in EXCLUDED and not r.get("excluded_from_strategy")
                and not r.get("volume_estimated") and math.isfinite(r["quote_volume_24h"])
                and r["quote_volume_24h"]>=100000 and math.isfinite(r["bid"])
                and math.isfinite(r["ask"]) and 0<r["bid"]<=r["ask"]
                and math.isfinite(r["spread_bps"]) and 0<=r["spread_bps"]<=20)
    except (ValueError,TypeError,KeyError):return False

def collectible(r):
    """Broad capture only; thresholds for simulated entries remain separate."""
    try:
        base,currency=r["symbol"].split("-")
        b,a,v,spread=(r[k] for k in ("bid","ask","quote_volume_24h","spread_bps"))
        return (currency=="EUR" and base not in EXCLUDED and not r.get("excluded_from_strategy")
                and not r.get("volume_estimated") and all(math.isfinite(x) for x in (b,a,v,spread))
                and 0<b<=a and v>COLLECTION_MIN_VOL and 0<=spread<=COLLECTION_MAX_SPREAD)
    except (ValueError,TypeError,KeyError):return False

def regional_rows(raw,watch=None):
    """Ticker region is a row field, unlike candles/order books."""
    if not isinstance(raw,dict) or not isinstance(raw.get("data"),list):
        raise ValueError("FAST_BAD_SCHEMA")
    meta=raw.get("metadata",{})
    if not isinstance(meta,dict) or meta.get("region") not in (None,"EEA"):
        raise ValueError("FAST_REGION_NOT_CONFIRMED")
    result=[]
    for r in raw["data"]:
        if not isinstance(r,dict) or r.get("region")!="EEA":continue
        symbol=str(r.get("symbol","")).upper().replace("/","-")
        if watch is None or symbol in watch:result.append(r)
    if not result:raise ValueError("FAST_NO_EEA_ROWS")
    return result

def choose(market):
    return [r["symbol"] for r in sorted((r for r in market["tickers"] if collectible(r)),key=lambda r:(-r["quote_volume_24h"],r["symbol"]))[:MAX_PAIRS]]

def clean(market,received,watch,last):
    stamp=market.get("as_of_ms")
    if market.get("source")!="REVOLUT_PUBLIC_EEA" or type(stamp) is not int or not -5000<=received-stamp<=MAX_AGE_MS:
        return "STALE_OR_SOURCE",None
    if stamp<=last:return "DUPLICATE_OR_REORDERED",None
    rows={r["symbol"]:r for r in market["tickers"] if r.get("symbol") in watch and collectible(r)}
    data={s:[r["bid"],r["ask"],r["spread_bps"],r["quote_volume_24h"]] for s,r in rows.items()}
    if not data:return "EMPTY",None
    return "OK",dict(stamp=stamp,received=received,watch=list(watch),quotes=data,gap=bool(last and stamp-last>MAX_GAP_MS),complete=len(data)==len(watch),interval_ms=stamp-last if last else None)

class Tape:
    def __init__(self,path="/var/data/yarvis_fast_quotes_v1.sqlite3"):
        if not Path(path).parent.is_dir():raise RuntimeError("PERSISTENT_DISK_REQUIRED")
        self.path=path
        self.watch=[];self.bucket=-1;self.last=0;self.cooldown=0;self.last_log=0
        self.errors={};self.attempts=0
        with sqlite3.connect(path,timeout=5) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS quotes (stamp INTEGER PRIMARY KEY, received INTEGER NOT NULL, payload TEXT NOT NULL)")
            self.last=conn.execute("SELECT COALESCE(MAX(stamp),0) FROM quotes").fetchone()[0]
    def fail(self,reason):
        reason=str(reason)
        import re
        if not re.fullmatch(r"(?:PUBLIC_HTTP_[0-9]{3}|PUBLIC_NETWORK_OR_SCHEMA_ERROR|STALE_OR_MISSING_MARKET_TIMESTAMP|FAST_[A-Z_]{1,40}|DATA_VALIDATION_FAILED|UNEXPECTED_ERROR|DUPLICATE_REGION_TICKERS)",reason):reason="DATA_UNAVAILABLE"
        self.errors[reason]=self.errors.get(reason,0)+1
        if reason=="PUBLIC_HTTP_429":self.cooldown=time.monotonic()+120
    def select(self,market):
        stamp=market["as_of_ms"];bucket=stamp//60000
        if bucket!=self.bucket:
            self.watch=choose(market);self.bucket=bucket
    def ingest(self,market,received=None):
        self.attempts+=1
        received=int(time.time()*1000) if received is None else received
        status,row=clean(market,received,self.watch,self.last)
        if row is None:
            self.errors[status]=self.errors.get(status,0)+1
            return False
        with sqlite3.connect(self.path,timeout=5) as conn:
            conn.execute("INSERT INTO quotes VALUES(?,?,?)",(row["stamp"],received,json.dumps(row,allow_nan=False,separators=(",",":"))))
        self.last=row["stamp"]
        return True
    def summary(self,now=None):
        now=int(time.time()*1000) if now is None else now
        with sqlite3.connect(self.path,timeout=5) as conn:
            conn.execute("DELETE FROM quotes WHERE stamp<?",(now-RETENTION_MS,))
            raw=conn.execute("SELECT payload FROM quotes WHERE stamp>=? ORDER BY stamp",(now-3600000,)).fetchall()
            count=conn.execute("SELECT COUNT(*) FROM quotes").fetchone()[0]
        rows=[json.loads(r[0]) for r in raw]
        intervals=sorted(r["interval_ms"] for r in rows if r["interval_ms"] is not None)
        return dict(mode="RESEARCH_ONLY",version=1,watch=self.watch,last_ms=self.last,age_seconds=round((now-self.last)/1000,1) if self.last else None,
                    samples_last_hour=len(rows),saved_samples_24h=count,complete_last_hour=sum(r["complete"] for r in rows),
                    gap_samples_last_hour=sum(r["gap"] for r in rows),median_interval_seconds=round(intervals[len(intervals)//2]/1000,2) if intervals else None,
                    attempts_session=self.attempts,rejections_session=self.errors.copy(),target_interval_seconds=INTERVAL,
                    note="Public bid/ask snapshots only; not trades, candles, order depth or executable fills. Broad EUR capture, refreshed every minute; simulated entry filters are separate. Shared request limiter; no orders.")
    def replay_rows(self, compact=False):
        """Read a bounded chronological slice of the retained public quote tape."""
        with sqlite3.connect(self.path, timeout=5) as conn:
            from array import array
            rows = []
            names = {}
            for payload, in conn.execute("SELECT payload FROM quotes ORDER BY stamp DESC LIMIT 5000"):
                row = json.loads(payload)
                if compact:
                    # Only fields consumed by replay. Keep the public full-row API unchanged.
                    row = dict(stamp=row["stamp"], gap=row.get("gap", False),
                               quotes={names.setdefault(s,s):array("d",v)
                                       for s,v in row["quotes"].items()})
                rows.append(row)
        rows.reverse()
        return rows

    def maybe_log(self):
        now=time.monotonic()
        if now-self.last_log>=60:
            self.last_log=now
            print("YARVIS_FAST_QUOTES: "+json.dumps(self.summary(),separators=(",",":")),flush=True)

def self_test():
    import tempfile
    r=dict(symbol="ABC-EUR",bid=99.9,ask=100.1,spread_bps=20,quote_volume_24h=200000)
    def market(stamp):return dict(source="REVOLUT_PUBLIC_EEA",as_of_ms=stamp,tickers=[r,dict(r,symbol="XRP-EUR"),dict(r,symbol="BTC-EUR")])
    stamp=100000000
    assert choose(market(stamp))==["ABC-EUR"]
    raw={"metadata":{"timestamp":stamp},"data":[{"symbol":"ABC/EUR","region":"EEA"},{"symbol":"ABC/EUR","region":"UK"},{"symbol":"XYZ/EUR"}]}
    assert regional_rows(raw,["ABC-EUR"])==[raw["data"][0]]
    try:regional_rows({"metadata":{"region":"UK"},"data":raw["data"]})
    except ValueError:pass
    else:raise AssertionError("Wrong region accepted")
    with tempfile.TemporaryDirectory() as d:
        path=d+"/tape.sqlite3";t=Tape(path);t.select(market(stamp))
        assert t.ingest(market(stamp),stamp+100)
        assert not t.ingest(market(stamp),stamp+100)
        assert not t.ingest(market(stamp+5000),stamp+30000)
        assert t.ingest(market(stamp+5000),stamp+5100)
        assert t.ingest(market(stamp+30000),stamp+30100)
        s=t.summary(stamp+30100)
        assert s["samples_last_hour"]==3 and s["gap_samples_last_hour"]==1 and s["complete_last_hour"]==3
        assert Tape(path).last==stamp+30000
