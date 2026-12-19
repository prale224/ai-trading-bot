"""Exercise the actual collector methods without booting Flask or connecting to Render."""
import ast
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

tree = ast.parse((Path(__file__).resolve().parents[1]/"revolut_lab.py").read_text())
tree.body = [n for n in tree.body if getattr(n,"name","") in
             {"TrialLearner","BreakoutTrials","audit_signals","log_radar_moves"}]
exec(compile(tree, "revolut_lab.py", "exec"))


class TestAudit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bot = BreakoutTrials(tmp.name+"/paper.json")

    def sample(self, t, bid, ask=None, s="A-EUR"):
        quotes = {s:{"bid":bid,"ask":ask or bid}}
        old = self.bot.pending
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            self.bot.tick(quotes,t,t)
            before = json.dumps(self.bot.data)
            audit_signals(self.bot,{s:[]},old,quotes,t)
            self.assertEqual(before,json.dumps(self.bot.data))
        return json.loads(log.getvalue().split("YARVIS_SIGNAL_AUDIT: ")[-1])["reason"]

    def setup_signal(self):
        self.assertEqual(self.sample(10000,100),"NO_REFERENCE")
        self.sample(20000,100)
        self.assertEqual(self.sample(30000,101),"WAIT_CONFIRMATION")

    def test_confirm(self):
        self.setup_signal()
        self.assertEqual(self.sample(35000,101),"OPENED")
        self.assertEqual(self.sample(40000,101),"ALREADY_OPEN")
        self.assertEqual(self.sample(45000,97),"COOLDOWN")

    def test_reject(self):
        self.setup_signal()
        self.assertEqual(self.sample(35000,100),"BID_FELL")

    def test_filters(self):
        self.assertEqual(self.sample(10000,100,102),"SPREAD_ABOVE_1PCT")
        self.assertEqual(self.sample(15000,100,s="XRP-EUR"),"PROTECTED")
        self.assertEqual(self.sample(20000,100,s="XPR-EUR"),"PROTECTED")

    def test_alarm_once(self):
        prev = {}
        row = dict(new_sample=True,alarms=[[1,1,"UP"]],changes={},spread_bps=1)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertIn("A",log_radar_moves({"rows":{"A":row}},prev,1))
            self.assertEqual(log_radar_moves({"rows":{"A":row}},prev,2),{})
