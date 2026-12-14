"""Pure research radar: consumes existing snapshots, never requests or trades."""
import math
import unittest

def positive(x):
    if type(x) not in (int, float):
        return False
    try:
        return math.isfinite(x) and x > 0
    except OverflowError:
        return False

def scan(state, inventory, quotes, now_ms):
    """Inventory is authoritative; quotes require source timestamp_ms.
    Volume is optional comparable interval volume, not rolling 24h volume.
    State is JSON serializable. Caller owns persistence and polling limits.
    """
    history = state.setdefault("radar_history", {})
    rows = {}
    for symbol in list(history):
        history[symbol] = [p for p in history[symbol] if now_ms-1020000 <= p[0] <= now_ms]
        if not history[symbol]:
            del history[symbol]
    for symbol in sorted(set(inventory)):
        raw = quotes.get(symbol)
        malformed = raw is not None and not isinstance(raw, dict)
        r = raw if isinstance(raw, dict) else {}
        ts = r.get("timestamp_ms")
        age = now_ms-ts if positive(ts) else None
        bid, ask = r.get("bid"), r.get("ask")
        protected = any(asset.upper() in ("XRP", "XPR") for asset in symbol.split("-"))
        row = dict(age_ms=age, protected=protected, alarms=[], changes={},
                   relative_volume=None, spread_bps=None,
                   quote_volume_24h=r.get("quote_volume_24h") if positive(r.get("quote_volume_24h")) else None)
        rows[symbol] = row
        if malformed:
            row["status"]="INVALID_QUOTE"
        elif not r:
            row["status"]="MISSING"
        elif age is None or not 0 <= age <= 90000:
            row["status"]="STALE_OR_UNKNOWN"
        elif not (positive(bid) and positive(ask) and bid <= ask):
            row["status"]="INVALID_QUOTE"
        else:
            row["status"]="FRESH"
            mid=bid+(ask-bid)/2
            row["spread_bps"]=10000*((ask-bid)/mid)
            h=history.setdefault(symbol, [])
            h[:]=[p for p in h if now_ms-1020000 <= p[0] <= now_ms]
            is_new = not h or ts > h[-1][0]
            row["new_sample"] = False
            if not is_new:
                row["status"] = ("INVALID_QUOTE" if ts == h[-1][0] and mid != h[-1][1]
                                 else "FRESH" if ts == h[-1][0] else "STALE_OR_UNKNOWN")
                row["sample_reason"] = "DUPLICATE_OR_OUT_OF_ORDER"
                row["paper_gate"] = "PROTECTED" if protected else "NOT_EVALUATED"
                continue
            if is_new:
                row["new_sample"] = True
                v=r.get("interval_volume")
                h.append([ts,mid,v if positive(v) else None])
            for m in (1,5,15):
                target=ts-m*60000
                candidates=[p for p in h if target-15000 <= p[0] <= target]
                change=100*(mid/candidates[-1][1]-1) if candidates else None
                if change is not None and not math.isfinite(change):
                    change=None
                row["changes"][str(m)]=change
                if is_new and change is not None:
                    for threshold in (1,3,5):
                        if abs(change)>=threshold or math.isclose(abs(change), threshold, rel_tol=0, abs_tol=1e-10):
                            row["alarms"].append([m,threshold,"UP" if change>0 else "DOWN"])
            prior=[p[2] for p in h if p[0]<ts and p[2] is not None]
            v=r.get("interval_volume")
            if prior and positive(v):
                scale=max(prior)
                mean=scale*(sum(p/scale for p in prior)/len(prior))
                ratio=v/mean if mean else None
                row["relative_volume"]=ratio if ratio is not None and math.isfinite(ratio) else None
        row["paper_gate"]="PROTECTED" if protected else "NOT_EVALUATED"
    for symbol in list(history):
        if symbol not in rows:
            del history[symbol]
    counts={k:sum(r["status"]==k for r in rows.values()) for k in
            ("FRESH","MISSING","STALE_OR_UNKNOWN","INVALID_QUOTE")}
    return dict(mode="RESEARCH_ONLY",execution_allowed=False,as_of_ms=now_ms,total=len(rows),
                coverage=counts["FRESH"]/len(rows) if rows else None,
                new_sample_coverage=sum(r.get("new_sample", False) for r in rows.values())/len(rows) if rows else None,
                counts=counts,rows=rows)

class RadarTests(unittest.TestCase):
    def test_raw_scan_never_authorizes_execution(self):
        t = 100000000
        for symbols in ([], ["A-EUR", "XRP-USD"]):
            q = dict(bid=100, ask=100, timestamp_ms=t)
            out = scan({}, symbols, {s: q for s in symbols}, t)
            self.assertIs(out["execution_allowed"], False)
            self.assertEqual(out["mode"], "RESEARCH_ONLY")

    def test_inventory_and_moves(self):
        state={}
        t=100000000
        symbols=["A-EUR","B-USD","C-USDC","XRP-EUR"]+["Z%d-GBP"%i for i in range(300)]
        def q(p,ts): return dict(bid=p,ask=p,timestamp_ms=ts,interval_volume=10)
        scan(state,symbols,{"A-EUR":q(100,t),"B-USD":q(100,t)},t)
        out=scan(state,symbols,{"A-EUR":q(106,t+60000),"B-USD":q(94,t+60000),
                 "C-USDC":q(100,t-100000),"XRP-EUR":q(100,t+60000)},t+60000)
        self.assertEqual(out["total"],304)
        self.assertEqual(out["counts"],dict(FRESH=3,MISSING=300,STALE_OR_UNKNOWN=1,INVALID_QUOTE=0))
        self.assertIn([1,5,"UP"],out["rows"]["A-EUR"]["alarms"])
        self.assertIn([1,5,"DOWN"],out["rows"]["B-USD"]["alarms"])
        self.assertEqual(out["rows"]["XRP-EUR"]["paper_gate"],"PROTECTED")
        self.assertIsNone(out["rows"]["A-EUR"]["changes"]["15"])
        scan(state,symbols,{"A-EUR":q(110,t+300000)},t+300000)
        out=scan(state,symbols,{"A-EUR":q(120,t+900000)},t+900000)
        self.assertAlmostEqual(out["rows"]["A-EUR"]["changes"]["15"],20)

    def test_duplicate_and_out_of_order_after_restart(self):
        import json
        t = 100000000
        state = {}
        def q(p, ts): return dict(bid=p, ask=p, timestamp_ms=ts)
        scan(state, ["A-EUR"], {"A-EUR": q(100,t)}, t)
        out = scan(state, ["A-EUR"], {"A-EUR": q(106,t+60000)}, t+60000)
        self.assertIn([1,5,"UP"], out["rows"]["A-EUR"]["alarms"])
        state = json.loads(json.dumps(state))
        for ts in (t+60000, t+59000):
            out = scan(state, ["A-EUR"], {"A-EUR": q(106,ts)}, t+61000)
            self.assertEqual(out["rows"]["A-EUR"]["alarms"], [])
            self.assertFalse(out["rows"]["A-EUR"]["new_sample"])
            self.assertEqual(out["coverage"], 1 if ts == t+60000 else 0)
            self.assertEqual(out["new_sample_coverage"], 0)
        self.assertEqual(len(state["radar_history"]["A-EUR"]), 2)

    def test_replayed_quote_is_fresh_but_not_new(self):
        t = 100000000
        state = {}
        symbols = ["A-EUR", "B-GBP", "XPR-USDC"]
        q = dict(bid=100, ask=100, timestamp_ms=t)
        scan(state, symbols, {"A-EUR": q, "XPR-USDC": q}, t)
        out = scan(state, symbols, {"A-EUR": q, "XPR-USDC": q,
                   "B-GBP": dict(bid=2, ask=2, timestamp_ms=t+1000)}, t+1000)
        self.assertAlmostEqual(out["coverage"], 1)
        self.assertAlmostEqual(out["new_sample_coverage"], 1/3)
        self.assertEqual(out["rows"]["A-EUR"]["changes"], {})
        self.assertEqual(out["rows"]["XPR-USDC"]["paper_gate"], "PROTECTED")
        self.assertEqual(out["rows"]["A-EUR"]["sample_reason"], "DUPLICATE_OR_OUT_OF_ORDER")
        self.assertFalse(positive(True))

    def test_conflicting_replay_does_not_count_as_fresh(self):
        t = 100000000
        state = {}
        scan(state, ["A-EUR"], {"A-EUR": dict(bid=100,ask=100,timestamp_ms=t)}, t)
        out = scan(state, ["A-EUR"], {"A-EUR": dict(bid=110,ask=110,timestamp_ms=t)}, t+1000)
        self.assertEqual(out["rows"]["A-EUR"]["status"], "INVALID_QUOTE")
        self.assertEqual(out["coverage"], 0)
        self.assertEqual(out["rows"]["A-EUR"]["alarms"], [])
        self.assertEqual(state["radar_history"]["A-EUR"], [[t,100,None]])

    def test_extreme_finite_prices_do_not_overflow_mid_or_alarm(self):
        t = 100000000
        state = {}
        scan(state, ["A-EUR"], {"A-EUR": dict(bid=1e-300,ask=1e-300,timestamp_ms=t)}, t)
        out = scan(state, ["A-EUR"], {"A-EUR": dict(bid=1e308,ask=1e308,timestamp_ms=t+60000)}, t+60000)
        self.assertEqual(out["rows"]["A-EUR"]["spread_bps"], 0)
        self.assertIsNone(out["rows"]["A-EUR"]["changes"]["1"])
        self.assertEqual(out["rows"]["A-EUR"]["alarms"], [])
        self.assertTrue(math.isfinite(state["radar_history"]["A-EUR"][-1][1]))

    def test_subnormal_prices_and_extreme_volume(self):
        t = 100000000
        state = {}
        symbols = ["A-EUR", "B-USDC"]
        def q(p, v, ts):
            return dict(bid=p, ask=p, interval_volume=v, timestamp_ms=ts)
        for offset in (0, 1000):
            scan(state, symbols, {"A-EUR": q(5e-324, 1e308, t+offset),
                                  "B-USDC": q(1, 1e-300, t+offset)}, t+offset)
        out = scan(state, symbols, {"A-EUR": q(5e-324, 1e308, t+60000),
                                    "B-USDC": q(1, 1e308, t+60000)}, t+60000)
        self.assertEqual(out["coverage"], 1)
        self.assertEqual(out["rows"]["A-EUR"]["spread_bps"], 0)
        self.assertEqual(out["rows"]["A-EUR"]["relative_volume"], 1)
        self.assertIsNone(out["rows"]["B-USDC"]["relative_volume"])
        self.assertEqual(out["rows"]["A-EUR"]["alarms"], [])

    def test_oversized_integer_does_not_abort_market_scan(self):
        t = 100000000
        huge = 10**400
        symbols = ["A-EUR", "B-USD", "C-USDC"]
        quotes = {"A-EUR": dict(bid=huge, ask=huge, timestamp_ms=t),
                  "B-USD": dict(bid=1, ask=1, timestamp_ms=huge),
                  "C-USDC": dict(bid=2, ask=2, timestamp_ms=t, interval_volume=huge)}
        out = scan({}, symbols, quotes, t)
        self.assertEqual(out["counts"], dict(FRESH=1, MISSING=0,
                             STALE_OR_UNKNOWN=1, INVALID_QUOTE=1))
        self.assertAlmostEqual(out["coverage"], 1/3)
        self.assertIsNone(out["rows"]["C-USDC"]["relative_volume"])

    def test_invalid_liquidity_is_json_safe(self):
        import json
        t = 100000000
        symbols = ["A-EUR", "B-USD", "C-USDC", "D-GBP"]
        quotes = {s: dict(bid=1, ask=1, timestamp_ms=t, quote_volume_24h=v)
                  for s, v in zip(symbols, [float("nan"), float("inf"), -1, 100])}
        out = scan({}, symbols, quotes, t)
        self.assertEqual(out["coverage"], 1)
        self.assertEqual([out["rows"][s]["quote_volume_24h"] for s in symbols],
                         [None, None, None, 100])
        json.dumps(out, allow_nan=False)

    def test_bad_quote_and_expired_history(self):
        t = 100000000
        state = {}
        scan(state, ["A-EUR"], {"A-EUR": dict(bid=100,ask=100,timestamp_ms=t)}, t)
        out = scan(state, ["A-EUR","B-USD"], {"A-EUR": [1], "B-USD": dict(bid=2,ask=2,timestamp_ms=t+1100000)}, t+1100000)
        self.assertEqual(out["rows"]["A-EUR"]["status"], "INVALID_QUOTE")
        self.assertEqual(out["rows"]["B-USD"]["status"], "FRESH")
        self.assertNotIn("A-EUR", state["radar_history"])

    def test_no_alarm_from_wrong_window(self):
        t = 100000000
        state = {}
        scan(state, ["A-EUR"], {"A-EUR": dict(bid=100,ask=100,timestamp_ms=t)}, t)
        out = scan(state, ["A-EUR"], {"A-EUR": dict(bid=110,ask=110,timestamp_ms=t+100000)}, t+100000)
        self.assertIsNone(out["rows"]["A-EUR"]["changes"]["1"])
        self.assertEqual(out["rows"]["A-EUR"]["alarms"], [])

def safe_depth(q):
    try:
        bid_depth = q["bid"] * q["bid_size"]
        ask_depth = q["ask"] * q["ask_size"]
        return min(bid_depth, ask_depth) if positive(bid_depth) and positive(ask_depth) else None
    except (OverflowError, TypeError, KeyError):
        return None


def scan_verified_inventory(state, inventory, quotes, now_ms, inventory_timestamp_ms,
                            inventory_complete=False, max_inventory_age_ms=300000):
    """Fail closed on incomplete discovery; preserve history on discovery failure.
    Completeness must be asserted by the caller after all exchange pages arrive.
    """
    previous = state.get("radar_last_scan_ms")
    if not positive(now_ms) or (previous is not None and
            (not positive(previous) or now_ms < previous)):
        return dict(mode="RESEARCH_ONLY", inventory_status="UNVERIFIED",
                    clock_status="INVALID_OR_ROLLBACK", total=None, coverage=None,
                    new_sample_coverage=None, rows={}, paper_gate="BLOCKED",
                    execution_allowed=False)
    age = now_ms-inventory_timestamp_ms if positive(inventory_timestamp_ms) else None
    if not positive(max_inventory_age_ms):
        return dict(mode="RESEARCH_ONLY", inventory_status="UNVERIFIED",
                    inventory_age_ms=age, total=None, coverage=None,
                    new_sample_coverage=None, rows={}, paper_gate="BLOCKED",
                    execution_allowed=False, inventory_reason="INVALID_MAX_AGE")
    valid = (inventory_complete is True and age is not None
             and 0 <= age <= max_inventory_age_ms
             and isinstance(inventory, (list, tuple, set))
             and bool(inventory)
             and all(isinstance(s, str) and s.count("-") == 1
                     and all(s.split("-")) and s == s.upper()
                     and not any(ch.isspace() for ch in s) for s in inventory))
    if not valid:
        return dict(mode="RESEARCH_ONLY", inventory_status="UNVERIFIED",
                    inventory_age_ms=age, total=None, coverage=None,
                    new_sample_coverage=None, rows={}, paper_gate="BLOCKED",
                    execution_allowed=False)
    if not isinstance(quotes, dict) or any(not isinstance(k, str) for k in quotes):
        return dict(mode="RESEARCH_ONLY", inventory_status="VERIFIED_BY_CALLER",
                    inventory_age_ms=age, quote_status="INVALID_BATCH",
                    total=len(set(inventory)), coverage=None,
                    new_sample_coverage=None, rows={}, paper_gate="BLOCKED",
                    execution_allowed=False)
    out = scan(state, inventory, quotes, now_ms)
    state["radar_last_scan_ms"] = now_ms
    out["execution_allowed"] = False
    out["inventory_status"] = "VERIFIED_BY_CALLER"
    out["inventory_age_ms"] = age
    out["unexpected_quote_symbols"] = sorted(set(quotes)-set(inventory))
    out["quote_currency_counts"] = {}
    out["quote_currency_coverage"] = {}
    for symbol, row in out["rows"].items():
        raw = quotes.get(symbol)
        q = raw if isinstance(raw, dict) else {}
        depth = safe_depth(q) if (
            row["status"] == "FRESH" and all(positive(q.get(k)) for k in ("bid_size","ask_size"))) else None
        row["top_book_quote_depth"] = depth if positive(depth) else None
        row["liquidity_status"] = ("AVAILABLE" if row["top_book_quote_depth"] is not None
                                   else "UNKNOWN_OR_INVALID")
        row["volume_status"] = ("AVAILABLE" if row["relative_volume"] is not None
                                else "UNKNOWN_OR_INSUFFICIENT_HISTORY")
        row["rejection_reason"] = "PROTECTED" if row["protected"] else (
            row["status"] if row["status"] != "FRESH" else "RESEARCH_ONLY")
        currency = symbol.split("-")[1]
        out["quote_currency_counts"][currency] = out["quote_currency_counts"].get(currency, 0)+1
        bucket = out["quote_currency_coverage"].setdefault(currency, dict(total=0, fresh=0, new=0))
        bucket["total"] += 1
        bucket["fresh"] += int(row["status"] == "FRESH")
        bucket["new"] += int(row.get("new_sample", False))
    for bucket in out["quote_currency_coverage"].values():
        bucket["coverage"] = bucket["fresh"] / bucket["total"]
        bucket["new_sample_coverage"] = bucket["new"] / bucket["total"]
    return out


class VerifiedInventoryTests(unittest.TestCase):
    def test_invalid_inventory_age_configuration_fails_closed(self):
        t = 100000000
        state = {}
        q = dict(bid=100, ask=100, timestamp_ms=t)
        scan_verified_inventory(state, ["A-EUR"], {"A-EUR": q}, t,t,True)
        before = repr(state)
        for limit in (None, True, 0, -1, float("inf"), float("nan"), "300000"):
            out = scan_verified_inventory(state, ["B-USD"], {}, t,t,True,limit)
            self.assertEqual(out["inventory_reason"], "INVALID_MAX_AGE")
            self.assertFalse(out["execution_allowed"])
            self.assertEqual(repr(state), before)

    def test_exact_alarm_boundaries_across_market(self):
        t = 100000000
        state = {}
        prices = {"A-EUR": 101, "B-USD": 97, "C-USDC": 105, "D-GBP": 100.99}
        def quotes(values, ts):
            return {s: dict(bid=p, ask=p, timestamp_ms=ts) for s,p in values.items()}
        scan_verified_inventory(state, list(prices), quotes(dict.fromkeys(prices,100),t), t,t,True)
        out = scan_verified_inventory(state, list(prices), quotes(prices,t+60000), t+60000,t,True)
        for s, threshold, direction in (("A-EUR",1,"UP"),("B-USD",3,"DOWN"),("C-USDC",5,"UP")):
            self.assertIn([1,threshold,direction], out["rows"][s]["alarms"])
        self.assertEqual(out["rows"]["D-GBP"]["alarms"], [])
        self.assertFalse(out["execution_allowed"])

    def test_one_sided_depth_overflow_is_unknown(self):
        t = 100000000
        q = dict(bid=1, ask=1e308, bid_size=2, ask_size=1e308, timestamp_ms=t)
        out = scan_verified_inventory({}, ["A-EUR"], {"A-EUR": q}, t,t,True)
        self.assertIsNone(out["rows"]["A-EUR"]["top_book_quote_depth"])
        self.assertEqual(out["rows"]["A-EUR"]["liquidity_status"], "UNKNOWN_OR_INVALID")
        self.assertFalse(out["execution_allowed"])

    def test_clock_rollback_after_restart_preserves_history(self):
        import json
        t = 100000000
        state = {}
        q = dict(bid=100, ask=100, timestamp_ms=t)
        scan_verified_inventory(state, ["A-EUR"], {"A-EUR": q}, t,t,True)
        state = json.loads(json.dumps(state))
        before = repr(state)
        for now in (t-1, float("nan"), 0):
            out = scan_verified_inventory(state, ["B-USD"], {}, now,t,True)
            self.assertEqual(out["clock_status"], "INVALID_OR_ROLLBACK")
            self.assertFalse(out["execution_allowed"])
            self.assertEqual(repr(state), before)
        out = scan_verified_inventory(state, ["A-EUR"], {"A-EUR": q}, t+1,t,True)
        self.assertEqual(out["coverage"], 1)
        self.assertEqual(out["new_sample_coverage"], 0)

    def test_inventory_aliases_fail_closed(self):
        t = 100000000
        state = {}
        q = dict(bid=100, ask=100, timestamp_ms=t)
        scan_verified_inventory(state, ["A-EUR"], {"A-EUR": q}, t,t,True)
        before = repr(state)
        for symbols in (["A-EUR", "a-eur"], ["XRP -EUR"], ["A- USD"]):
            out = scan_verified_inventory(state, symbols, {}, t,t,True)
            self.assertEqual(out["inventory_status"], "UNVERIFIED")
            self.assertFalse(out["execution_allowed"])
            self.assertEqual(repr(state), before)

    def test_currency_coverage_exposes_missing_market_segment(self):
        t = 100000000
        q = dict(bid=100, ask=101, timestamp_ms=t)
        state = {}
        symbols = ["A-EUR", "B-EUR", "C-USD", "D-USDC"]
        out = scan_verified_inventory(state, symbols, {"A-EUR": q, "D-USDC": q}, t,t,True)
        self.assertEqual(out["quote_currency_coverage"]["EUR"]["coverage"], 0.5)
        self.assertEqual(out["quote_currency_coverage"]["USD"]["coverage"], 0)
        self.assertEqual(out["quote_currency_coverage"]["USDC"]["new_sample_coverage"], 1)
        out = scan_verified_inventory(state, symbols, {"D-USDC": q}, t+1000,t,True)
        self.assertEqual(out["quote_currency_coverage"]["USDC"]["coverage"], 1)
        self.assertEqual(out["quote_currency_coverage"]["USDC"]["new_sample_coverage"], 0)
        self.assertFalse(out["execution_allowed"])

    def test_missing_depth_and_volume_are_explicit(self):
        t = 100000000
        q = dict(bid=100, ask=101, timestamp_ms=t)
        out = scan_verified_inventory({}, ["A-EUR", "B-USD"], {"A-EUR": q}, t,t,True)
        for row in out["rows"].values():
            self.assertEqual(row["liquidity_status"], "UNKNOWN_OR_INVALID")
            self.assertEqual(row["volume_status"], "UNKNOWN_OR_INSUFFICIENT_HISTORY")
        self.assertFalse(out["execution_allowed"])

    def test_verified_depth_and_rejection(self):
        t = 100000000
        q = dict(bid=100, ask=101, bid_size=2, ask_size=3, timestamp_ms=t)
        out = scan_verified_inventory({}, ["A-EUR","B-USD","XRP-USDC"], {"A-EUR":q}, t,t,True)
        self.assertEqual(out["rows"]["A-EUR"]["top_book_quote_depth"], 200)
        self.assertEqual(out["rows"]["B-USD"]["rejection_reason"], "MISSING")
        self.assertEqual(out["rows"]["XRP-USDC"]["rejection_reason"], "PROTECTED")
        self.assertFalse(scan_verified_inventory({}, [], {}, t,t,False)["execution_allowed"])

    def test_invalid_batch_preserves_verified_history(self):
        t = 100000000
        state = {}
        q = dict(bid=100, ask=100, timestamp_ms=t)
        scan_verified_inventory(state, ["A-EUR"], {"A-EUR": q}, t, t, True)
        before = repr(state)
        for batch in (None, [], {1: q}):
            out = scan_verified_inventory(state, ["B-USD"], batch, t, t, True)
            self.assertEqual(out["quote_status"], "INVALID_BATCH")
            self.assertIsNone(out["coverage"])
            self.assertFalse(out["execution_allowed"])
            self.assertEqual(repr(state), before)
        out = scan_verified_inventory(state, ["A-EUR"], {}, t, t, True)
        self.assertEqual(out["counts"]["MISSING"], 1)
        self.assertFalse(out["execution_allowed"])

    def test_protected_assets_on_either_side(self):
        t = 100000000
        symbols = ["XRP-EUR", "BTC-XRP", "ETH-XPR", "XPR-USD", "SOL-EUR"]
        q = dict(bid=100, ask=100, timestamp_ms=t)
        out = scan_verified_inventory({}, symbols, {s: q for s in symbols}, t, t, True)
        for symbol in symbols[:-1]:
            self.assertEqual(out["rows"][symbol]["paper_gate"], "PROTECTED")
        self.assertEqual(out["rows"]["SOL-EUR"]["paper_gate"], "NOT_EVALUATED")
        self.assertEqual(out["coverage"], 1)

    def test_partial_inventory_preserves_history_and_blocks(self):
        t = 100000000
        state = {}
        q = dict(bid=100, ask=100, timestamp_ms=t)
        scan_verified_inventory(state, ["A-EUR"], {"A-EUR": q}, t, t, True)
        before = repr(state)
        for complete, stamp in ((False,t), (True,t-400000), (True,t+1)):
            out = scan_verified_inventory(state, ["B-USD"], {}, t, stamp, complete)
            self.assertEqual(out["paper_gate"], "BLOCKED")
            self.assertIsNone(out["coverage"])
            self.assertEqual(repr(state), before)

    def test_full_inventory_currency_counts_and_missing(self):
        t = 100000000
        symbols = ["A%d-EUR" % i for i in range(501)] + ["XPR-USD", "B-USDC"]
        q = dict(bid=100, ask=100, timestamp_ms=t)
        out = scan_verified_inventory({}, symbols, {"XPR-USD": q, "OTHER-GBP": q}, t, t, True)
        self.assertEqual(out["total"], 503)
        self.assertEqual(out["quote_currency_counts"], {"EUR":501,"USD":1,"USDC":1})
        self.assertEqual(out["counts"]["MISSING"], 502)
        self.assertEqual(out["unexpected_quote_symbols"], ["OTHER-GBP"])
        self.assertEqual(out["rows"]["XPR-USD"]["paper_gate"], "PROTECTED")


if __name__=="__main__":
    unittest.main()
