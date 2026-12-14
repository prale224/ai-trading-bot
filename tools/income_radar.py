"""Offline income opportunity triage. No network, account access or payments."""
import json
import sys
import math

PLATFORMS = {
    "paidwork": "HUMAN_ONLY", "jtn": "HUMAN_ONLY",
    "prolific": "HUMAN_ONLY", "swagbucks": "HUMAN_ONLY",
    "freecash": "HUMAN_ONLY", "usertesting": "HUMAN_ONLY",
    "clickworker": "VERIFY_RULES", "oneforma": "VERIFY_RULES",
    "crowdgen": "VERIFY_RULES", "outlier": "VERIFY_RULES",
    "taskmarket": "VERIFY_RULES", "freelancer": "VERIFY_RULES",
    "picfair": "PREPARE_ONLY", "kdp": "PREPARE_ONLY",
    "book bolt": "PREPARE_ONLY", "kapital rs": "RESEARCH_ONLY",
    "bookmaker": "IDENTIFY_FIRST",
    "etsy": "PREPARE_ONLY", "gumroad": "PREPARE_ONLY",
    "fiverr": "VERIFY_RULES", "shopify": "PREPARE_ONLY",
    "youtube": "PREPARE_ONLY", "ebookmaker.ai": "VERIFY_RULES",
}

def rank(rows):
    results = []
    for row in rows:
        platform = str(row.get("platform", "")).strip().lower()
        mode = PLATFORMS.get(platform, "VERIFY_RULES")
        status = "UNVERIFIED"
        try:
            reward = float(row["reward"])
            minutes = float(row["minutes"])
            cost = float(row.get("cost", 0))
            if not all(math.isfinite(x) for x in (reward, minutes, cost)) or minutes <= 0 or reward < 0 or cost < 0:
                raise ValueError()
            rate = round((reward-cost)*60/minutes, 2)
            if "cost" not in row:
                status = "COST_UNKNOWN"
            elif cost > 0:
                status = "BLOCKED_COST"
            elif reward <= 0:
                status = "NO_REWARD"
        except (KeyError, ValueError, TypeError):
            rate = None
            status = "INVALID_ESTIMATE"
        results.append({"platform": platform, "mode": mode,
                        "currency": row.get("currency", "UNKNOWN"),
                        "estimated_hourly_net": rate,
                        "status": status, "execution": "DISABLED"})
    return sorted(results, key=lambda x: (x["status"] != "UNVERIFIED", x["currency"], -(x["estimated_hourly_net"] if x["estimated_hourly_net"] is not None else -1e99)))

if __name__ == "__main__":
    if "--self-test" in sys.argv:
        r = rank([{"platform":"paidwork","reward":0.9,"minutes":10,"currency":"USD"}])
        assert r[0]["estimated_hourly_net"] == 5.4
        assert r[0]["mode"] == "HUMAN_ONLY"
        assert r[0]["execution"] == "DISABLED"
        cases = rank([
            {"platform":"etsy","reward":100,"minutes":10,"cost":1},
            {"platform":"gumroad","reward":5,"minutes":10,"cost":0},
            {"platform":"fiverr","reward":100,"minutes":10},
            {"platform":"youtube","reward":0,"minutes":10,"cost":0},
            {"platform":"shopify","reward":10,"minutes":0,"cost":0},
        ])
        assert cases[0]["platform"] == "gumroad"
        assert {x["platform"]: x["status"] for x in cases} == {
            "etsy":"BLOCKED_COST", "gumroad":"UNVERIFIED",
            "fiverr":"COST_UNKNOWN", "youtube":"NO_REWARD",
            "shopify":"INVALID_ESTIMATE"}
        assert all(x["execution"] == "DISABLED" for x in cases)
        print("PASS")
    else:
        print(json.dumps(rank(json.load(sys.stdin)), ensure_ascii=False, indent=2))
