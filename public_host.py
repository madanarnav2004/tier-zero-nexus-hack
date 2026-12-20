"""Public Cloud Run frontend. Browser controls and SDK routing use separate identifiers."""
import hashlib
import multiprocessing
import os
import re
import secrets
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from http.cookies import SimpleCookie, CookieError
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hosted import CloudLedger, Snapshot
from ledger import Ledger, RETENTION, parse
from routing import Console
from server import ASSETS, Handler, ROUTES, Server, end_to_end

COOKIE = "__Host-tierzero"
CONTROL = {"/api/scan", "/api/connect", "/api/enable", "/api/disable", "/api/reset", "/api/restart"}
HOST = re.compile(r"tier-zero-public-[a-z0-9-]+(?:\.[a-z0-9-]+)?\.run\.app")
SDK = re.compile(r"/w/([0-9a-f]{32})(/v1/[^?]+)(\?.*)?")
MAX_WORKERS = 14
PUBLIC_BUDGET = 21
IDLE = 900


def workspace(secret):
    # Only the cookie grants control. The public path is a write-only locator.
    return hashlib.sha256(bytes.fromhex(secret)).hexdigest()[:32]


def public_state(state, name):
    return dict(state, hosted=True, github=False,
                proxy_path="/w/"+name+"/v1" if state["connected"] else None)


class VisitorSnapshot(Snapshot):
    """Opening the website does not create a stored database."""
    armed = False
    next_write = 0
    interval = 1.05

    def load(self):
        data = super().load()
        self.armed = bool(data)
        return data

    def save(self, data):
        if self.armed:
            # Cloud Storage permits one update per object name per second.
            # The ledger lock already serializes writers in this workspace.
            delay = self.next_write - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            super().save(data)
            self.next_write = time.monotonic() + self.interval


class Worker(Server):
    """One loopback proxy process per visitor, with its own provider budget."""
    local_signin = False
    max_budget = PUBLIC_BUDGET

    def __init__(self, ledger, name):
        self.name = name
        super().__init__(0, ledger, self.max_budget, handler=WorkerHandler)
        with ledger.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS restart (singleton INTEGER PRIMARY KEY, after_id INTEGER)")
            # A cold start or worker eviction cannot silently refill the budget.
            used = db.execute("""SELECT count(*) FROM requests WHERE forwarded=1 AND
                               id > coalesce((SELECT after_id FROM restart WHERE singleton=1),0)""").fetchone()[0]
            self.remaining = max(0, self.max_budget-used)
            if not ledger.snapshot.armed:
                state = self.console.load(db)
                state["id"] = name[:24]
                self.console.save(db, state)
        ledger.snapshot.armed = True

    def restart(self, data):
        # The frontend holds an exclusive lease and retires this process before
        # admitting the next request. No running worker's counter is refilled.
        with self.ledger.transaction() as db:
            s = self.console.load(db)
            if data.get("id") != s["id"] or not s["connected"] or self.remaining:
                raise ValueError()
            db.execute("INSERT OR REPLACE INTO restart SELECT 1, coalesce(max(id),0) FROM requests")
            if s["mode"] == "on":
                s["mode"] = "compare"
                self.console.save(db, s)


class WorkerHandler(Handler):
    def state(self):
        return public_state(super().state(), self.server.name)

    def do_POST(self):
        if self.path == "/api/restart" and self.allowed():
            try:
                data = parse(self.body(8192))
                if type(data) is not dict:
                    raise ValueError()
                self.server.restart(data)
            except (ValueError, RecursionError):
                return self.error(400, "Restart is available at the provider cap.")
            return self.reply(dict(self.state(), remaining=self.server.max_budget))
        if self.path.partition("?")[0] in ROUTES:
            with self.server.ledger.lock:
                if not self.server.console.load(self.server.ledger.db)["connected"]:
                    return self.error(404, "Connect a repository first.")
        super().do_POST()


def run_worker(directory, name, create, ready):
    try:
        snapshot = VisitorSnapshot(os.environ["TIER_ZERO_BUCKET"], name+".sqlite3")
        ledger = CloudLedger(Path(directory)/"traffic.sqlite3", snapshot)
        if not create and not snapshot.armed:
            ledger.close()
            ready.send(None)
            return
        with Worker(ledger, name) as worker:
            ready.send(worker.server_port)
            ready.close()
            worker.serve_forever()
    except Exception:
        # Don't print exceptions, payloads or headers to a managed log.
        pass
    finally:
        ready.close()


class Process:
    def __init__(self, name, create, target):
        self.directory = TemporaryDirectory()
        self.active = 0
        self.retired = False
        self.last = time.monotonic()
        ctx = multiprocessing.get_context("spawn")
        reader, writer = ctx.Pipe(duplex=False)
        self.child = ctx.Process(target=target, args=(self.directory.name, name, create, writer), daemon=True)
        try:
            self.child.start()
            writer.close()
            if not reader.poll(30):
                raise TimeoutError()
            self.port = reader.recv()
            if self.port is None:
                raise FileNotFoundError()
        except BaseException:
            self.close()
            raise
        finally:
            reader.close()
            writer.close()

    def close(self):
        if self.child.is_alive():
            self.child.terminate()
        if self.child.pid:
            self.child.join(2)
            if self.child.is_alive():
                self.child.kill()
                self.child.join()
        self.child.close()
        self.directory.cleanup()


class PublicServer(ThreadingHTTPServer):
    """Bounded process pool. Parallel provider requests never hold the pool lock."""
    def __init__(self, address, *, target=run_worker):
        self.target = target
        self.workers = {}
        self.lock = threading.Condition()
        self.starting = set()
        self.scans = deque()
        self.starts = deque()
        self.scanners = threading.BoundedSemaphore(2)
        ledger = Ledger(":memory:")
        self.blank = dict(Console(ledger).state(), remaining=PUBLIC_BUDGET)
        ledger.close()
        super().__init__(address, PublicHandler)

    @staticmethod
    def limited(queue, limit):
        now = time.monotonic()
        while queue and now-queue[0] > 60:
            queue.popleft()
        if len(queue) >= limit:
            return True
        queue.append(now)
        return False

    @contextmanager
    def lease(self, name, endpoint):
        exclusive = endpoint == "/api/restart"
        with self.lock:
            if not self.lock.wait_for(lambda: name not in self.starting, timeout=30):
                raise BlockingIOError()
            if endpoint == "/api/scan" and self.limited(self.scans, 20):
                raise BlockingIOError()
            worker = self.workers.get(name)
            if worker and not worker.child.is_alive() and not worker.active:
                self.workers.pop(name).close()
                worker = None
            if worker:
                if worker.retired or exclusive and worker.active:
                    raise BlockingIOError()
                worker.active += 1
            else:
                if self.limited(self.starts, 40):
                    raise BlockingIOError()
                if len(self.workers)+len(self.starting) >= MAX_WORKERS:
                    idle = [k for k,w in self.workers.items() if not w.active]
                    if not idle:
                        raise BlockingIOError()
                    self.workers.pop(min(idle, key=lambda k:self.workers[k].last)).close()
            if exclusive or not worker:
                self.starting.add(name)
        try:
            if not worker:
                worker = Process(name, endpoint == "/api/scan", self.target)
                with self.lock:
                    self.workers[name] = worker
                    worker.active = 1
                    if not exclusive:
                        self.starting.discard(name)
                        self.lock.notify_all()
            yield worker
        finally:
            with self.lock:
                if worker:
                    worker.active -= 1
                    worker.last = time.monotonic()
                    if not worker.active and worker.retired:
                        self.workers.pop(name).close()
                self.starting.discard(name)
                self.lock.notify_all()

    def service_actions(self):
        with self.lock:
            for name, worker in list(self.workers.items()):
                if not worker.active and time.monotonic()-worker.last > IDLE:
                    self.workers.pop(name).close()

    def server_close(self):
        super().server_close()
        with self.lock:
            for worker in self.workers.values():
                worker.close()
            self.workers.clear()

    def handle_error(self, request, client_address):
        pass


class PublicHandler(Handler):
    def allowed(self):
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or not HOST.fullmatch(hosts[0]):
            self.error(403, "Use the service URL.")
            return False
        if self.command == "GET" and self.path in ASSETS:
            return True
        origin = self.headers.get_all("Origin", [])
        if ((origin and origin != ["https://"+hosts[0]]) or
                (self.path in CONTROL and not origin) or
                self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none")):
            self.error(403, "Use the dashboard on this site.")
            return False
        return True

    def owner(self):
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except CookieError:
            return
        if COOKIE in jar and re.fullmatch("[0-9a-f]{64}", jar[COOKIE].value):
            return workspace(jar[COOKIE].value)

    def end_headers(self):
        if getattr(self, "new_cookie", None):
            self.send_header("Set-Cookie", f"{COOKIE}={self.new_cookie}; Path=/; Max-Age={RETENTION}; "
                             "Secure; HttpOnly; SameSite=Strict")
            self.new_cookie = None
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def blank(self, name):
        self.reply(public_state(dict(self.server.blank, id=name[:24]), name))

    def do_GET(self):
        self.path = self.path.partition("?")[0]
        if self.path != "/api/state":
            return super().do_GET()
        if not self.allowed():
            return
        name = self.owner()
        if not name:
            self.new_cookie = secrets.token_hex(32)
            return self.blank(workspace(self.new_cookie))
        self.dispatch(name, self.path, None)

    def do_POST(self):
        if not self.allowed():
            return
        if self.path in CONTROL:
            name = self.owner()
            if not name:
                return self.error(403, "Allow site cookies and reload.")
            if self.headers.get_content_type() != "application/json":
                return self.error(415, "Use JSON.")
            endpoint = self.path
            limit = 8192
        else:
            match = SDK.fullmatch(self.path)
            if not match or match[2] not in ROUTES:
                return self.error(404, "Use the base_url from Connect.")
            name, endpoint = match[1], match[2]+(match[3] or "")
            auth = self.headers.get_all("Authorization", [])
            if (len(auth) != 1 or not re.fullmatch(r"Bearer [^\s,]+", auth[0])
                    or auth[0].startswith("Bearer eyJ") or "X-Serverless-Authorization" in self.headers):
                return self.error(401, "Use your app’s Fireworks credentials.")
            limit = 32*1024*1024
        try:
            raw = self.body(limit)
        except ValueError:
            return self.error(413, "Invalid or oversized request.")
        if endpoint == "/api/scan":
            if not self.server.scanners.acquire(False):
                return self.error(429, "Scan busy. Try again shortly.")
            try:
                return self.dispatch(name, endpoint, raw)
            finally:
                self.server.scanners.release()
        self.dispatch(name, endpoint, raw)

    def dispatch(self, name, endpoint, raw):
        self.close_connection = True
        self.relaying = False
        try:
            with self.server.lease(name, endpoint) as worker:
                self.relay(worker, endpoint, raw)
        except FileNotFoundError:
            if endpoint == "/api/state":
                return self.blank(name)
            self.error(404, "Connect a repository first.")
        except BlockingIOError:
            if not self.relaying:
                self.error(429, "Proxy busy. Try again shortly.")
        except (OSError, EOFError, HTTPException, ValueError):
            if not self.relaying:
                self.error(503, "Proxy unavailable. Refresh the dashboard.")

    def relay(self, worker, endpoint, raw):
        # Never forward the browser cookie, cloud identity or platform headers.
        headers = {"Content-Type":"application/json"}
        if endpoint.startswith("/v1/"):
            headers = {k:v for k,v in end_to_end(self.headers)
                       if not k.lower().startswith(("x-serverless-", "x-forwarded-", "x-goog-", "x-cloud-"))
                       and k.lower() not in ("cookie", "forwarded", "traceparent", "tracestate", "origin", "referer")}
            if "authorization" not in {k.lower() for k in headers}:
                return self.error(400, "Invalid authorization framing.")
        conn = HTTPConnection("127.0.0.1", worker.port, timeout=95)
        try:
            conn.request(self.command, endpoint, raw, headers)
            res = conn.getresponse()
            # A failed snapshot fences the old writer. Restore the last durable
            # evidence in a fresh process, with code off until explicit approval.
            if ((endpoint == "/api/restart" and res.status == 200) or
                    (endpoint == "/api/state" and res.status == 503)):
                worker.retired = True
            self.relaying = True
            self.send_response_only(res.status, res.reason)
            for key, value in end_to_end(res.headers):
                if key.lower() not in ("set-cookie", "authorization", "x-serverless-authorization"):
                    self.send_header(key, value)
            if res.length is not None:
                self.send_header("Content-Length", str(res.length))
            self.send_header("Connection", "close")
            self.end_headers()
            while True:
                chunk = res.read1(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        finally:
            conn.close()


if __name__ == "__main__":
    if os.environ.get("K_SERVICE") != "tier-zero-public":
        raise SystemExit("Use server.py for local operation.")
    with PublicServer(("0.0.0.0", int(os.environ["PORT"]))) as server:
        server.serve_forever()
