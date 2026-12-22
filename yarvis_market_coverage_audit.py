"""Pure research coverage audit; no network, orders or strategy changes."""
import math
import unittest

def canonical(symbol):
    return symbol.strip().upper().replace("/", "-")

def audit(inventory, tickers, now_ms, max_age_ms=15000):
    """Inventory is authoritative EEA symbols; ticker timestamps are source ms.
    Missing volume/depth remain unknown. No execution authorization.
    """
    symbols = {canonical(s) for s in inventory}
    rows = {}
    duplicates = set()
    for row in tickers:
        if row.get("region") != "EEA":
            continue
        symbol = canonical(row["symbol"]) if isinstance(row.get("symbol"), str) else None
        if symbol is None:
            continue
        if symbol in rows:
            duplicates.add(symbol)
        rows[symbol] = row
    result = {}
    for symbol in sorted(symbols):
        row = rows.get(symbol)
        reason = "MISSING"
        spread = age = None
        if symbol in duplicates:
            reason = "DUPLICATE"
        elif row is not None:
            try:
                stamp = row["timestamp_ms"]
                if type(stamp) is not int:
                    raise ValueError("timestamp")
                age = now_ms - stamp
                b, a = float(row["bid"]), float(row["ask"])
                if not all(math.isfinite(x) for x in (b, a)) or not 0 < b <= a:
                    reason = "INVALID_QUOTE"
                elif not 0 <= age <= max_age_ms:
                    reason = "STALE_OR_FUTURE"
                else:
                    reason = "FRESH"
                    spread = 20000 * (a-b)/(a+b)
            except (KeyError, TypeError, ValueError, OverflowError):
                reason = "INVALID_SCHEMA"
        result[symbol] = dict(status=reason, age_ms=age, spread_bps=spread,
                              protected=symbol.split("-")[0] in {"XRP","XPR"},
                              relative_volume=None, depth=None, execution_allowed=False)
    fresh = sum(r["status"] == "FRESH" for r in result.values())
    return dict(mode="RESEARCH_ONLY", execution_allowed=False, expected=len(symbols),
                fresh=fresh, coverage=fresh/len(symbols) if symbols else None,
                unexpected=sorted(set(rows)-symbols), pairs=result)

class Regression(unittest.TestCase):
    def test_all_currencies_and_no_cap(self):
        symbols = ["T%d-%s"%(i, q) for i in range(150) for q in ("EUR","USD","USDC")]
        rows = [dict(symbol=s,region="EEA",timestamp_ms=1000,bid=1,ask=1.01) for s in symbols]
        r = audit(symbols, rows, 1000)
        self.assertEqual(r["fresh"],450)
        self.assertEqual(r["coverage"],1)
    def test_regional_symbol_aliases(self):
        rows = [dict(symbol="XRP/EUR", region="EEA", timestamp_ms=1000, bid=1, ask=1.01)]
        r = audit(["XRP-EUR", "XRP/EUR", "XPR/USD"], rows, 1000)
        self.assertEqual(r["expected"], 2)
        self.assertEqual(r["fresh"], 1)
        self.assertTrue(r["pairs"]["XRP-EUR"]["protected"])
        self.assertTrue(r["pairs"]["XPR-USD"]["protected"])
        self.assertFalse(r["execution_allowed"])
    def test_fail_closed(self):
        def row(s, **kw):
            return dict(dict(symbol=s,region="EEA",timestamp_ms=1000,bid=1,ask=1.01), **kw)
        r = audit(["XRP-EUR","XPR-USD","A-USD","B-EUR","C-USDC","D-USD","E-EUR"],
                  [row("XRP-EUR"),row("XPR-USD"),row("A-USD",bid=2),
                   row("B-EUR",timestamp_ms=-20000),row("C-USDC",region="UK"),
                   row("D-USD"),row("D-USD"),row("E-EUR",timestamp_ms=1001)],1000)
        self.assertEqual(r["fresh"],2)
        self.assertEqual([r["pairs"][s]["status"] for s in ("A-USD","B-EUR","C-USDC","D-USD","E-EUR")],
                         ["INVALID_QUOTE","STALE_OR_FUTURE","MISSING","DUPLICATE","STALE_OR_FUTURE"])
        self.assertTrue(r["pairs"]["XRP-EUR"]["protected"])
        self.assertTrue(r["pairs"]["XPR-USD"]["protected"])
        self.assertFalse(any(x["execution_allowed"] for x in r["pairs"].values()))


def movement(history, now_ms, tolerance_ms=10000):
    """History: validated (source_ms, mid) samples for ONE canonical EEA pair.
    No interpolation, no future samples, no alarms across missing anchors.
    """
    valid = {}
    for stamp, mid in history:
        if type(stamp) is int and stamp <= now_ms and math.isfinite(mid) and mid > 0:
            if stamp in valid and valid[stamp] != mid:
                return dict(status="CONFLICT", changes_pct={}, alarms=[], execution_allowed=False)
            valid[stamp] = mid
    changes, alarms = {}, []
    latest = max(valid, default=None)
    for minutes in (1, 5, 15):
        changes[minutes] = None
        if latest is None or now_ms-latest > tolerance_ms:
            continue
        target = latest-minutes*60000
        anchor = max((t for t in valid if t <= target), default=None)
        if anchor is None or target-anchor > tolerance_ms:
            continue
        pct = 100*(valid[latest]/valid[anchor]-1)
        if not math.isfinite(pct):
            continue
        changes[minutes] = pct
        for threshold in (1, 3, 5):
            if abs(pct)+1e-10 >= threshold:
                alarms.append((minutes, threshold, "UP" if pct > 0 else "DOWN"))
    return dict(status="RESEARCH_ONLY", changes_pct=changes, alarms=alarms,
                execution_allowed=False)

class MovementRegression(unittest.TestCase):
    def test_windows_and_thresholds(self):
        for price, direction in ((106, "UP"), (94, "DOWN")):
            r = movement([(0,100),(600000,100),(840000,100),(900000,price)],900000)
            self.assertEqual(len(r["alarms"]),9)
            self.assertTrue(all(a[2]==direction for a in r["alarms"]))
            self.assertFalse(r["execution_allowed"])
    def test_missing_stale_future_conflict(self):
        self.assertEqual(movement([(0,100),(900000,106)],900000)["changes_pct"][1],None)
        self.assertEqual(movement([(0,100),(900000,106)],920000)["alarms"],[])
        self.assertEqual(movement([(0,100),(900000,106),(900001,200)],900000)["changes_pct"][15],6.000000000000005)
        self.assertEqual(movement([(0,100),(0,101)],0)["status"],"CONFLICT")

if __name__ == "__main__":
    unittest.main()
