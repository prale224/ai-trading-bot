"""Holm adjustment across a prespecified family of PAPER comparisons."""
from math import isfinite


def holm(p_values):
    """Keep all planned comparisons. None counts toward family size and stays missing.

    Input p-values must come from valid tests accounting for time dependence.
    No independence between the comparisons is required by Holm adjustment.
    """
    ranked = []
    for name, value in p_values.items():
        if value is None:
            continue
        if not isfinite(value) or not 0 <= value <= 1:
            raise ValueError(f"invalid p-value for {name}")
        ranked.append((value, name))
    adjusted = dict.fromkeys(p_values)
    largest = 0
    for index, (value, name) in enumerate(sorted(ranked)):
        largest = max(largest, min(1, (len(p_values) - index) * value))
        adjusted[name] = largest
    return adjusted
