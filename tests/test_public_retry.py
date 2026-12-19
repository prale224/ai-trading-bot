import ast, math, threading, time, unittest, sys
from unittest.mock import patch, Mock
from pathlib import Path
from urllib.error import HTTPError


class PaceTest(unittest.TestCase):
    def test_public_retry(self):
        tree=ast.parse(Path(__file__).resolve().parents[1].joinpath("revolut_lab.py").read_text())
        fn=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=="get_public_json")
        fn.body[0]=ast.copy_location(ast.Global(names=fn.body[0].names),fn.body[0])
        for header,expected in [('30000',30.5),('100',5.),('invalid',120.),('nan',120.)]:
            ctx=dict(ticker_lock=threading.Lock(),ticker_started=0.,ticker_cooldown=0.,
                     math=math,time=time,ReadError=RuntimeError)
            exec(compile(ast.Module(body=[fn],type_ignores=[]),'test','exec'),ctx)
            opener=Mock()
            opener.open.side_effect=HTTPError('https://example.org',429,'wait',{'Retry-After':header},None)
            with patch.dict(sys.modules,{'yarvis_archive':Mock()}), patch('urllib.request.build_opener',return_value=opener), patch('time.monotonic',return_value=100.):
                for _ in range(2):
                    with self.assertRaisesRegex(RuntimeError,'PUBLIC_HTTP_429'):
                        ctx['get_public_json']('tickers',{})
                self.assertEqual(opener.open.call_count,1)
                self.assertEqual(ctx['ticker_cooldown'],100.+expected)
