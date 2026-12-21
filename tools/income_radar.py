"""Offline income opportunity triage. No network, account access or payments."""
import json
import sys
import math
from decimal import Decimal, DecimalException
from datetime import date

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

def net_eur(row, *, as_of=None):
    """Explicit fees in reward currency; FX supplied by caller, never fetched."""
    required = ("reward", "minutes", "cost", "platform_fee", "withdrawal_fee", "currency")
    if any(k not in row for k in required):
        return None, "MISSING_INPUT"
    try:
        reward, minutes, cost, fee, withdrawal = (Decimal(str(row[k])) for k in required[:5])
        currency = str(row["currency"]).strip().upper()
        if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
            return None, "INVALID_ESTIMATE"
        fx = Decimal("1") if currency == "EUR" else Decimal(str(row["eur_per_unit"]))
        if not all(x.is_finite() for x in (reward, minutes, cost, fee, withdrawal, fx)) or min(reward, cost, fee, withdrawal) < 0 or minutes <= 0 or fx <= 0:
            return None, "INVALID_ESTIMATE"
        if currency != "EUR":
            try:
                fx_date = date.fromisoformat(row["fx_as_of"])
            except (KeyError, ValueError, TypeError):
                return None, "FX_DATE_UNKNOWN"
            age = ((as_of or date.today()) - fx_date).days
            if age < 0:
                return None, "FX_FUTURE"
            if age > 7:
                return None, "FX_STALE"
        net = (reward - cost - fee - withdrawal) * fx
        rate = float((net * 60 / minutes).quantize(Decimal(".01")))
        if not math.isfinite(rate):
            return None, "INVALID_ESTIMATE"
        return rate, "BLOCKED_COST" if cost > 0 else "NO_NET_REWARD" if net <= 0 else "UNVERIFIED"
    except KeyError:
        return None, "FX_UNKNOWN"
    except (DecimalException, ValueError, TypeError, OverflowError):
        return None, "INVALID_ESTIMATE"


def contest_scenario(row, hourly_eur):
    """Illustrative equal-chance scenario, not an estimated win probability."""
    if row.get("competition") != "single_winner":
        return None, "NOT_SINGLE_WINNER"
    n = row.get("other_entries")
    if type(n) is not int or n < 0:
        return None, "COMPETITION_UNKNOWN"
    if hourly_eur is None or hourly_eur <= 0:
        return None, "NET_UNKNOWN"
    return round(hourly_eur / (n + 1), 2), "EQUAL_CHANCE_SCENARIO"


def rank(rows, *, as_of=None):
    results = []
    for row in rows:
        if not isinstance(row, dict):
            results.append({"platform": "", "mode": "VERIFY_RULES", "estimated_hourly_eur": None,
                            "eur_status": "INVALID_ESTIMATE", "currency": "UNKNOWN",
                            "estimated_hourly_net": None, "status": "INVALID_ESTIMATE", "execution": "DISABLED"})
            continue
        platform = str(row.get("platform", "")).strip().lower()
        currency = str(row.get("currency", "")).strip().upper()
        if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
            currency = "UNKNOWN"
        mode = PLATFORMS.get(platform, "VERIFY_RULES")
        status = "UNVERIFIED"
        try:
            reward = float(row["reward"])
            minutes = float(row["minutes"])
            cost = float(row.get("cost", 0))
            if not all(math.isfinite(x) for x in (reward, minutes, cost)) or minutes <= 0 or reward < 0 or cost < 0:
                raise ValueError()
            rate = None
            if all(k in row for k in ("cost", "platform_fee", "withdrawal_fee")):
                fee, withdrawal = (float(row[k]) for k in ("platform_fee", "withdrawal_fee"))
                if not all(math.isfinite(x) and x >= 0 for x in (fee, withdrawal)):
                    raise ValueError()
                rate = round((reward-cost-fee-withdrawal)*60/minutes, 2)
                if not math.isfinite(rate):
                    raise ValueError()
            if "cost" not in row:
                status = "COST_UNKNOWN"
            elif cost > 0:
                status = "BLOCKED_COST"
            elif reward <= 0:
                status = "NO_REWARD"
            elif rate is None:
                status = "FEES_UNKNOWN"
            elif rate <= 0:
                status = "NO_NET_REWARD"
        except (KeyError, ValueError, TypeError, OverflowError):
            rate = None
            status = "INVALID_ESTIMATE"
        eur_rate, eur_status = net_eur(row, as_of=as_of)
        scenario, scenario_status = contest_scenario(row, eur_rate if eur_status == "UNVERIFIED" else None)
        results.append({"contest_hourly_scenario_eur": scenario, "contest_scenario_status": scenario_status,
                        "platform": platform, "mode": mode,
                        "estimated_hourly_eur": eur_rate, "eur_status": eur_status,
                        "currency": currency,
                        "estimated_hourly_net": rate,
                        "status": status, "execution": "DISABLED"})
    # Single-winner contests use an illustrative scenario, not the headline rate.
    def priority(x):
        if x["eur_status"] != "UNVERIFIED":
            return 0
        scenario = x.get("contest_hourly_scenario_eur")
        if x.get("contest_scenario_status") == "COMPETITION_UNKNOWN":
            return 0
        return scenario if scenario is not None else x["estimated_hourly_eur"]

    return sorted(results, key=lambda x: (
        x["eur_status"] != "UNVERIFIED",
        -priority(x),
        x["status"] != "UNVERIFIED", x["currency"],
        -(x["estimated_hourly_net"] if x["estimated_hourly_net"] is not None else -1e99)))

if __name__ == "__main__":
    if "--self-test" in sys.argv:
        r = rank([{"platform":"paidwork","reward":0.9,"minutes":10,"currency":"USD"}])
        assert r[0]["estimated_hourly_net"] is None
        assert r[0]["mode"] == "HUMAN_ONLY"
        assert r[0]["execution"] == "DISABLED"
        cases = rank([
            {"platform":"etsy","reward":100,"minutes":10,"cost":1},
            {"platform":"gumroad","reward":5,"minutes":10,"cost":0},
            {"platform":"fiverr","reward":100,"minutes":10},
            {"platform":"youtube","reward":0,"minutes":10,"cost":0},
            {"platform":"shopify","reward":10,"minutes":0,"cost":0},
        ])
        assert next(x for x in cases if x["platform"] == "gumroad")["estimated_hourly_net"] is None
        assert {x["platform"]: x["status"] for x in cases} == {
            "etsy":"BLOCKED_COST", "gumroad":"FEES_UNKNOWN",
            "fiverr":"COST_UNKNOWN", "youtube":"NO_REWARD",
            "shopify":"INVALID_ESTIMATE"}
        assert all(x["execution"] == "DISABLED" for x in cases)
        base = dict(reward=10, minutes=30, cost=0, platform_fee=2, withdrawal_fee=1, currency="EUR")
        assert net_eur(base) == (14.0, "UNVERIFIED")
        assert net_eur(dict(base, cost=1))[1] == "BLOCKED_COST"
        assert net_eur(dict(base, currency="USD"))[1] == "FX_UNKNOWN"
        assert net_eur(dict(base, currency="USD", eur_per_unit=.9))[1] == "FX_DATE_UNKNOWN"
        assert net_eur(dict(base, currency="USD", eur_per_unit=.9, fx_as_of=date.today().isoformat())) == (12.6, "UNVERIFIED")
        assert net_eur(dict(base, platform_fee=11))[1] == "NO_NET_REWARD"
        assert net_eur(dict(base, minutes=0))[1] == "INVALID_ESTIMATE"
        assert net_eur(dict(base, reward="NaN"))[1] == "INVALID_ESTIMATE"
        assert net_eur({k:v for k,v in base.items() if k != "withdrawal_fee"})[1] == "MISSING_INPUT"
        assert rank([base])[0]["estimated_hourly_eur"] == 14.0
        comparable = rank([
            dict(base, platform="fiverr", reward=20, platform_fee=19),
            dict(base, platform="gumroad"),
            dict(base, platform="etsy", reward=100, cost=1),
            dict(base, platform="paidwork", currency="USD", eur_per_unit=.9, fx_as_of=date.today().isoformat()),
        ])
        assert [x["platform"] for x in comparable[:2]] == ["gumroad", "paidwork"]
        assert comparable[2]["eur_status"] != "UNVERIFIED"
        fx = dict(base, currency="USD", eur_per_unit=.9, fx_as_of="2026-12-14")
        assert net_eur(fx, as_of=date(2026, 12, 21))[1] == "UNVERIFIED"
        assert net_eur(fx, as_of=date(2026, 12, 22))[1] == "FX_STALE"
        assert net_eur(fx, as_of=date(2026, 12, 13))[1] == "FX_FUTURE"
        assert rank([fx], as_of=date(2026, 12, 22))[0]["eur_status"] == "FX_STALE"
        assert rank([base])[0]["estimated_hourly_net"] == 14.0
        assert rank([dict(base, platform_fee=11)])[0]["status"] == "NO_NET_REWARD"
        assert rank([dict(base, platform_fee=-1)])[0]["estimated_hourly_net"] is None
        assert rank([{k:v for k,v in base.items() if k != "withdrawal_fee"}])[0]["status"] == "FEES_UNKNOWN"
        malformed = rank([dict(base, currency=None), dict(base, currency=123),
                          dict(base, currency=["EUR"]), dict(base, currency=" eur "), None])
        assert len(malformed) == 5
        assert malformed[0]["currency"] == "EUR"
        assert all(x["currency"] == "UNKNOWN" for x in malformed[1:])
        assert all(x["execution"] == "DISABLED" for x in malformed)
        assert contest_scenario(dict(competition="single_winner", other_entries=9), 20) == (2.0, "EQUAL_CHANCE_SCENARIO")
        assert contest_scenario(dict(competition="single_winner", other_entries=-1), 20)[0] is None
        assert contest_scenario(dict(competition="single_winner", other_entries=True), 20)[0] is None
        assert contest_scenario(dict(competition="multi_winner", other_entries=9), 20)[0] is None
        assert rank([dict(base, competition="single_winner", other_entries=6)])[0]["contest_hourly_scenario_eur"] == 2.0
        ranked = rank([dict(base, platform="taskmarket", reward=100, competition="single_winner", other_entries=99), dict(base, platform="gumroad")])
        assert ranked[0]["platform"] == "gumroad"
        unknown = rank([dict(base, platform="taskmarket", reward=10000, competition="single_winner"), dict(base, platform="gumroad")])
        assert unknown[0]["platform"] == "gumroad"
        assert unknown[1]["contest_scenario_status"] == "COMPETITION_UNKNOWN"
        print("PASS")
    else:
        print(json.dumps(rank(json.load(sys.stdin)), ensure_ascii=False, indent=2))
