"""Separate, bounded archive for public market snapshots and paper tests.
Never accepts account balances, orders, credentials, or live trading commands.
"""
import gzip
import hmac
import json
import math
import os
import re
import sqlite3
import time
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler
from flask import jsonify, request

ARCHIVE_URL = "https://paper-trading-bot-jzgh.onrender.com/revolut-x/archive"
MAX_BYTES = 500_000
MAX_ROWS = 1500
PAIR = re.compile(r"[A-Z0-9]{1,20}-[A-Z0-9]{1,20}\Z")
KINDS = {"markets", "test"}

def finite(v):
    if type(v) not in (int,float) or not math.isfinite(v):
        return None
    return v

def clean(kind, data):
    if not isinstance(data,dict):
        raise ValueError("INVALID_RECORD")
    if kind == "markets":
        stamp = data.get("as_of_ms")
        if type(stamp) is not int or stamp <= 0 or stamp > int(time.time()*1000)+60000:
            raise ValueError("INVALID_TIMESTAMP")
        items = []
        for t in data.get("tickers",[])[:2000]:
            if not isinstance(t,dict) or not PAIR.fullmatch(str(t.get("symbol",""))):
                continue
            row = {k:finite(t.get(k)) for k in ("bid","ask","mid","spread_bps","change_24h_pct","quote_volume_24h")}
            row.update(symbol=t["symbol"],volume_estimated=bool(t.get("volume_estimated")),excluded_from_strategy=bool(t.get("excluded_from_strategy")))
            if row["bid"] and row["ask"] and 0 < row["bid"] <= row["ask"]:
                items.append(row)
        if not items:
            raise ValueError("EMPTY_SNAPSHOT")
        return {"as_of_ms":stamp,"count":len(items),"tickers":items}
    if kind == "test":
        symbol = str(data.get("symbol",""))
        if not PAIR.fullmatch(symbol) or symbol.split("-")[0] in {"XRP","XPR"} or data.get("mode") != "SIMULATION_ONLY":
            raise ValueError("INVALID_PAPER_TEST")
        result = {k:finite(data.get(k)) for k in ("start_ms","end_ms","candles","assumed_cost_pct_each_side","assumed_fee_pct_each_side","assumed_half_spread_pct","assumed_slippage_pct")}
        if not result["end_ms"] or not result["start_ms"] or result["end_ms"] <= result["start_ms"] or result["end_ms"] > int(time.time()*1000)+60000:
            raise ValueError("INVALID_TEST_PERIOD")
        version=data.get("version",1)
        interval=data.get("interval_minutes",5)
        if version not in (1,2,3) or interval not in (5,15,60,240):
            raise ValueError("INVALID_TEST_VERSION")
        result.update(mode="SIMULATION_ONLY",symbol=symbol,results={})
        if version in (2,3):
            result.update(version=version,interval_minutes=interval,requested_days=finite(data.get("requested_days")))
        names=("trend","breakout","mean_reversion","recovery") if version in (2,3) else ("trend","breakout","mean_reversion")
        if version==3:
            names += ("regime_breakout","trend_pullback")
        periods=("development","validation","holdout") if version in (2,3) else ("development","holdout")
        for name in names:
            source=data["results"][name]
            result["results"][name]={p:{k:finite(source[p].get(k)) for k in ("net_return_pct","trades","win_rate_pct","max_drawdown_pct")} for p in periods}
        return result
    raise ValueError("INVALID_KIND")

def archive_db():
    root=Path("/var/data")
    if os.getenv("YARVIS_ARCHIVE_ROLE")!="receiver" or not root.is_dir():
        raise RuntimeError("PERSISTENT_DISK_REQUIRED")
    db=sqlite3.connect(root/"yarvis_lab_archive_v1.sqlite3",timeout=8)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS archive (id TEXT PRIMARY KEY,kind TEXT NOT NULL,ts INTEGER NOT NULL,payload BLOB NOT NULL)")
    return db

def store_record(kind,data):
    data=clean(kind,data)
    ts=int(data["as_of_ms"] if kind=="markets" else data["end_ms"])
    key="markets:"+str(ts//3600000) if kind=="markets" else "test:"+data["symbol"]+":"+str(ts)
    if kind=="test" and data.get("version") in (2,3):
        key="test:v"+str(data["version"])+":"+data["symbol"]+":"+str(data["interval_minutes"])+":"+str(ts)
    compressed=gzip.compress(json.dumps(data,separators=(",",":"),allow_nan=False).encode(),mtime=0)
    if len(compressed)>100000:
        raise ValueError("RECORD_TOO_LARGE")
    with archive_db() as db:
        db.execute("INSERT OR REPLACE INTO archive(id,kind,ts,payload) VALUES(?,?,?,?)",(key,kind,ts,compressed))
        db.execute("DELETE FROM archive WHERE ts < ?",(int(time.time()*1000)-90*86400000,))
        db.execute("DELETE FROM archive WHERE id IN (SELECT id FROM archive ORDER BY ts DESC LIMIT -1 OFFSET ?)",(MAX_ROWS,))
    db.close()
    return {"ok":True}

def clean_momentum_events(events,stamp):
    if not isinstance(events,list) or len(events)>500:
        raise ValueError("INVALID_EVENTS")
    out=[]
    for e in events:
        symbol=str(e["symbol"])
        if not PAIR.fullmatch(symbol) or symbol.split("-")[0] in {"XRP","XPR"} or symbol.split("-")[1] not in {"USD","EUR"}:
            raise ValueError("INVALID_SYMBOL")
        row={"symbol":symbol,"volume_confirmation":"NOT_MEASURED"}
        for k in ("change_15m_pct","relative_to_btc_pct_points","spread_bps","quote_volume_24h","entry_ask","max_observed_net_pct","min_observed_net_pct"):
            row[k]=finite(e.get(k))
            if row[k] is None: raise ValueError("INVALID_EVENT_NUMBER")
        if row["entry_ask"]<=0: raise ValueError("INVALID_ENTRY")
        for k in ("signal_ms","last_observed_ms"):
            v=e[k]
            if type(v) is not int or not 0<v<=stamp: raise ValueError("INVALID_EVENT_TIME")
            row[k]=v
        for k in ("complete","coverage_gap"):
            if type(e.get(k)) is not bool: raise ValueError("INVALID_EVENT_FLAG")
            row[k]=e[k]
        row["exits"]={}
        for k,v in e["exits"].items():
            if k not in {"tp3","tp5","tp10"} or v["reason"] not in {"TARGET","STOP"}: raise ValueError("INVALID_EXIT")
            n=finite(v["net_pct"]); t=v["at_ms"]
            if n is None or type(t) is not int or not row["signal_ms"]<=t<=stamp: raise ValueError("INVALID_EXIT")
            row["exits"][k]={"net_pct":n,"at_ms":t,"reason":v["reason"]}
        row["horizons"]={}
        for k,v in e["horizons"].items():
            if k not in {"60","240","1440"}: raise ValueError("INVALID_HORIZON")
            if v.get("status")=="MISSING":
                row["horizons"][k]={"status":"MISSING"}
            else:
                n=finite(v["net_pct"]); t=v["at_ms"]
                if n is None or type(t) is not int or not row["signal_ms"]<=t<=stamp: raise ValueError("INVALID_HORIZON")
                row["horizons"][k]={"net_pct":n,"at_ms":t}
        out.append(row)
    return out

def momentum_tables(db):
    db.execute("CREATE TABLE IF NOT EXISTS momentum_samples (ts INTEGER PRIMARY KEY,payload BLOB NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS momentum_checkpoint (id INTEGER PRIMARY KEY CHECK(id=1),ts INTEGER NOT NULL,payload BLOB NOT NULL)")

def save_momentum(value):
    market=clean("markets",value["market"])
    if value["market"].get("source")=="REVOLUT_PUBLIC_EEA":
        market["source"]="REVOLUT_PUBLIC_EEA"
    stamp=market["as_of_ms"]
    market["tickers"]=[r for r in market["tickers"] if r["symbol"].split("-")[0] not in {"XRP","XPR"} and r["symbol"].split("-")[1] in {"EUR","USD"}]
    market["count"]=len(market["tickers"])
    events=clean_momentum_events(value["events"],stamp)
    def pack(v):
        return gzip.compress(json.dumps(v,separators=(",",":"),allow_nan=False).encode(),mtime=0)
    with archive_db() as db:
        momentum_tables(db)
        previous=db.execute("SELECT ts FROM momentum_checkpoint WHERE id=1").fetchone()
        if previous and stamp<=previous[0]:
            return {"ok":False,"reason":"STALE_CHECKPOINT","as_of_ms":previous[0]}
        db.execute("INSERT OR REPLACE INTO momentum_samples(ts,payload) VALUES(?,?)",(stamp,pack(market)))
        db.execute("INSERT OR REPLACE INTO momentum_checkpoint(id,ts,payload) VALUES(1,?,?)",(stamp,pack(events)))
        db.execute("DELETE FROM momentum_samples WHERE ts<?",(stamp-3*86400000,))
        db.execute("DELETE FROM momentum_samples WHERE ts IN (SELECT ts FROM momentum_samples ORDER BY ts DESC LIMIT -1 OFFSET 4320)")
        count=db.execute("SELECT COUNT(*) FROM momentum_samples").fetchone()[0]
    db.close()
    return {"ok":True,"as_of_ms":stamp,"saved_samples":count}

def load_momentum():
    with archive_db() as db:
        momentum_tables(db)
        rows=db.execute("SELECT payload FROM momentum_samples ORDER BY ts DESC LIMIT 32").fetchall()
        cp=db.execute("SELECT ts,payload FROM momentum_checkpoint WHERE id=1").fetchone()
        count=db.execute("SELECT COUNT(*) FROM momentum_samples").fetchone()[0]
    db.close()
    return {"ok":True,"samples":[json.loads(gzip.decompress(r[0])) for r in reversed(rows)],"events":json.loads(gzip.decompress(cp[1])) if cp else [],"as_of_ms":cp[0] if cp else 0,"saved_samples":count}

def archive_status():
    with archive_db() as db:
        counts={kind:{"records":count,"latest_ms":latest} for kind,count,latest in db.execute("SELECT kind,COUNT(*),MAX(ts) FROM archive GROUP BY kind")}
        size=db.execute("PRAGMA page_count").fetchone()[0]*db.execute("PRAGMA page_size").fetchone()[0]
    db.close()
    return {"ok":True,"storage":"persistent_sqlite","counts":counts,"database_bytes":size,"retention_days":90,"max_records":MAX_ROWS}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def relay(path, payload=None):
    token=os.getenv("YARVIS_ARCHIVE_TOKEN","")
    if os.getenv("YARVIS_ARCHIVE_ROLE")!="sender" or len(token)<40:
        return {"ok":False,"reason":"ARCHIVE_NOT_CONFIGURED"}
    headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"}
    data=json.dumps(payload,separators=(",",":"),allow_nan=False).encode() if payload is not None else None
    if data is not None and len(data)>MAX_BYTES:
        return {"ok":False,"reason":"RECORD_TOO_LARGE"}
    try:
        req=Request(ARCHIVE_URL+path,data=data,headers=headers,method="POST" if data is not None else "GET")
        with build_opener(NoRedirect()).open(req,timeout=8) as response:
            result=json.loads(response.read(6_000_000 if path in {"/momentum","/momentum/report"} else 65536))
        return result if isinstance(result,dict) else {"ok":False,"reason":"INVALID_ARCHIVE_RESPONSE"}
    except Exception:
        return {"ok":False,"reason":"ARCHIVE_UNAVAILABLE"}

def publish(kind,data):
    if os.getenv("YARVIS_ARCHIVE_ROLE")!="sender":
        return {"ok":False,"reason":"ARCHIVE_NOT_CONFIGURED"}
    try:
        return relay("/ingest",{"kind":kind,"data":clean(kind,data)})
    except Exception:
        return {"ok":False,"reason":"ARCHIVE_VALIDATION_FAILED"}

def register_archive(app):
    def allowed():
        token=os.getenv("YARVIS_ARCHIVE_TOKEN","")
        supplied=request.headers.get("Authorization","")
        return os.getenv("YARVIS_ARCHIVE_ROLE")=="receiver" and len(token)>=40 and hmac.compare_digest(supplied.encode(),"Bearer ".encode()+token.encode())
    @app.post("/revolut-x/archive/ingest", endpoint="yarvis_archive_ingest")
    def ingest():
        if not allowed():
            return jsonify(ok=False,reason="AUTH_REQUIRED"),401
        request.max_content_length=MAX_BYTES
        value=request.get_json(silent=True)
        if not isinstance(value,dict):
            return jsonify(ok=False,reason="INVALID_REQUEST"),400
        try:
            return jsonify(store_record(value.get("kind"),value.get("data")))
        except (ValueError,TypeError,KeyError):
            return jsonify(ok=False,reason="INVALID_RECORD"),422
        except Exception:
            return jsonify(ok=False,reason="ARCHIVE_UNAVAILABLE"),503
    @app.route("/revolut-x/archive/momentum", methods=["GET","POST"], endpoint="yarvis_archive_momentum")
    def momentum():
        if not allowed():
            return jsonify(ok=False,reason="AUTH_REQUIRED"),401
        try:
            if request.method=="GET":
                return jsonify(load_momentum())
            return jsonify(ok=False,reason="LOCAL_COLLECTOR_ONLY"),409
        except (ValueError,TypeError,KeyError,AttributeError):
            return jsonify(ok=False,reason="INVALID_MOMENTUM_RECORD"),422
        except Exception:
            return jsonify(ok=False,reason="ARCHIVE_UNAVAILABLE"),503
    @app.get("/revolut-x/archive/status", endpoint="yarvis_archive_status")
    def status():
        if not allowed():
            return jsonify(ok=False,reason="AUTH_REQUIRED"),401
        try:
            return jsonify(archive_status())
        except Exception:
            return jsonify(ok=False,reason="ARCHIVE_UNAVAILABLE"),503
