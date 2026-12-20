"""Run with python3 -IB server.py. Loopback only, one shared local session."""
import sys
import json
from http.server import BaseHTTPRequestHandler
from pathlib import Path

BASE = Path(__file__).absolute().parent
sys.path[:0] = [str(BASE), str(BASE.parent)]
from engine import Console, FIXTURE, SECOND
import fireworks_transport
import wire
import upstream
import scanner

ASSETS = {'/': ('index.html', 'text/html'), '/style.css': ('style.css', 'text/css'),
          **{'/' + name + '.js': (name + '.js', 'text/javascript')
             for name in ('app', 'parcel')}}
LIMIT = 8192


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, obj, code=200, mime='application/json', extra=None):
        raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', mime if extra is not None else mime + '; charset=utf-8')
        for k,v in (extra or {}).items():
            self.send_header(k,v)
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def allowed(self):
        host = '127.0.0.1:%d' % self.server.server_port
        if (self.headers.get_all('Host') != [host] or
                self.headers.get('Origin', 'http://' + host) != 'http://' + host or
                self.headers.get('Sec-Fetch-Site', 'none') not in ('same-origin', 'none')):
            self.reply({'error': 'Local access only.'}, 403)
            return False
        return True

    def do_GET(self):
        if not self.allowed():
            return
        if self.path == '/api/state':
            self.reply(self.server.console.state())
        elif self.path in ASSETS:
            name, mime = ASSETS[self.path]
            self.reply((BASE / 'legacy' / 'web' / name).read_bytes(), mime=mime)
        else:
            self.reply({'error': 'Not found.'}, 404)

    def reject(self, code, message):
        if self.path in ('/v1/responses','/v1/local-check'):
            self.server.console.trial.rejects += 1
        self.reply({'error':{'message':message}},code)

    def do_POST(self):
        if not self.allowed():
            return
        app = self.server.console
        lengths = self.headers.get_all('Content-Length') or []
        if (len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit()
                or len(lengths[0]) > 6 or int(lengths[0]) > LIMIT or 'Transfer-Encoding' in self.headers):
            self.reject(413,'Supply a fixed length up to 8192 bytes.')
            return
        malformed = False
        try:
            raw = self.rfile.read(int(lengths[0]))
            if len(raw) != int(lengths[0]) or self.headers.get_content_type() != 'application/json':
                raise ValueError()
            data = wire.parse(raw)
        except (ValueError, RecursionError):
            malformed, data = True, None
        if self.path in ('/v1/responses','/v1/local-check'):
            content_type = self.headers.get('Content-Type','')
            if (malformed or len(self.headers.get_all('Content-Type',[])) != 1 or
                    content_type.lower() not in ('application/json','application/json; charset=utf-8') or
                    'Content-Encoding' in self.headers or 'Expect' in self.headers or
                    type(data) is not dict or 'model' not in data or 'input' not in data
                    or 'instructions' not in data or scanner.SENSITIVE.search(raw)
                    or any(k.lower() in ('authorization','proxy-authorization','cookie')
                           or 'key' in k.lower() for k in self.headers)):
                return self.reject(400,'Use one credential-free JSON Responses request.')
            if wire.rejects(data):
                return self.reject(400,'Streaming and background requests are unsupported.')
            allowed_headers = {'host','origin','referer','accept','accept-language','accept-encoding',
                               'connection','content-type','content-length','user-agent','priority',
                               'cache-control','pragma','x-tier-zero-contract','x-tier-zero-rule','x-tier-zero-target'}
            opted_in = (self.headers.get_all('X-Tier-Zero-Contract') == [wire.CONTRACT]
                        and self.headers.get_all('X-Tier-Zero-Rule') == [app.id]
                        and self.headers.get_all('Accept',['*/*']) in (['application/json'],['*/*'])
                        and all(k.lower() in allowed_headers or k.lower().startswith('sec-')
                                for k in self.headers))
            check_only = self.path == '/v1/local-check'
            if check_only and app.remote:
                return self.reject(403,'Local checks are disabled for this destination.')
            if app.remote:
                if (not opted_in or self.headers.get_all('X-Tier-Zero-Target') != ['fireworks-auto']
                        or not fireworks_transport.permitted(data) or not app.report
                        or app.report['problems'] or app.notice or not app.fresh()
                        or wire.decide(app.report['candidate'],data)[0] is None):
                    return self.reject(403,'Request outside the private pickup trial.')
            elif self.headers.get_all('X-Tier-Zero-Target',['loopback']) != ['loopback']:
                return self.reject(403,'Wrong transport.')
            if check_only:
                code, body, headers = app.trial.check_only(app,data,opted_in)
                if code != 200:
                    return self.reject(code,json.loads(body)['error']['message'])
            else:
                code, body, headers = app.trial.route(app,raw,data,opted_in,content_type,self.server.transport)
            headers['X-Tier-Zero-Route'] = app.trial.last['route']
            headers['X-Tier-Zero-Attempts'] = str(app.trial.last['attempts'])
            headers['X-Tier-Zero-Text'] = 'yes' if app.trial.last['upstreamSuccess'] or app.trial.last['route']=='local' else 'no'
            if not app.remote:
                headers['X-Tier-Zero-Upstream'] = str(app.trial.last['upstream'])
            self.reply(body,code,headers.pop('Content-Type','application/json'),headers)
        elif self.path == '/v1/order-label' and self.server.legacy_tests:
            self.reply(app.serve(data, malformed))
        elif (self.path in ('/api/scan','/api/examples','/api/shadow','/api/enable','/api/disable')
              or (self.server.legacy_tests and self.path in ('/api/check','/api/approve'))):
            try:
                app.change(self.path.split('/')[-1], data)
                self.reply(app.state())
            except ValueError as exc:
                self.reply(dict(error=str(exc), state=app.state()), 400)
        else:
            self.reply({'error': 'Not found.'}, 404)


def make_server(port=8765, *, private_transport=None, legacy_tests=False, start_empty=False):
    # Browsers open speculative connections. Serialize the loopback demo requests.
    import threading
    from http.server import ThreadingHTTPServer
    from functools import wraps

    lock = threading.Lock()

    def serialized(method):
        @wraps(method)
        def run(self):
            with lock:
                return method(self)
        return run

    class Local(Handler):
        timeout = 10
        do_GET = serialized(Handler.do_GET)
        do_POST = serialized(Handler.do_POST)
    class Demo(ThreadingHTTPServer):
        def server_close(self):
            if getattr(self,'transport',None) and self.transport.listener:
                self.transport.listener.shutdown()
                self.transport.listener.server_close()
            super().server_close()

    server = Demo(('127.0.0.1', port), Local)
    server.transport = private_transport or wire.Loopback(upstream.start())
    server.legacy_tests = legacy_tests and not server.transport.remote
    server.console = Console(server.transport)
    if server.transport.remote or not start_empty:
        server.console.load(SECOND if server.transport.remote else FIXTURE)
    return server


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--fireworks-auto',action='store_true')
    parser.add_argument('--budget',type=int,choices=(1,2,3))
    args = parser.parse_args()
    if args.fireworks_auto != (args.budget is not None):
        parser.error('Both --fireworks-auto and --budget are required for an authorized run.')
    private = fireworks_transport.from_pipe(args.budget) if args.fireworks_auto else None
    with make_server(private_transport=private, start_empty=True) as server:
        print('Tier Zero  http://127.0.0.1:8765',flush=True)
        print('Fireworks Auto · billable requests enabled' if private else 'Local test server only',flush=True)
        server.serve_forever()
