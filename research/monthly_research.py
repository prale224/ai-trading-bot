"""YARVIS research only. Monthly BTC/USD, StatMuse open and close.
Trend inspired by https://papers.ssrn.com/sol3/papers.cfm?abstract_id=962461
Run with python3 monthly_research.py. No order or network access.
Sources:
https://www.statmuse.com/money/ask/bitcoin-price-by-2019-monthly-prices
https://www.statmuse.com/money/ask/bitcoin-price-chart-in-2020-by-month
https://www.statmuse.com/money/ask/bitcoin-price-history-monthly-2021
https://www.statmuse.com/money/ask/bitcoin-prices-by-month-2022
https://www.statmuse.com/money/ask/price-of-bitcoin-in-2023-by-month
https://www.statmuse.com/money/ask/bitcoin-prices-by-month-2024
https://www.statmuse.com/money/ask/bitcoin-prices-by-month-2025
"""
from statistics import mean

# Calendar order, January 2019 through December 2025
BARS = [
    # 2019
    (3746.71, 3457.79), (3460.55, 3854.79), (3853.76, 4105.4), (4105.36, 5350.73), (5350.91, 8574.5), (8573.84, 10817.16), (10796.93, 10085.63), (10077.44, 9630.66), (9630.59, 8293.87), (8299.72, 9199.58), (9193.99, 7569.63), (7571.62, 7193.6),
    # 2020
    (7194.89, 9350.53), (9346.36, 8599.51), (8599.76, 6438.64), (6437.32, 8658.55), (8672.78, 9461.06), (9463.61, 9137.99), (9145.99, 11323.47), (11322.57, 11680.82), (11679.32, 10784.49), (10795.25, 13780.99), (13780.99, 19625.84), (19633.77, 29001.72),
    # 2021
    (28994.01, 33114.36), (33114.58, 45137.77), (45159.5, 58918.83), (58926.56, 57750.18), (57714.66, 37332.85), (37293.79, 35040.84), (35035.98, 41626.2), (41460.84, 47166.69), (47099.77, 43790.9), (43816.74, 61318.96), (61320.45, 57005.43), (56907.97, 46306.45),
    # 2022
    (46311.74, 38483.13), (38481.77, 43193.23), (43194.5, 45538.68), (45554.16, 37714.88), (37713.27, 31792.31), (31792.55, 19784.73), (19820.47, 23336.9), (23336.72, 20049.76), (20050.5, 19431.79), (19431.1, 20495.77), (20494.9, 17168.57), (17168, 16547.5),
    # 2023
    (16547.91, 23139.28), (23137.84, 23147.35), (23150.93, 28478.48), (28473.33, 29268.81), (29227.1, 27219.66), (27218.41, 30477.25), (30471.85, 29230.11), (29230.87, 25931.47), (25934.02, 26967.92), (26967.4, 34667.78), (34657.28, 37712.75), (37718.01, 42265.19),
    # 2024
    (42280.24, 42582.61), (42569.76, 61198.38), (61168.06, 71333.65), (71333.48, 60636.86), (60609.5, 67489.61), (67475.43, 62678.29), (62673.61, 64619.25), (64625.84, 58969.9), (58969.8, 63329.5), (63335.6, 70215.19), (70216.9, 96449.06), (96461.34, 93429.2),
    # 2025
    (93425.1, 102405.03), (102402.8, 84373.01), (84373.86, 82548.91), (82551.92, 94207.31), (94212.86, 104638.09), (104637.3, 107135.33), (107144.38, 115758.2), (115738.96, 108236.71), (108228.75, 114056.08), (114057.59, 109556.16), (109558.63, 90394.31), (90389.11, 87508.83),
]


def signal(history, rule):
    if rule == 'sma10':
        return history[-1] > mean(history[-10:])
    if rule == 'mom12':
        return history[-1] > history[-13]
    if rule == 'hold':
        return True
    raise ValueError(rule)


def simulate(start, stop, rule, cost=0.0025, bars=BARS):
    """Flat start, next open execution, terminal liquidation. No cash yield."""
    begin, end = (start - 2019) * 12, (stop - 2018) * 12
    if not 13 <= begin < end <= len(bars) or not 0 <= cost < 1:
        raise ValueError('Check history, dates and costs')
    closes = [c for _, c in bars]
    equity = peak = annual_start = 1.0
    invested = False
    drawdown = trades = 0
    annual = {}
    for i in range(begin, end):
        opening, closing = bars[i]
        target = signal(closes[:i], rule)
        if invested:
            equity *= opening / closes[i-1]
        if target != invested:
            equity *= 1 - cost
            trades += int(target)
            invested = target
        if invested:
            equity *= closing / opening
        if invested and i == end-1:
            equity *= 1 - cost
        peak = max(peak, equity)
        drawdown = min(drawdown, equity / peak - 1)
        if i % 12 == 11:
            annual[2019+i//12] = round(100*(equity/annual_start-1), 2)
            annual_start = equity
    return round(100*(equity-1), 2), round(100*drawdown, 2), trades, annual


if __name__ == '__main__':
    assert len(BARS) == 84
    assert simulate(2023, 2025, 'hold', 0)[0] == round(100*(87508.83/16547.91-1), 2)
    assert simulate(2023, 2025, 'sma10', bars=[(1,1)]*84)[2] == 0
    for period in [(2021, 2022), (2023, 2025), (2021, 2025)]:
        for name in ('sma10', 'mom12', 'hold'):
            print(period, name, simulate(*period, name), 'double cost return',
                  simulate(*period, name, cost=0.005)[0])
