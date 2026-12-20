"""Needle Studio's single-user pickup desk."""
import json
import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from shop.pickup import describe_pickup

HERE = Path(__file__).resolve().parent
ORDERS = {
    "4018": ("Linen overshirt", "Indigo", "at_counter"),
    "4019": ("Pleated trousers", "Sage", "cutting"),
    "4020": ("Camp collar shirt", "Clay", "collected"),
}


def client():
    # No SDK request logs, ambient proxies, redirects, or automatic resends.
    logging.disable(logging.CRITICAL)
    from openai import OpenAI, DefaultHttpxClient

    key = os.getenv("FIREWORKS_API_KEY")
    if not key and (HERE / ".env").is_file():
        for line in (HERE / ".env").read_text().splitlines():
            if line.startswith("FIREWORKS_API_KEY="):
                key = line.partition("=")[2].strip().strip("\"'")
    if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise SystemExit("Set FIREWORKS_API_KEY in Needle Studio’s .env.")
    return OpenAI(
        api_key=key,
        base_url="http://127.0.0.1:8765/v1",
        max_retries=0, timeout=55,
        http_client=DefaultHttpxClient(trust_env=False, follow_redirects=False),
    )


class Desk(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, obj, status=200):
        html = isinstance(obj, bytes)
        data = obj if html else json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json")+"; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        host = f"127.0.0.1:{self.server.server_port}"
        return (self.headers.get_all("Host") == [host]
                and self.headers.get("Origin", "http://"+host) == "http://"+host
                and self.headers.get("Sec-Fetch-Site", "none") in ("same-origin", "none"))

    def do_GET(self):
        if not self.local():
            return self.send({}, 403)
        if self.path == "/":
            self.send((HERE / "index.html").read_bytes())
        elif self.path == "/orders":
            self.send({k: v[:2] for k, v in ORDERS.items()})
        else:
            self.send({}, 404)

    def do_POST(self):
        if not self.local() or self.headers.get("Content-Type") != "application/json":
            return self.send({}, 403)
        order = ORDERS.get(self.path.removeprefix("/pickup/"))
        if not self.path.startswith("/pickup/") or not order:
            return self.send({}, 404)
        try:
            label = describe_pickup(self.server.gateway, order[2])
            if not label:
                raise ValueError()
        except Exception as exc:
            status = getattr(exc, "status_code", 0)
            message = {429: "Request limit reached", 401: "Check your Fireworks key",
                       403: "Check model access"}.get(status, "Label unavailable")
            return self.send({"error": message}, status if status in (401,403,429) else 502)
        self.send({"label": label})


if __name__ == "__main__":
    with client() as gateway, ThreadingHTTPServer(("127.0.0.1", 8766), Desk) as server:
        server.gateway = gateway
        print("Needle Studio  http://127.0.0.1:8766", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
