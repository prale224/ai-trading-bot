import sqlite3
import unittest
from research.public_rss import available_events, ingest, setup

class FeedTest(unittest.TestCase):
    def test_late_arrival_duplicate_and_expiry(self):
        db = sqlite3.connect(":memory:")
        setup(db)
        item = b"<rss><channel><item><guid>x</guid><pubDate>Thu, 1 Jan 1970 00:01:40 GMT</pubDate><title>untrusted</title></item></channel></rss>"
        ingest(db, "Fed", item, 110)
        ingest(db, "Fed", item, 120)
        self.assertFalse(available_events(db, 109, 60))
        self.assertEqual(available_events(db, 110, 60), [("Fed","x","untrusted")])
        self.assertFalse(available_events(db, 161, 60))
