"""Research-only inventory adapter. No network or execution side effects."""
from yarvis_market_radar import scan, positive
import unittest

def scan_market(state, symbols, quotes, now_ms, inventory_ms):
    """symbols: complete authoritative snapshot, not filtered candidates."""
    if symbols is None or not positive(inventory_ms) or not 0 <= now_ms-inventory_ms <= 300000:
        return dict(mode="RESEARCH_ONLY", inventory_status="UNAVAILABLE_OR_STALE",
                    coverage=None, rows={}, execution_allowed=False)
    inventory = list(symbols) if isinstance(symbols, (list, tuple, set)) else []
    if not inventory or any(not isinstance(s,str) or len(s.split("-")) != 2 or not all(s.split("-")) for s in inventory):
        return dict(mode="RESEARCH_ONLY", inventory_status="INVALID",
                    coverage=None, rows={}, execution_allowed=False)
    if not isinstance(quotes, dict):
        return dict(mode="RESEARCH_ONLY", inventory_status="FRESH",
                    quote_status="INVALID_BATCH", coverage=None, rows={}, execution_allowed=False)
    inventory = sorted(set(inventory))
    out = scan(state, inventory, quotes, now_ms)
    out.update(inventory_status="FRESH", inventory_age_ms=now_ms-inventory_ms,
               execution_allowed=False, quote_currencies=sorted({s.split("-")[1] for s in inventory}))
    for symbol,row in out["rows"].items():
        row["rejection_reason"] = "PROTECTED" if row["protected"] else (
            row["status"] if row["status"] != "FRESH" else "RESEARCH_ONLY")
        raw = quotes.get(symbol)
        q = raw if isinstance(raw, dict) else {}
        depth = min(q["bid"]*q["bid_size"], q["ask"]*q["ask_size"]) if (
            row["status"] == "FRESH" and all(positive(q.get(k)) for k in ("bid_size","ask_size"))) else None
        row["top_book_quote_depth"] = depth if positive(depth) else None
    return out

class InventoryTests(unittest.TestCase):
    def test_full_inventory(self):
        t=1000000
        symbols=["A-EUR","B-USDC","XPR-USD"]+["Z%d-GBP"%i for i in range(500)]
        q=dict(bid=100,ask=101,timestamp_ms=t,bid_size=2,ask_size=3)
        out=scan_market({},symbols,{"A-EUR":q},t,t)
        self.assertEqual(out["total"],503)
        self.assertEqual(out["counts"]["MISSING"],502)
        self.assertEqual(out["rows"]["A-EUR"]["top_book_quote_depth"],200)
        self.assertEqual(out["rows"]["XPR-USD"]["rejection_reason"],"PROTECTED")
        self.assertFalse(out["execution_allowed"])
    def test_malformed_inventory_fails_closed(self):
        for symbols in (["A-EUR", 42], ["A-EUR", {}], "A-EUR", ["A-EUR", None]):
            state = {}
            out = scan_market(state, symbols, {}, 1000000, 1000000)
            self.assertEqual(out["inventory_status"], "INVALID")
            self.assertFalse(out["execution_allowed"])
            self.assertEqual(state, {})
    def test_invalid_quote_isolated(self):
        t=1000000
        out=scan_market({},["A-EUR","B-USD","C-USDC"],
                        {"A-EUR":[1],"B-USD":dict(bid=2,ask=2,timestamp_ms=t)},t,t)
        self.assertEqual(out["rows"]["A-EUR"]["status"],"INVALID_QUOTE")
        self.assertIsNone(out["rows"]["A-EUR"]["top_book_quote_depth"])
        self.assertEqual(out["rows"]["B-USD"]["status"],"FRESH")
        self.assertEqual(out["rows"]["C-USDC"]["status"],"MISSING")
        self.assertFalse(out["execution_allowed"])
    def test_invalid_batch_preserves_history(self):
        state = {}
        t = 1000000
        scan_market(state, ["A-EUR"], {"A-EUR": dict(bid=1,ask=1,timestamp_ms=t)}, t,t)
        before = repr(state)
        out = scan_market(state, ["B-USD"], None, t,t)
        self.assertEqual(out["quote_status"], "INVALID_BATCH")
        self.assertIsNone(out["coverage"])
        self.assertEqual(repr(state), before)
        self.assertFalse(out["execution_allowed"])

    def test_depth_overflow_is_json_safe(self):
        import json
        t = 1000000
        q = dict(bid=1e308,ask=1e308,bid_size=1e308,ask_size=1e308,timestamp_ms=t)
        out = scan_market({}, ["A-EUR","B-USDC"], {"A-EUR":q}, t,t)
        self.assertIsNone(out["rows"]["A-EUR"]["top_book_quote_depth"])
        self.assertEqual(out["rows"]["B-USDC"]["status"], "MISSING")
        json.dumps(out, allow_nan=False)

    def test_stale_inventory(self):
        state={}
        out=scan_market(state,["A-EUR"],{},1000000,1)
        self.assertIsNone(out["coverage"])
        self.assertFalse(out["execution_allowed"])
        self.assertEqual(state,{})
    def test_dynamic_inventory(self):
        state={}
        t=1000000
        def q(p,ts): return dict(bid=p,ask=p,timestamp_ms=ts)
        scan_market(state,["A-EUR","B-USD"],{"A-EUR":q(100,t)},t,t)
        out=scan_market(state,["A-EUR","C-USDC"],{"A-EUR":q(106,t+60000)},t+60000,t+60000)
        self.assertIn([1,5,"UP"],out["rows"]["A-EUR"]["alarms"])
        self.assertNotIn("B-USD",out["rows"])
        self.assertEqual(out["rows"]["C-USDC"]["status"],"MISSING")

if __name__ == "__main__":
    unittest.main()
