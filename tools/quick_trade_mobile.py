from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
PAGE = """<!doctype html><html lang="sr"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>YARVIS Quick Trade</title><style>body{background:#101820;color:white;font:18px system-ui;max-width:480px;margin:auto;padding:20px}input,select,button{box-sizing:border-box;width:100%;padding:14px;margin:6px 0;font:inherit;border-radius:10px}button{background:#ddd}label{display:block}#long{background:#159957;color:white}#short{background:#ad3030;color:white}pre{white-space:pre-wrap}</style><h1>YARVIS Quick Trade</h1><p>PAPER ONLY • Ručni unos cena • Bez pravih naloga</p><label>Instrument<input id="symbol" value="NDQ100:CFD"></label><label>Margina EUR<input id="margin" type="number" value="10" min="0.01"></label><label>Poluga<select id="lev"><option>1</option><option>5</option><option selected>10</option><option>20</option></select></label><label>Cena (ručni unos)<input id="price" type="number" step="any"></label><label>Ukupni procenjeni troškovi (bps)<input id="cost" type="number" value="5" min="0"></label><button id="long" onclick="start(1)">DEMO LONG</button><button id="short" onclick="start(-1)">DEMO SHORT</button><button onclick="closePos()">ZATVORI DEMO</button><pre id="out">Nema pozicije</pre><script>let p=null;const el=id=>document.getElementById(id),num=id=>Number(el(id).value);function start(side){if(p)return;let m=num('margin'),l=num('lev'),e=num('price'),c=num('cost');if(![m,l,e,c].every(Number.isFinite)||m<=0||e<=0||c<0)return; p={side,m,l,e,c,s:el('symbol').value};show()}function show(){if(!p)return;let x=num('price');if(!Number.isFinite(x)||x<=0)return;let net=p.m*p.l*((x/p.e-1)*p.side-p.c/10000);el('out').textContent=p.s+' | '+(p.side===1?'LONG':'SHORT')+'\\nUlaz: '+p.e+'\\nProcena neto: '+net.toFixed(2)+' EUR';}function closePos(){if(!p||num('price')<=0)return;show();p=null;el('out').textContent+='\\nZatvoreno (simulacija)'}el('price').oninput=show;</script></html>"""
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in ('/', '/health'):
            self.send_error(404)
            return
        data = (PAGE if self.path == '/' else 'OK PAPER ONLY').encode()
        self.send_response(200)
        self.send_header('Content-Type','text/html; charset=utf-8' if self.path=='/' else 'text/plain')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)
if __name__ == '__main__':
    ThreadingHTTPServer(('0.0.0.0',int(os.environ.get('PORT','8080'))),Handler).serve_forever()
