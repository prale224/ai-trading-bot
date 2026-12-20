"""Forward-only simulated EUR spot ladders. No broker or API access."""
import json
import math
import os

PAIRS = ("ETH-EUR", "SOL-EUR", "BTC-EUR")
COST = .0009 + .0005  # taker + assumed slippage per side
BUDGET = 25.0
CLIP = 5.0
STEP = .005


class PaperGrid:
    def __init__(self, path="/var/data/yarvis_forward_grid_v1.json"):
        self.path = path
        if os.path.exists(path):
            with open(path) as f:
                self.state = json.load(f)
        else:
            self.state = dict(start=None, stamp=0, pairs={})

    def tick(self, quotes, stamp, now):
        data = self.state
        if not 0 <= now-stamp <= 15000 or stamp <= data["stamp"]:
            return self.report(now)
        self._advance(data, quotes, stamp)
        trials = data.setdefault("comparison_v1", {})
        for name in ("control", "rebound"):
            run = trials.setdefault(name, dict(start=None, stamp=0, pairs={},
                                               peak=0., max_drawdown=0.))
            self._advance(run, quotes, stamp, name == "rebound")
            net = self._summary(run, now)["net_eur"]
            if net is not None:
                run["peak"] = max(run["peak"], net)
                run["max_drawdown"] = max(run["max_drawdown"], run["peak"]-net)
        # Separate matched cohorts, preserving all earlier observations.
        allowed = range_candidates(data, quotes, stamp)
        for name in ("baseline", "filtered"):
            run = data.setdefault("range_v1", {}).setdefault(name, dict(
                start=None, stamp=0, pairs={}, peak=0., max_drawdown=0.))
            self._advance(run, quotes, stamp, True,
                          allowed if name == "filtered" else None)
            net = self._summary(run, now)["net_eur"]
            if net is not None:
                run["peak"] = max(run["peak"], net)
                run["max_drawdown"] = max(run["max_drawdown"], run["peak"]-net)
        with open(self.path+".tmp", "w") as f:
            json.dump(data, f, allow_nan=False)
        os.replace(self.path+".tmp", self.path)
        return self.report(now)

    @staticmethod
    def _advance(data, quotes, stamp, rebound=False, allowed=None):
        data["start"] = data["start"] or stamp
        data["stamp"] = stamp
        for symbol in PAIRS:
            q = quotes.get(symbol) or {}
            b, a = q.get("bid"), q.get("ask")
            if not all(isinstance(v, (int, float)) and math.isfinite(v)
                       for v in (a, b)) or not 0 < b <= a:
                continue
            p = data["pairs"].setdefault(symbol, dict(
                anchor=0, held={}, realized=0., cycles=0, stops=0,
                last=0, pause=0, gaps=0, resets=0))
            gap = p["last"] and stamp-p["last"] > 15000
            prev = p.get("ask", a)
            p.update(last=stamp, bid=b, ask=a)
            if rebound and (gap or a/b-1 > .0015):
                p.pop("qualified_until", None)
                p["lows"] = {}
            if gap:
                p["gaps"] += 1
            if stamp < p["pause"] or p["realized"] <= -1.25 and not p["held"]:
                continue
            tight = a/b-1 <= .0015
            if not p["anchor"]:
                if tight:
                    p["anchor"] = (a+b)/2
                continue
            ref = p["anchor"]
            stop = b <= ref*(1-6*STEP)
            for i, qty in list(p["held"].items()):
                if stop or b >= ref*(1-(int(i)-1)*STEP):
                    p["realized"] += qty*b*(1-COST)-CLIP
                    del p["held"][i]
                    p["stops" if stop else "cycles"] += 1
            if stop or gap or (not p["held"] and b >= ref*(1+STEP)):
                if not p["held"]:
                    p.pop("qualified_until", None)
                    if rebound:
                        p["lows"] = {}
                    p.update(anchor=0, pause=stamp+(900000 if stop else 0))
                    p["resets"] += 1
                continue
            if not tight or p["realized"] <= -1.25:
                continue
            if allowed is not None and symbol in allowed:
                p["qualified_until"] = stamp+60000
            if allowed is not None and (gap or stamp > p.get("qualified_until", -1)
                                        or a < prev*.992 or a < ref*.99):
                p.pop("qualified_until", None)
                p["lows"] = {}
                continue
            # One new lot at most per observation. Never borrow or average
            # through several skipped levels in one snapshot.
            for i in range(5, 0, -1):
                key = str(i)
                cash = BUDGET+p["realized"]-CLIP*len(p["held"])
                level = ref*(1-i*STEP)
                inside = ref*(1-(i+1)*STEP) < a <= level
                ready = inside and level < prev
                if rebound:
                    # Arm on a downward crossing, buy only after a 0.1%
                    # recovery inside that band. Expire after one minute.
                    lows = p.setdefault("lows", {})
                    if not inside or key in p["held"] or len(p["held"]) >= 2:
                        lows.pop(key, None)
                        continue
                    if ready:
                        lows[key] = [stamp, a]
                    if key not in lows:
                        continue
                    since, low = lows[key]
                    if stamp-since > 60000:
                        lows.pop(key)
                        continue
                    lows[key][1] = min(low, a)
                    ready = a >= low*1.001
                    if ready:
                        lows.clear()
                if ready and key not in p["held"] and cash >= CLIP:
                    p["held"][key] = CLIP/(a*(1+COST))
                    break

    @staticmethod
    def _summary(run, now):
        pairs = list(run["pairs"].values())
        valid = len(pairs) == len(PAIRS) and all(
            0 <= now-p["last"] <= 15000 for p in pairs)
        realized = sum(p["realized"] for p in pairs)
        net = realized + sum(sum(p["held"].values())*p["bid"]*(1-COST)
                             - CLIP*len(p["held"]) for p in pairs)
        return dict(start=run["start"], net_eur=round(net, 5) if valid else None,
                    realized_eur=round(realized, 5),
                    max_drawdown_eur=round(run["max_drawdown"], 5),
                    open_lots=sum(len(p["held"]) for p in pairs),
                    cycles=sum(p["cycles"] for p in pairs),
                    stops=sum(p["stops"] for p in pairs),
                    gaps=sum(p["gaps"] for p in pairs))

    def report(self, now):
        out = dict(mode="PAPER_ONLY", start=self.state["start"],
                   stamp=self.state["stamp"], budget_eur=BUDGET,
                   step_pct=STEP*100, pairs={})
        for s, p in self.state["pairs"].items():
            stale = now-p["last"] > 15000
            lots = len(p["held"])
            mark = sum(p["held"].values())*p["bid"]*(1-COST)
            net = p["realized"]+mark-lots*CLIP
            status = ("STALE" if stale else "HALTED" if p["realized"] <= -1.25
                      else "COOLDOWN" if now < p["pause"] else
                      "WAIT" if not p["anchor"] or p["ask"]/p["bid"]-1 > .0015
                      else "ACTIVE")
            out["pairs"][s] = dict(status=status, anchor=p["anchor"],
                open_lots=lots, cycles=p["cycles"], stopped_lots=p["stops"],
                realized_eur=round(p["realized"], 5), gaps=p["gaps"],
                net_eur=None if stale and lots else round(net, 5))
        out["comparison_v1"] = {
            k: self._summary(v, now)
            for k, v in self.state.get("comparison_v1", {}).items()}
        out["range_v1"] = {k: self._summary(v, now)
                           for k, v in self.state.get("range_v1", {}).items()}
        out["scanner"] = self.state.get("scanner", {})
        return out


def range_candidates(data, quotes, stamp):
    """Observe EUR quotes only. Ten minutes of contiguous tight prices.
    Screening outside PAIRS is informational and never allocates capital.
    """
    from yarvis_research import STABLE, PROTECTED
    history = data.setdefault("range_history", {})
    valid, allowed = set(), set()
    mature = 0
    for symbol, q in quotes.items():
        base, _, currency = symbol.rpartition("-")
        if not base or currency != "EUR" or base in STABLE or base in PROTECTED:
            continue
        if not isinstance(q, dict):
            continue
        b, a = q.get("bid"), q.get("ask")
        if not all(isinstance(v, (int, float)) and math.isfinite(v)
                   for v in (a, b)) or not 0 < b <= a or a/b-1 > .0015:
            continue
        valid.add(symbol)
        h = history.setdefault(symbol, {"last": stamp, "samples": []})
        samples = h["samples"]
        if stamp-h["last"] > 15000:
            samples.clear()
        h["last"] = stamp
        mid = b+(a-b)/2
        if not samples or stamp-samples[-1][0] >= 30000:
            samples.append([stamp, mid])
        while len(samples)>1 and samples[1][0] <= stamp-600000:
            samples.pop(0)
        if stamp-samples[0][0] < 600000:
            continue
        mature += 1
        prices = [v for _, v in samples] + [mid]
        # Require a full grid step of movement, limited drift and
        # no sharp recent decline. Thresholds are research hypotheses.
        recent = next(v for t, v in samples if t >= stamp-120000)
        if (max(prices)/min(prices)-1 >= STEP
                and abs(mid/prices[0]-1) <= .003
                and mid/recent >= .998):
            allowed.add(symbol)
    for symbol in history.keys() - valid:
        del history[symbol]
    data["scanner"] = dict(tight=len(valid), mature=mature, count=len(allowed),
                           sample=sorted(allowed)[:10],
                           enabled_pairs=sorted(allowed.intersection(PAIRS)))
    return allowed
