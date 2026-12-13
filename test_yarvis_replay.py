import unittest
from yarvis_replay import replay, audit


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.times = list(range(0, 1200001, 300000))
        self.data = {t: {"BTC-EUR": dict(bid=100, ask=101, ret_15m_pct=.1)}
                     for t in self.times}

    def test_next_ask_and_exit_bid(self):
        self.data[0]["BTC-EUR"]["ask"] = 150
        result = replay(self.times, self.data, 1, 15)
        self.assertAlmostEqual(result["completed_only_pct"],
                               (100*.9986/(101*1.0014)-1)*100, places=3)

    def test_missing(self):
        self.data[600000].clear()
        result = replay(self.times, self.data, 1, 15)
        self.assertEqual(result["incomplete"], 1)
        self.assertIsNone(result["completed_only_pct"])

    def test_filter(self):
        self.assertEqual(replay(self.times, self.data, 1, 15, True)["closed"], 0)

    def test_commit(self):
        stamp = "1970-01-01T00:00:00Z"
        rows = [dict(type="forecast", decision="ABSTAIN", id="a", snapshot_at=stamp,
                     horizon_minutes=15, baseline_symbol="BTC-EUR"),
                dict(type="forecast_commit", forecast_id="a", commit_sha="x",
                     commit_timestamp="1970-01-01T01:00:00+01:00")]
        self.assertEqual(list(audit(rows, {"x": stamp}, self.times, self.data)),
                         [("a", "entry_window")])
        self.assertEqual(list(audit(rows, {}, self.times, self.data)),
                         [("a", "unverified_commit")])
