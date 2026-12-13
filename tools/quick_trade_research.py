"""Research only: hypothetical CFD/spot outcomes, no execution."""
import argparse
import json
import math

def scenario(margin, leverage, entry, exit_price, side, spread_bps, slippage_bps=0, fee_bps=0, venue="CFD"):
    values = (margin, leverage, entry, exit_price, spread_bps, slippage_bps, fee_bps)
    if not all(math.isfinite(x) for x in values) or min(values[:4]) <= 0 or min(values[4:]) < 0:
        raise ValueError("Invalid inputs")
    if side not in ("LONG", "SHORT") or venue not in ("CFD", "SPOT"):
        raise ValueError("Invalid side or venue")
    if venue == "SPOT" and (side != "LONG" or leverage != 1):
        raise ValueError("Spot model supports unleveraged long only")
    exposure = margin * leverage
    gross = exposure * (exit_price / entry - 1) * (1 if side == "LONG" else -1)
    cost = exposure * (spread_bps + slippage_bps + fee_bps) / 10000
    return dict(mode="RESEARCH_ONLY", venue=venue, side=side, exposure=exposure,
                gross=gross, estimated_round_trip_cost=cost, net=gross-cost,
                break_even_move_pct=100*cost/exposure,
                target_one_euro_move_pct=100*(cost+1)/exposure,
                target_two_euro_move_pct=100*(cost+2)/exposure,
                warning="Approximate constant FX and notional; no liquidation, gaps or overnight financing modeled.")

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("margin","leverage","entry","exit_price","spread_bps"):
        p.add_argument("--"+name.replace("_","-"), type=float, required=True)
    p.add_argument("--side", choices=["LONG","SHORT"], required=True)
    p.add_argument("--venue", choices=["CFD","SPOT"], default="CFD")
    p.add_argument("--slippage-bps", type=float, default=0)
    p.add_argument("--fee-bps", type=float, default=0)
    print(json.dumps(scenario(**vars(p)), indent=2))
