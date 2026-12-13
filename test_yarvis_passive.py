import unittest
from yarvis_passive import sleeve, choose, check, STEP


class PassiveTest(unittest.TestCase):
    def setUp(self):
        self.b={i*STEP:(100,100,100,100,100) for i in range(288)}

    def play(self,through=0,mode='tight'):
        return sleeve(self.b,'BTC',mode,through,{},0,50)

    def test_fill(self):
        self.b[STEP]=(100,101,99.8,100,100)
        self.b[2*STEP]=(100,101,100,100,100)
        self.assertEqual(self.play()[1:4],(1,1,0))
        self.assertEqual(self.play(.0005)[1],0)
        self.assertEqual(self.play(mode='flow')[1],0)

    def test_stop_first(self):
        self.b[STEP]=(100,102,95,101,100)
        self.assertEqual(self.play()[1:],(1,0,1,0,1))

    def test_rotation(self):
        self.assertIsNone(choose({'a':[1.1]*6}))
        self.assertIsNone(choose({'a':[.9]*7}))
        self.assertEqual(choose({'a':[1.1]*7,'b':[.9]*7}),'a')

    def test_bad_data(self):
        with self.assertRaises(ValueError):
            check((100,90,80,85,1))
