"""Research-only paginated discovery; caller supplies a rate-limited page reader."""

def discover(read_page, now_ms):
    symbols, seen = set(), set()
    cursor = None
    try:
        while True:
            page = read_page(cursor)
            items = page['symbols']
            if not isinstance(items, list) or any(not isinstance(s, str) or s.count('-') != 1 or not all(s.split('-')) or s != s.upper() or any(c.isspace() for c in s) for s in items):
                raise ValueError('INVALID_SYMBOLS')
            symbols.update(items)
            cursor = page['next_cursor']
            if cursor is None:
                if not symbols:
                    raise ValueError('EMPTY_INVENTORY')
                return dict(inventory=sorted(symbols), inventory_complete=True, inventory_timestamp_ms=now_ms, execution_allowed=False)
            if not isinstance(cursor, str) or not cursor or cursor in seen:
                raise ValueError('INVALID_CURSOR')
            seen.add(cursor)
    except Exception as exc:
        return dict(inventory=[], inventory_complete=False, inventory_timestamp_ms=None, execution_allowed=False, partial_count=len(symbols), reason=type(exc).__name__)

if __name__ == '__main__':
    import unittest
    class DiscoveryTests(unittest.TestCase):
        def test_full(self):
            pages = {None: dict(symbols=['A%d-EUR'%i for i in range(501)], next_cursor='b'), 'b': dict(symbols=['XRP-USD','B-USDC','A0-EUR'], next_cursor=None)}
            out = discover(pages.__getitem__, 100)
            self.assertTrue(out['inventory_complete'])
            self.assertEqual(len(out['inventory']), 503)
            self.assertFalse(out['execution_allowed'])
        def test_partial(self):
            out = discover({None: dict(symbols=['A-EUR'], next_cursor='b')}.__getitem__, 100)
            self.assertFalse(out['inventory_complete'])
            self.assertEqual(out['inventory'], [])
            self.assertEqual(out['partial_count'], 1)
        def test_cycle(self):
            out = discover(lambda _: dict(symbols=['A-EUR'], next_cursor='b'), 100)
            self.assertFalse(out['inventory_complete'])
        def test_invalid(self):
            out = discover(lambda _: dict(symbols=['xrp-EUR'], next_cursor=None), 100)
            self.assertFalse(out['inventory_complete'])
    unittest.main()
