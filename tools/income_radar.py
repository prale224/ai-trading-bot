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
}

def rank(rows):
    results = []
    for row in rows:
        platform = str(row.get("platform", "")).strip().lower()
        mode = PLATFORMS.get(platform, "VERIFY_RULES")
        try:
            reward = float(row["reward"])
            minutes = float(row["minutes"])
            cost = float(row.get("cost", 0))
            if not all(math.isfinite(x) for x in (reward, minutes, cost)) or minutes <= 0 or reward < 0 or cost < 0:
                raise ValueError()
            rate = round((reward-cost)*60/minutes, 2)
        except (KeyError, ValueError, TypeError):
            rate = None
        results.append({"platform": platform, "mode": mode,
                        "currency": row.get("currency", "UNKNOWN"),
                        "estimated_hourly_net": rate,
                        "status": "UNVERIFIED", "execution": "DISABLED"})
    return sorted(results, key=lambda x: (x["currency"], -(x["estimated_hourly_net"] if x["estimated_hourly_net"] is not None else -1e99)))

if __name__ == "__main__":
    if "--self-test" in sys.argv:
        r = rank([{"platform":"paidwork","reward":0.9,"minutes":10,"currency":"USD"}])
        assert r[0]["estimated_hourly_net"] == 5.4
        assert r[0]["mode"] == "HUMAN_ONLY"
        assert r[0]["execution"] == "DISABLED"
        print("PASS")
    else:
        print(json.dumps(rank(json.load(sys.stdin)), ensure_ascii=False, indent=2))
