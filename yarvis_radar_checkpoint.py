"""Atomic local research checkpoint; never authorizes execution."""
import sqlite3
import json
import math
from collections import deque
from yarvis_snapshot_radar import Radar

class PersistentRadar:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS radar_checkpoint (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)")
        self.db.commit()

    def scan(self, pairs, tickers, now_ms):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            radar = Radar()
            row = self.db.execute("SELECT payload FROM radar_checkpoint WHERE id=1").fetchone()
            if row:
                state = json.loads(row[0])
                radar.last_ts = state["last_ts"]
                if type(radar.last_ts) is not int:
                    raise ValueError("INVALID_CHECKPOINT")
                for s, samples in state["history"].items():
                    if any(type(t) is not int or not math.isfinite(p) or p <= 0 or t > radar.last_ts for t,p in samples):
                        raise ValueError("INVALID_CHECKPOINT")
                    if any(a[0] >= b[0] for a,b in zip(samples,samples[1:])):
                        raise ValueError("INVALID_CHECKPOINT")
                    radar.history[s] = deque((t,p) for t,p in samples)
            report = radar.scan(pairs,tickers,now_ms)
            if report.get("radar_error"):
                self.db.rollback()
                return report
            payload = json.dumps(dict(last_ts=radar.last_ts, history={s:list(h) for s,h in radar.history.items()}), allow_nan=False)
            self.db.execute("INSERT OR REPLACE INTO radar_checkpoint VALUES (1,?)",(payload,))
            self.db.commit()
            return report
        except Exception:
            self.db.rollback()
            raise

    def close(self):
        self.db.close()

if __name__ == "__main__":
    import unittest
    import tempfile
    from pathlib import Path
    class Tests(unittest.TestCase):
        def test_restart_and_duplicate(self):
            with tempfile.TemporaryDirectory() as d:
                path = Path(d)/"radar.db"
                pairs = {f"A{i}/EUR":dict(base=f"A{i}",quote="EUR",status="active") for i in range(501)}
                def scan(r,t,p):
                    return r.scan(pairs,dict(metadata=dict(timestamp=t),data=[dict(symbol="A500/EUR",region="EEA",bid=p,ask=p,last_price=p,quote_volume_24h=100)]),t)
                r=PersistentRadar(path)
                scan(r,1000,100)
                r.close()
                r=PersistentRadar(path)
                result=scan(r,61000,106)
                self.assertEqual(len(result["radar"]),501)
                self.assertIn((1,5,"UP"),result["radar"]["A500-EUR"]["alarms"])
                self.assertFalse(result["execution_allowed"])
                self.assertEqual(scan(r,61000,106)["radar_error"],"NON_MONOTONIC_SNAPSHOT")
                r.close()
    unittest.main()
