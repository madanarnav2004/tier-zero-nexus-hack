import gzip
import json
import socket
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pricing
import server
from ledger import RETENTION


def chat(text="Picked up", model="glm-5p3"):
    return dict(model=model, object="chat.completion",
                choices=[dict(index=0, finish_reason="stop", message=dict(role="assistant", content=text))],
                usage=dict(prompt_tokens=100, completion_tokens=10, total_tokens=110,
                           prompt_tokens_details=dict(cached_tokens=20)))


def response(text="Picked up"):
    return dict(model="accounts/fireworks/models/glm-5p3", object="response", status="completed",
                output=[dict(type="reasoning", summary=[]),
                        dict(type="message", role="assistant", status="completed",
                             content=[dict(type="output_text", text=text)])],
                usage=dict(input_tokens=100, output_tokens=10, total_tokens=110,
                           input_tokens_details=dict(cached_tokens=20)))


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.calls.append((self.path, raw, self.headers.get("Authorization") == "Bearer test-sentinel"))
        status, headers, body = self.server.next
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        if callable(body):
            body(self.wfile)
        else:
            self.wfile.write(body)


@contextmanager
def running(srv):
    with srv:
        thread = threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield srv
        finally:
            srv.shutdown()
            thread.join()


class ProxyCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"traffic.sqlite3"
        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        self.upstream.calls = []
        self.serve(self.upstream)
        self.payload(response())
        self.restart()
        def local(host, port, timeout):
            self.assertEqual((host, port), ("api.fireworks.ai", 443))
            return HTTPConnection("127.0.0.1", self.upstream.server_port, timeout=3)
        stub = patch("server.HTTPSConnection", side_effect=local)
        self.https = stub.start()
        self.addCleanup(stub.stop)

    def serve(self, srv):
        ctx = running(srv)
        self.addCleanup(ctx.__exit__, None, None, None)
        return ctx.__enter__()

    def restart(self):
        if hasattr(self, "proxy"):
            self.proxy.shutdown()
            self.proxy.server_close()
        self.proxy = self.serve(server.make_server(0, database=self.path))
        self.console = self.proxy.console

    def payload(self, obj):
        self.upstream.next = 200, {"Content-Type":"application/json"}, json.dumps(obj).encode()

    def send(self, raw=b"{}", path="/v1/responses", **extra):
        client = HTTPConnection("127.0.0.1", self.proxy.server_port, timeout=4)
        client.request("POST", path, raw, {"Authorization":"Bearer test-sentinel",
                       "Content-Type":"application/json", **extra})
        res = client.getresponse()
        data = res.read()
        client.close()
        return res.status, res.headers, data

    def rows(self, n=1):
        end = time.monotonic()+2
        while True:
            with self.proxy.ledger.transaction() as db:
                rows = [dict(r) for r in db.execute("SELECT * FROM requests ORDER BY id")]
            if len(rows) >= n or time.monotonic() > end:
                return rows
            time.sleep(.01)


class ProxyTests(ProxyCase):
    def test_wire_bytes_usage_price_and_no_credentials(self):
        raw = b' {  "input": "do not log this" } \n'
        status, _, data = self.send(raw, "/v1/responses?version=2")
        self.assertEqual((status, data), (200, self.upstream.next[2]))
        packed = gzip.compress(json.dumps(chat()).encode())
        self.upstream.next = 200, {"Content-Type":"application/json", "Content-Encoding":"gzip",
                                   "x-request-id":"receipt"}, packed
        status, headers, data = self.send(raw, "/v1/chat/completions")
        self.assertEqual((data, headers["x-request-id"], headers["Content-Encoding"]), (packed, "receipt", "gzip"))
        self.assertEqual(self.upstream.calls, [("/inference/v1/responses?version=2", raw, True),
                                               ("/inference/v1/chat/completions", raw, True)])
        for row in self.rows(2):
            self.assertEqual((row["model_answer"], row["cost_pico"], row["route"]), ("Picked up", 161200000, "model"))
            self.assertIsNone(row["site"])
            self.assertGreater(row["latency_ms"], 0)
        self.payload(chat("test-sentinel", "unlisted"))
        self.send()
        last = self.rows(3)[-1]
        self.assertIsNone(last["model_answer"])
        self.assertIsNone(last["cost_pico"])
        self.assertEqual(json.loads(last["usage"]), chat()["usage"])
        for word in (b"test-sentinel", b"do not log", b"Authorization"):
            self.assertNotIn(word, self.path.read_bytes())

    def test_error_body_no_follow_or_retry_cap_and_timeouts(self):
        self.upstream.next = 307, {"Location":"https://example.org"}, b"keep intact"
        code, headers, data = self.send()
        self.assertEqual((code, headers["Location"], data), (307, "https://example.org", b"keep intact"))
        self.https.side_effect = socket.timeout()
        self.assertEqual(self.send()[0], 504)
        self.https.side_effect = OSError()
        self.assertEqual(self.send()[0], 502)
        self.assertEqual(self.send()[0], 429)
        self.assertEqual(self.https.call_count, 3)
        self.assertEqual([r["forwarded"] for r in self.rows(4)], [1,1,1,0])
        for n in [True, 0, 4]:
            with self.assertRaises(ValueError):
                server.make_server(0, database=":memory:", budget=n)

    def test_internal_faults_fail_open(self):
        with patch.object(self.console, "decide", side_effect=TimeoutError()), \
             patch.object(self.console, "record", side_effect=RuntimeError()):
            self.assertEqual(self.send(b"bad json")[2], self.upstream.next[2])
        self.assertEqual(len(self.upstream.calls), 1)
        self.assertEqual(self.upstream.calls[0][1], b"bad json")

    def test_stream_flushed_before_completion(self):
        release = threading.Event()
        first = b'data: {"type":"response.created"}\n\n'
        tail = b'data: '+json.dumps(dict(type="response.completed",response=response())).encode()+b'\n\n'
        def stream(out):
            out.write(first)
            release.wait(3)
            out.write(tail)
        self.upstream.next = 200, {"Content-Type":"text/event-stream"}, stream
        client = HTTPConnection("127.0.0.1", self.proxy.server_port, timeout=1)
        client.request("POST", "/v1/responses", b'{"stream":true}')
        res = client.getresponse()
        try:
            self.assertEqual(res.read(len(first)), first)
        finally:
            release.set()
        self.assertEqual(res.read(), tail)
        client.close()
        self.assertEqual(self.rows()[0]["cost_pico"], 161200000)

    def test_retention_and_boundary(self):
        self.assertEqual(self.send(Origin="https://example.org")[0], 403)
        self.assertEqual(self.send(path="/v1/local-check")[0], 404)
        self.send()
        self.rows()
        with self.proxy.ledger.transaction() as db:
            db.execute("UPDATE requests SET time=?", (time.time()-RETENTION-1,))
        self.restart()
        self.assertEqual(self.rows(0), [])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_ultrafast_rate_and_billing_metadata(self):
        obj = response()
        obj["model"] = "deepseek-v4p1-flash-1214-ultrafast"
        obj["usage"].update(input_tokens_details={"cached_tokens": 1}, cost_details={"total": "12345"})
        self.payload(obj)
        self.send()
        self.assertEqual(self.rows()[0]["cost_pico"], 99*375000+7500+10*1500000)

    def test_price_is_never_guessed(self):
        usage = chat()["usage"]
        for delta in [dict(prompt_tokens_details={}), dict(cached_tokens=30), dict(total_tokens=2),
                      dict(prompt_tokens=True), dict(completion_tokens=-1)]:
            self.assertIsNone(pricing.nanodollars("glm-5p3", dict(usage, **delta)))
        self.assertIsNone(pricing.nanodollars("auto", usage))

    def test_outer_boundary_and_startup_storage_fault(self):
        with patch.object(self.console,"routing",side_effect=TimeoutError):
            self.assertEqual(self.send(b'{"input":"untouched"}')[0],200)
        self.assertEqual(self.rows()[0]["reason"],"pass through")
        self.assertEqual(len(self.upstream.calls),1)
        self.assertEqual(self.upstream.calls[0][1],b'{"input":"untouched"}')
        self.proxy=self.serve(server.make_server(0,database=self.path.parent))
        self.assertTrue(self.proxy.console.state()["fault"])
        self.assertEqual(self.send()[2],self.upstream.next[2])
        self.assertEqual(self.rows()[0]["route"],"model")
        self.assertEqual(len(self.upstream.calls),2)
