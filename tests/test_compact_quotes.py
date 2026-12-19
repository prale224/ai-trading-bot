import tempfile
import unittest
from pathlib import Path
from yarvis_fast_quotes import Tape
from yarvis_fast_scalp import report, FORWARD_START_MS


class TestCompact(unittest.TestCase):
    def test_equal_with_price_change_and_gap(self):
        with tempfile.TemporaryDirectory() as folder:
            tape = Tape(str(Path(folder)/'archive.db'))
            for i in range(90):
                t = FORWARD_START_MS + (i + 5*(i>=45))*5000
                price = 100 + (i%10)*.13
                market = dict(source='REVOLUT_PUBLIC_EEA', as_of_ms=t,
                    tickers=[dict(symbol='ABC-EUR',bid=price,ask=price*1.0005,
                                  spread_bps=5,quote_volume_24h=250000)])
                tape.select(market)
                self.assertTrue(tape.ingest(market,t+100))
            full = report(tape.replay_rows(),t)
            small = report(tape.replay_rows(compact=True),t)
            self.assertGreater(full['forward']['momentum']['closed'],0)
            self.assertEqual(full,small)
