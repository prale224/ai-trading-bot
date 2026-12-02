"""Read closed Revolut X EEA candles for the four PAPER research pairs."""
import json
from decimal import Decimal
from urllib.request import urlopen
from research.volume_cohort import PAIRS
from research.closed_features import HOUR


def fetch_closed(pair, start, end, now_ms, opener=urlopen):
    """Return ordered OHLCV bars in [start, end). HTTPError preserves Retry-After."""
    if pair not in PAIRS or start % HOUR or end % HOUR or not start < end <= now_ms:
        raise ValueError("invalid pair, time range or unfinished hour")
    bars = []
    for lower in range(start, end, 168 * HOUR):
        upper = min(lower + 168 * HOUR, end)
        url = (f"https://revx.revolut.com/api/1.0/public/candles/{pair}"
               f"?interval=60&region=EEA&since={lower}&until={upper-1}")
        with opener(url, timeout=30) as response:
            payload = json.load(response)
        if payload["metadata"]["region"] != "EEA":
            raise ValueError("unexpected region")
        page = {}
        for row in payload["data"]:
            stamp = row["start"]
            if page.setdefault(stamp, row) != row:
                raise ValueError("conflicting duplicate candle")
            o, h, l, c, v = (Decimal(str(row[k])) for k in
                              ("open", "high", "low", "close", "volume"))
            if not all(x.is_finite() for x in (o,h,l,c,v)):
                raise ValueError("nonfinite candle")
            if not 0 < l <= min(o,c) <= max(o,c) <= h or v < 0:
                raise ValueError("invalid OHLCV")
        if sorted(page) != list(range(lower, upper, HOUR)):
            raise ValueError("incomplete or unexpected hourly grid")
        bars.extend(page[t] for t in sorted(page))
    return bars
