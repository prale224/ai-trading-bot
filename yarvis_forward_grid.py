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
                    p.update(anchor=0, pause=stamp+(900000 if stop else 0))
                    p["resets"] += 1
                continue
            if not tight or p["realized"] <= -1.25:
                continue
            # One new lot at most per observation. Never borrow or average
            # through several skipped levels in one snapshot.
            for i in range(5, 0, -1):
                key = str(i)
                cash = BUDGET+p["realized"]-CLIP*len(p["held"])
                if (ref*(1-(i+1)*STEP) < a <= ref*(1-i*STEP) < prev
                        and key not in p["held"] and cash >= CLIP):
                    p["held"][key] = CLIP/(a*(1+COST))
                    break
        with open(self.path+".tmp", "w") as f:
            json.dump(data, f, allow_nan=False)
        os.replace(self.path+".tmp", self.path)
        return self.report(now)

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
        return out
