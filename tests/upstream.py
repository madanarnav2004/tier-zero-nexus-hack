"""Controlled HTTP test double. It never reads the extracted dictionary."""
import threading
import time
from collections import deque
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from wire import PATH, encode, parse, envelope

# Intentionally different processing wording makes a shadow mismatch observable.
ANSWERS = {'shipped':'On its way', 'processing':'Preparing parcel',
           'at_counter':'Ready for pickup', 'cutting':'In the workshop',
           'collected':'Picked up', 'delivered':'Delivered','cancelled':'Cancelled'}


class Receiver(BaseHTTPRequestHandler):
    timeout = 2
    def log_message(self,*args):
        pass

    def do_POST(self):
        length = self.headers.get('Content-Length','')
        if (self.path != PATH or not length.isdigit() or len(length)>5 or int(length)>8192
                or self.headers.get('Authorization')):
            return self.send_error(400)
        raw = self.rfile.read(int(length))
        srv = self.server
        srv.received += 1
        serial = 'stub_' + str(srv.received)
        if srv.capture:
            srv.records.append((self.path, raw, dict(self.headers)))
        try:
            obj = parse(raw)
            status = obj.get('input') if type(obj) is dict else None
        except (ValueError, RecursionError):
            status = None
        text = ANSWERS.get(status,'Ask the shop') if type(status) is str else None
        code, data = 200, encode(envelope(text,'localhost-stub',serial))
        if not text:
            code, data = 422, b'{"error":{"message":"Expected a string input"}}'
        if status == '!fail':
            code, data = 503, b'{ "error": {"message": "Synthetic outage"} }\n'
        if status == '!timeout':
            time.sleep(1)
        if srv.override:
            code,data = srv.override
        if srv.capture:
            srv.responses.append((code,data))
        try:
            self.send_response(code)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(data)))
            self.send_header('X-Request-Id',serial)
            if code == 503:
                self.send_header('Retry-After','1')
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError,ConnectionResetError):
            pass


def start():
    srv = ThreadingHTTPServer(('127.0.0.1',0),Receiver)
    srv.capture = False
    srv.received = 0
    srv.records, srv.responses = deque(maxlen=100), deque(maxlen=100)
    srv.override = None
    threading.Thread(target=srv.serve_forever,args=(0.02,),daemon=True).start()
    return srv
