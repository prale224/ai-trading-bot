"""Research-only pacing for public market-data calls; no trading interface."""
import math
import time
import unittest

class PublicPacer:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.next_at = 0.0

    def acquire(self):
        now = self.clock()
        if now < self.next_at:
            return False
        self.next_at = now + 1.0
        return True

    def rate_limited(self, retry_after_ms):
        try:
            delay = float(retry_after_ms) / 1000
            if not math.isfinite(delay) or delay < 0:
                raise ValueError()
        except (ValueError, TypeError, OverflowError):
            delay = 5.0
        self.next_at = max(self.next_at, self.clock() + max(1.0, delay))

class Tests(unittest.TestCase):
    def test_pacing(self):
        t = [0.0]
        p = PublicPacer(lambda: t[0])
        self.assertTrue(p.acquire())
        self.assertFalse(p.acquire())
        t[0] = 1.0
        self.assertTrue(p.acquire())
        p.rate_limited('2500')
        t[0] = 3.49
        self.assertFalse(p.acquire())
        t[0] = 3.5
        self.assertTrue(p.acquire())

    def test_bad_header(self):
        t = [0.0]
        p = PublicPacer(lambda: t[0])
        p.rate_limited('nan')
        t[0] = 4.99
        self.assertFalse(p.acquire())
        t[0] = 5.0
        self.assertTrue(p.acquire())

if __name__ == '__main__':
    unittest.main()
