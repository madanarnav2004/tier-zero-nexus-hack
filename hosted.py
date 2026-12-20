"""Separate IAM-only Cloud Run entry point. No ambient Fireworks credentials."""
import json
import os
import re
import sys
import time
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPSConnection
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
from server import Handler, Server, MAX_BUDGET, ROUTES
from ledger import Ledger

OBJECT = "traffic.sqlite3"


class Snapshot:
    """One writer, one private object. Never open SQLite on a network mount."""
    def __init__(self, bucket, name=OBJECT):
        if not re.fullmatch("[a-z0-9-]{3,63}", bucket) or not re.fullmatch(r"(?:traffic|[0-9a-f]{32})\.sqlite3", name):
            raise ValueError("Invalid snapshot location")
        self.name = name
        self.base = "/storage/v1/b/"+bucket+"/o"
        self.generation = "0"

    def request(self, method, path, data=None):
        meta = HTTPConnection("metadata.google.internal", timeout=3)
        storage = HTTPSConnection("storage.googleapis.com", timeout=8)
        try:
            meta.request("GET", "/computeMetadata/v1/instance/service-accounts/default/token",
                         headers={"Metadata-Flavor": "Google"})
            response = meta.getresponse()
            if response.status != 200 or response.getheader("Metadata-Flavor") != "Google":
                raise OSError("Runtime identity unavailable")
            token = json.loads(response.read())["access_token"]
            storage.request(method, path, data, {"Content-Type":"application/octet-stream",
                                                "Authorization":"Bearer "+token})
            response = storage.getresponse()
            return response.status, response.getheader("x-goog-generation"), response.read()
        finally:
            meta.close()
            storage.close()

    def load(self):
        status, generation, data = self.request("GET", self.base+"/"+self.name+"?alt=media")
        if status == 404:
            return
        if status != 200 or not generation or not generation.isdecimal() or not data.startswith(b"SQLite format 3\0"):
            raise OSError("Could not read the private snapshot")
        self.generation = generation
        return data

    def save(self, data):
        path = "/upload"+self.base+"?uploadType=media&name="+self.name+"&ifGenerationMatch="+self.generation
        # Only retry the conditional object upload, never an inference.
        for delay in (0, 1.1, 2.2, 4.4):
            if delay:
                time.sleep(delay)
            status, _, content = self.request("POST", path, data)
            if status not in (429, 500, 502, 503, 504):
                break
        if status != 200:
            raise OSError("Snapshot write failed or another writer took ownership")
        self.generation = json.loads(content)["generation"]


class CloudLedger(Ledger):
    """Flush only changed commits. Never overwrite a competing revision's state."""
    def __init__(self, path, snapshot):
        self.snapshot = snapshot
        self.path = path
        self.stale = False
        data = snapshot.load()
        if data:
            path.write_bytes(data)
        super().__init__(path)

    @contextmanager
    def transaction(self):
        with self.lock:
            if self.stale:
                raise OSError("Snapshot unavailable")
            before = self.db.total_changes
            with super().transaction() as db:
                yield db
            if db.total_changes != before:
                try:
                    self.snapshot.save(self.path.read_bytes())
                except Exception:
                    self.stale = True
                    raise


class HostedHandler(Handler):
    def allowed(self):
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if (not re.fullmatch(r"tier-zero-nexus-[a-z0-9.-]+\.run\.app", host)
                or origin and origin != "https://"+host
                or self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin","none")):
            self.error(403, "Use the protected service URL.")
            return False
        if self.path.partition("?")[0] in ROUTES:
            # Google IAM checks X-Serverless-Authorization. Never let a Google
            # identity token carried in Authorization travel on to Fireworks.
            auth = self.headers.get_all("Authorization", [])
            if (not self.headers.get("X-Serverless-Authorization") or len(auth) != 1
                    or not auth[0].startswith("Bearer ") or auth[0].startswith("Bearer eyJ")):
                self.error(401, "Use separate Cloud Run and Fireworks authorization.")
                return False
        for key in list(self.headers):
            if (key.lower().startswith(("x-serverless-", "x-forwarded-", "x-goog-", "x-cloud-"))
                    or key.lower() in ("cookie","forwarded","traceparent","tracestate")):
                del self.headers[key]
        return True



class HostedServer(Server):
    bind_host = "0.0.0.0"


if __name__ == "__main__":
    if os.getenv("K_SERVICE") != "tier-zero-nexus":
        raise SystemExit("Use server.py for local operation.")
    with TemporaryDirectory() as directory:
        ledger = CloudLedger(Path(directory)/OBJECT, Snapshot(os.environ["TIER_ZERO_BUCKET"]))
        with HostedServer(int(os.environ["PORT"]), ledger, MAX_BUDGET, handler=HostedHandler) as server:
            server.serve_forever()
