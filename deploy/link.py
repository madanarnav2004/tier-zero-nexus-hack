"""Opt-in local connection to the separate IAM-protected Cloud Run service."""
import os
import re
import subprocess
import sys
from http.client import HTTPSConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import ASSETS, Handler, ROUTES, end_to_end

ACTIONS = {"/api/"+a for a in ("scan","connect","enable","disable","reset")}


def destination():
    """Resolve only the named IAM service in the operator's explicit project."""
    project = os.environ.get("TIER_ZERO_PROJECT")
    region = os.environ.get("TIER_ZERO_REGION")
    if not project or not region:
        raise ValueError("Set TIER_ZERO_PROJECT and TIER_ZERO_REGION.")
    url = subprocess.check_output(
        ["gcloud","run","services","describe","tier-zero-nexus",
         "--project="+project,"--region="+region,"--format=value(status.url)"],
        stderr=subprocess.DEVNULL, timeout=20).decode().strip()
    match = re.fullmatch(r"https://(tier-zero-nexus-[a-z0-9-]+(?:\.[a-z0-9-]+)?\.run\.app)", url)
    if not match:
        raise ValueError("Invalid Cloud Run service URL.")
    return project, match[1]


class Link(Handler):
    def do_GET(self):
        if self.path in ASSETS:
            return super().do_GET()
        if self.path != "/api/state":
            return self.error(404, "Not found.")
        if self.allowed():
            self.relay(None)

    def do_POST(self):
        if not self.allowed():
            return
        if self.path not in ACTIONS and self.path not in ROUTES:
            return self.error(404, "Not found.")
        try:
            raw = self.body(32*1024*1024)
        except ValueError:
            return self.error(413, "Invalid request or exceeds the hosted limit.")
        self.relay(raw)

    def relay(self, raw):
        self.close_connection = True
        conn = HTTPSConnection(self.server.host, timeout=100)
        sent = False
        try:
            # No credentials in process arguments, files, redirects or browser JS.
            identity = subprocess.check_output(["gcloud", "auth", "print-identity-token",
                       "--project="+self.server.project], stderr=subprocess.DEVNULL, timeout=12).decode().strip()
            headers = {k:v for k,v in end_to_end(self.headers)
                       if k.lower() not in ("cookie","origin","referer","x-serverless-authorization")
                       and (k.lower() != "authorization" or self.path in ROUTES)}
            headers["X-Serverless-Authorization"] = "Bearer "+identity
            conn.request(self.command,self.path,raw,headers)
            reply = conn.getresponse()
            self.send_response_only(reply.status)
            for key,value in end_to_end(reply.headers):
                if key.lower() not in ("authorization","x-serverless-authorization","set-cookie"):
                    self.send_header(key,value)
            self.send_header("Connection","close")
            sent = True
            self.end_headers()
            while True:
                piece = reply.read1(65536)
                if not piece:
                    break
                self.wfile.write(piece)
        except Exception:
            if not sent:
                self.error(502,"Cloud connection unavailable. Check gcloud sign-in.")
        finally:
            conn.close()


class LocalLink(ThreadingHTTPServer):
    def __init__(self, address, handler):
        self.project, self.host = destination()
        super().__init__(address, handler)

    def handle_error(self, request, client_address):
        pass


if __name__ == "__main__":
    try:
        link = LocalLink(("127.0.0.1",8765),Link)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    except (subprocess.SubprocessError, OSError):
        raise SystemExit("Check gcloud, the selected service and loopback port.") from None
    with link as server:
        print("Tier Zero · protected Cloud Run via http://127.0.0.1:8765",flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
