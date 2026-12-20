"""Single-user loopback base URL. No provider credentials in configuration or logs."""
import argparse
from contextlib import ExitStack
import json
import socket
import sqlite3
import sys
import threading
import time
from http.client import HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from ledger import CAPTURE, DATABASE, Ledger, metering, parse
from pricing import picodollars
from routing import Console, live, replay

ASSETS = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript"), "/zero.js": ("zero.js", "text/javascript")}
for font in ("DM", "Plex", "Instrument"):
    ASSETS[f"/fonts/{font}.woff2"] = (f"fonts/{font}.woff2", "font/woff2")
ROUTES = {"/v1/responses", "/v1/chat/completions"}
HOST = "api.fireworks.ai"
MAX_BUDGET = 3
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
       "te", "trailer", "transfer-encoding", "upgrade", "host", "content-length", "expect"}


def end_to_end(headers):
    skip = HOP.union(item.strip().lower() for val in headers.get_all("Connection", [])
                     for item in val.split(","))
    return [(k, v) for k, v in headers.items() if k.lower() not in skip]


def recorded_pickups():
    """Read the published Needle Studio measurements without opening a user ledger."""
    recorded = json.loads((BASE / "needle-run.json").read_bytes())
    rows = []
    for index, row in enumerate(recorded["rows"], 1):
        forwarded = row["route"] == "model"
        usage = ({k: row[k] for k in ("input_tokens", "cached_tokens", "output_tokens")}
                 if forwarded else None)
        rows.append(dict(id=index, mode=row["mode"], status=row["status"], route=row["route"],
                         comparison=row.get("comparison"), forwarded=forwarded, site="needle-studio",
                         usage=json.dumps(usage) if usage else None,
                         cost_pico=picodollars(recorded["model"], usage) if usage else None))
    compared = [r for r in rows if r["mode"] == "compare" and r["comparison"] == "same"]
    return dict(date=recorded["date"], model=recorded["model"], race=replay(compared), live=live(rows),
                events=[{k:r[k] for k in ("mode","status","route","comparison","forwarded")} for r in rows])


class Server(ThreadingHTTPServer):
    bind_host = "127.0.0.1"
    local_signin = True
    max_budget = MAX_BUDGET

    def __init__(self, port, database, budget, *, handler=None):
        if type(budget) is not int or not 1 <= budget <= self.max_budget:
            raise ValueError(f"Choose 1–{self.max_budget} provider attempts.")
        self.remaining = budget
        self.next_prune = time.monotonic()+3600
        self.mutex = threading.Lock()
        try:
            self.ledger = database if isinstance(database, Ledger) else Ledger(database)
            self.console = Console(self.ledger)
        except (sqlite3.Error, OSError, ValueError):
            if isinstance(database, Ledger):
                raise
            # No persistent evidence means routing must stay disabled. The
            # in-process log still records forwards until an operator restarts.
            if hasattr(self, "ledger"):
                self.ledger.close()
            self.ledger = Ledger(":memory:")
            self.console = Console(self.ledger)
            self.console.fault = True
        self.github = None
        if self.bind_host == "127.0.0.1" and self.local_signin:
            from github_signin import Device
            self.github = Device()
        super().__init__((self.bind_host, port), handler or Handler)

    def service_actions(self):
        if self.github:
            self.github.expire()
        if time.monotonic() >= self.next_prune:
            self.next_prune = time.monotonic()+3600
            try:
                with self.ledger.transaction():
                    self.ledger.prune()
            except Exception:
                self.console.fault = True

    def reserve(self):
        with self.mutex:
            if not self.remaining:
                return False
            self.remaining -= 1
            return True

    def handle_error(self, request, client_address):
        # Exception text and HTTP request lines can contain private data.
        pass

    def server_close(self):
        super().server_close()
        self.ledger.close()


class Handler(BaseHTTPRequestHandler):
    timeout = 60
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, obj, status=200, mime="application/json"):
        raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime if mime == "font/woff2" else mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def error(self, status, text):
        self.close_connection = True
        self.reply({"error": {"message": text}}, status)

    def allowed(self):
        host = "127.0.0.1:%d" % self.server.server_port
        if (self.headers.get_all("Host") != [host] or
                self.headers.get("Origin", "http://"+host) != "http://"+host or
                self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none")):
            self.error(403, "Local access only.")
            return False
        return True

    def state(self):
        return dict(self.server.console.state(), remaining=self.server.remaining, github=self.server.github is not None)

    def do_GET(self):
        if not self.allowed():
            return
        if self.path == "/api/history/needle-studio":
            try:
                self.reply(recorded_pickups())
            except (OSError, ValueError, TypeError, KeyError):
                self.error(503, "Recorded run unavailable.")
        elif self.path == "/api/state":
            try:
                self.reply(self.state())
            except (sqlite3.Error, OSError, ValueError):
                self.server.console.fault = True
                self.error(503, "Log unavailable. Code is off.")
        elif self.path in ASSETS:
            name, mime = ASSETS[self.path]
            self.reply((BASE / "web" / name).read_bytes(), mime=mime)
        else:
            self.error(404, "Not found.")

    def body(self, limit):
        sizes = self.headers.get_all("Content-Length", [])
        transfer = self.headers.get_all("Transfer-Encoding", [])
        if transfer == ["chunked"] and not sizes:
            raw = bytearray()
            while True:
                line = self.rfile.readline(1024)
                if not line.endswith(b"\r\n"):
                    raise ValueError()
                n = int(line.split(b";")[0].strip(), 16)
                if n < 0 or n + len(raw) > limit:
                    raise ValueError()
                raw.extend(self.rfile.read(n))
                if self.rfile.read(2) != b"\r\n":
                    raise ValueError()
                if n == 0:
                    return bytes(raw)
        if transfer or len(sizes) != 1 or not sizes[0].isascii() or not sizes[0].isdigit():
            raise ValueError()
        n = int(sizes[0])
        if n > limit:
            raise ValueError()
        raw = self.rfile.read(n)
        if len(raw) != n:
            raise ValueError()
        return raw

    def do_POST(self):
        if not self.allowed():
            return
        path = self.path.partition("?")[0]
        device = self.server.github and self.path in {"/api/github/start", "/api/github/poll"}
        if device or self.path in {"/api/scan", "/api/connect", "/api/enable", "/api/disable", "/api/reset"}:
            if self.headers.get_content_type() != "application/json":
                return self.error(415, "Use JSON.")
            try:
                data = parse(self.body(8192))
                if type(data) is not dict:
                    raise ValueError()
            except (ValueError, RecursionError):
                return self.error(400, "Invalid JSON.")
            try:
                if device:
                    current = self.server.console.state()
                    if data.get("id") != current["id"] or current["mode"] == "on":
                        raise ValueError("Scan changed. Refresh this page.")
                    if self.path.endswith("/start"):
                        return self.reply(self.server.github.start(current["id"], data.get("url")))
                    result = self.server.github.poll(current["id"],data.get("ticket"))
                    if "wait" in result:
                        return self.reply(result)
                    self.server.console.accept_private(current["id"],result)
                    return self.reply(self.state())
                self.server.console.change(self.path[5:], data)
                return self.reply(self.state())
            except ValueError as exc:
                return self.error(400, str(exc))
            except Exception:
                return self.error(503, "Could not complete this action.")
        if path not in ROUTES:
            return self.error(404, "Not found.")
        try:
            raw = self.body(64 * 1024 * 1024)
        except ValueError:
            return self.error(413, "Invalid body framing or request exceeds 64 MiB.")
        self.proxy(path, raw)

    def proxy(self, path, raw):
        started = time.monotonic()
        row = dict(time=time.time(), endpoint=path, mode="off", reason="not eligible",
                   route="model", forwarded=0, http_status=502)
        # This boundary ends before any send. Never retry after dispatch.
        with ExitStack() as stack:
            try:
                local = stack.enter_context(self.server.console.routing(self.path, raw, self.headers, row))
            except Exception:
                local = None
                row.update(route="model", model=None, reason="pass through", code_answer=None)
            if local is not None:
                return self.reply(local)
            self.forward(raw, row, started)

    def forward(self, raw, row, started):
        conn = None
        sent = False
        pending = b""
        try:
            if not self.server.reserve():
                row.update(http_status=429, reason="cap reached")
                return self.error(429, "Provider call cap reached. Restart the proxy to resume.")
            row["forwarded"] = 1
            conn = HTTPSConnection(HOST, 443, timeout=45)
            headers = dict(end_to_end(self.headers))
            conn.request("POST", "/inference"+self.path, raw, headers)
            res = conn.getresponse()
            row["http_status"] = res.status
            # read1 returns available bytes immediately, even for long-open SSE.
            # Close framing lets us relay both chunked and fixed-length bodies.
            self.close_connection = True
            self.send_response_only(res.status, res.reason)
            for k, v in end_to_end(res.headers):
                if k.lower() != "authorization":
                    self.send_header(k, v)
            if res.length is not None:
                self.send_header("Content-Length", str(res.length))
            self.send_header("Connection", "close")
            sent = True
            self.end_headers()
            capture = bytearray()
            while True:
                piece = res.read1(65536)
                if not piece:
                    break
                # For a fixed-length non-stream response keep the final chunk
                # until the log transaction finishes. SSE is never buffered.
                if res.length == 0 and res.headers.get_content_type() == "application/json":
                    pending = piece
                else:
                    self.wfile.write(piece)
                if len(capture) <= CAPTURE:
                    capture.extend(piece)
            if res.status == 200 and not res.length and len(capture) <= CAPTURE:
                try:
                    row.update(metering(bytes(capture), res.headers.get("Content-Encoding", "").lower(),
                                        res.headers.get_content_type(), self.headers))
                except Exception:
                    pass
        except Exception as exc:
            # Never retry a possibly billable send or replace a partial response.
            if not sent:
                row["http_status"] = 504 if isinstance(exc, (TimeoutError, socket.timeout)) else 502
                self.error(row["http_status"], "Fireworks did not return a response.")
        finally:
            if conn is not None:
                conn.close()
            row["latency_ms"] = (time.monotonic()-started)*1000
            try:
                self.server.console.record(row)
            except Exception:
                self.server.console.fault = True
            if pending:
                self.wfile.write(pending)


def make_server(port=8765, *, database=DATABASE, budget=MAX_BUDGET, new_take=False):
    server = Server(port, database, budget)
    if new_take:
        try:
            server.console.new_take()
        except Exception:
            server.server_close()
            raise
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--budget", type=int, choices=range(1, MAX_BUDGET+1), default=MAX_BUDGET)
    parser.add_argument("--new-take", action="store_true",
                        help="Start at Link with an empty recording log. Omit to resume after the call cap.")
    args = parser.parse_args()
    with make_server(budget=args.budget, new_take=args.new_take) as server:
        print(f"Tier Zero  http://127.0.0.1:8765  ·  {server.remaining} provider attempts", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
