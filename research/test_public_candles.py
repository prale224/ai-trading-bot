import io
import json
import unittest
from urllib.parse import parse_qs, urlsplit
from research.public_candles import fetch_closed, HOUR


class CandlesTest(unittest.TestCase):
    def test_pages_and_identical_duplicates(self):
        calls = []
        def open_page(url, timeout):
            q = parse_qs(urlsplit(url).query)
            a, b = int(q["since"][0]), int(q["until"][0])+1
            calls.append((a,b))
            rows = [dict(start=t,open=1,high=2,low=1,close=2,volume=0)
                    for t in range(a,b,HOUR)]
            return io.StringIO(json.dumps(dict(metadata=dict(region="EEA"),
                                                data=rows[::-1]+rows[:1])))
        end = 169*HOUR
        rows = fetch_closed("BTC-EUR",0,end,end,open_page)
        self.assertEqual([r["start"] for r in rows],list(range(0,end,HOUR)))
        self.assertEqual(calls,[(0,168*HOUR),(168*HOUR,end)])

    def test_gap_and_unfinished(self):
        def empty(url, timeout):
            return io.StringIO('{"metadata":{"region":"EEA"},"data":[]}')
        with self.assertRaisesRegex(ValueError, "grid"):
            fetch_closed("ETH-EUR",0,HOUR,HOUR,empty)
        with self.assertRaisesRegex(ValueError, "unfinished"):
            fetch_closed("SOL-EUR",0,HOUR,HOUR-1,empty)
