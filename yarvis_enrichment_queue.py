"""Fair research-only enrichment scheduling, independent of entry filters."""
from collections import deque
from yarvis_public_pacing import PublicPacer
import unittest

class EnrichmentQueue:
    def __init__(self, clock):
        self.queue = deque()
        self.pacer = PublicPacer(clock)

    def sync(self, inventory):
        wanted = set(inventory)
        self.queue = deque(s for s in self.queue if s in wanted)
        self.queue.extend(sorted(wanted - set(self.queue)))

    def next_pair(self):
        if not self.queue or not self.pacer.acquire():
            return None
        pair = self.queue.popleft()
        self.queue.append(pair)
        return pair

    def rate_limited(self, retry_after_ms):
        self.pacer.rate_limited(retry_after_ms)

class Tests(unittest.TestCase):
    def test_full_rotation(self):
        t = [0.]
        q = EnrichmentQueue(lambda: t[0])
        pairs = {f'A{i}-{quote}' for i in range(201) for quote in ('EUR','USD','USDC')}
        pairs.update(('XRP-EUR','XPR-USDC'))
        q.sync(pairs)
        seen = []
        for i in range(len(pairs)):
            t[0] = float(i)
            seen.append(q.next_pair())
            self.assertIsNone(q.next_pair())
            q.sync(pairs)
        self.assertEqual(set(seen), pairs)
        self.assertEqual(len(seen), len(set(seen)))

    def test_inventory_change_and_backoff(self):
        t = [0.]
        q = EnrichmentQueue(lambda: t[0])
        q.sync(['A-EUR','B-USD'])
        self.assertEqual(q.next_pair(), 'A-EUR')
        q.rate_limited('2500')
        q.sync(['A-EUR','C-GBP'])
        t[0] = 2.49
        self.assertIsNone(q.next_pair())
        t[0] = 2.5
        self.assertEqual(q.next_pair(), 'A-EUR')
        t[0] = 3.5
        self.assertEqual(q.next_pair(), 'C-GBP')
        q.sync([])
        self.assertIsNone(q.next_pair())

if __name__ == '__main__':
    unittest.main()
