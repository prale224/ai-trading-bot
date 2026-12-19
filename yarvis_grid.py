"""Paper only. Port of revolut-engineering/revolut-x-api cli/src/engine/grid-plan.ts.
See vendor/revx/LICENSE. No split, no trailing, no exchange access.
"""
from yarvis_fast_quotes import MAX_GAP_MS


def levels(mid, width=.02, n=5):
    lo = mid*(1-width)
    step = 1/(n-.5)
    return ([lo*(mid/lo)**(i*step) for i in range(n)] +
            [mid*(1+width)**((i+.5)*step) for i in range(n)])


def replay_grid(rows, now):
    from yarvis_fast_scalp import eligible, quote, raw_bid, net_return, FEE, SLIPPAGE
    rows = [r for r in rows if r['stamp'] <= now]
    out = dict(mode='PAPER_ONLY', capital_per_pair=25, width_pct=2, levels_per_side=5, pairs={})
    if not rows:
        return out
    first = rows[0]['quotes']
    ranked = sorted(((-v[3],s) for s,v in first.items()
                     if eligible(s) and quote(v) and len(v)>3))
    out.update(start=rows[0]['stamp'],end=rows[-1]['stamp'])
    for _,s in ranked[:3]:
        bid,ask = quote(first[s])
        prices = levels((bid+ask)/2)
        held = set()
        realized = 0.
        cycles = gaps = 0
        last = rows[0]['stamp']
        mark = bid
        for row in rows[1:]:
            t = row['stamp']
            if t<=last:
                continue
            v = row['quotes'].get(s)
            b = raw_bid(v)
            if row.get('gap') or t-last>MAX_GAP_MS or b is None:
                gaps += 1
                last=t
                if b is not None:
                    mark=b
                continue
            last=t
            mark=b
            for i in range(5):
                if i in held:
                    if b>prices[i+1]:
                        held.remove(i)
                        cycles+=1
                        realized+=5*(prices[i+1]/prices[i]-1)
                elif v[1]<prices[i]:
                    held.add(i)
        valid = raw_bid(rows[-1]['quotes'].get(s)) is not None
        floating = sum(5*(mark*(1-FEE-SLIPPAGE)/prices[i]-1) for i in held)
        out['pairs'][s]=dict(cycles=cycles,open=len(held),gaps=gaps,
            realized=round(realized,5),net=round(realized+floating,5) if valid or not held else None,
            hold=round(25*net_return(ask,mark),5) if valid else None)
    return out
