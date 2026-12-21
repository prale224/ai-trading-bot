"""Offline PAPER_ONLY comparison of existing grid cohorts on recorded quotes.

Input JSONL: {"stamp": epoch_ms, "quotes": {"ETH-EUR": {"bid": ..., "ask": ...}, ...}}
Use an untouched chronological holdout; never select parameters on this file.
"""
import argparse
import json
import tempfile
from pathlib import Path
from yarvis_forward_grid import PaperGrid


def replay(rows):
    with tempfile.TemporaryDirectory() as tmp:
        grid = PaperGrid(str(Path(tmp) / "grid.json"))
        previous = -1
        count = 0
        for row in rows:
            stamp = row["stamp"]
            if not isinstance(stamp, int) or stamp <= previous:
                raise ValueError("Strictly increasing integer timestamps required")
            previous = stamp
            report = grid.tick(row["quotes"], stamp, stamp)
            count += 1
        if not count:
            raise ValueError("No observations")
        results = report.get("range_v1", {})
        baseline = results.get("baseline", {})
        filtered = results.get("filtered", {})
        a, b = baseline.get("net_eur"), filtered.get("net_eur")
        delta = None if a is None or b is None else round(b-a, 5)
        return {"mode": "PAPER_ONLY", "observations": count,
                "baseline": baseline, "filtered": filtered,
                "filter_delta_eur": delta,
                "positive_after_costs": b is not None and b > 0,
                "evidence": "single_holdout_not_profitability_proof"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jsonl")
    args = parser.parse_args()
    with open(args.jsonl, encoding="utf-8") as source:
        print(json.dumps(replay(json.loads(line) for line in source if line.strip()), indent=2))


if __name__ == "__main__":
    main()
