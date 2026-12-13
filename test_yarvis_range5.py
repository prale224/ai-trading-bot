import unittest
from yarvis_range5 import trade,replay

class TestRange(unittest.TestCase):
    def test_return(self):
        day=[(101,102,100,101,1)]*288
        self.assertIsNone(trade(day))
        day[48]=(101,101,98,99,1)
        day[50]=(101,108,100,106,1)
        self.assertEqual(trade(day),(101,107,98))
        day[50]=(101,108,97,106,1)
        self.assertEqual(trade(day),(101,98,98))
        self.assertEqual(replay([trade(day)],.0019),(0,49.5))
