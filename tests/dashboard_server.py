"""Exercise the real dashboard on a private DB with local-only HTTP and fixture archives."""
import sys
from pathlib import Path
from unittest.mock import patch
sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (1,0)]


def local_only(event, args):
    if event == "socket.connect" and args[1][0] != "127.0.0.1":
        raise PermissionError("Browser tests are local only")


sys.addaudithook(local_only)
from test_proxy import ProxyCase, response
from test_public_repo import SHA, PICKUP, tar, tarfile
import public_repo
import server
import json


def github(host, path, *_):
    if "/missing/" in path:
        raise ValueError(public_repo.UNAVAILABLE)
    if host == "api.github.com":
        return SHA
    body = b"pass" if "/empty/" in path else PICKUP
    return tar(("root/shop/pickup.py", tarfile.REGTYPE, body))


class Browser(ProxyCase):
    def restart(self):
        port = 0
        if hasattr(self, "proxy"):
            port = self.proxy.server_port
            self.proxy.shutdown()
            self.proxy.server_close()
        self.proxy = self.serve(server.make_server(port,database=self.path))
        self.console = self.proxy.console

    def click(self, text):
        if not self.proxy.remaining and self.console.state()["mode"] != "on":
            self.restart()
        rule = self.console.state()["report"]["candidate"]
        self.payload(response(text))
        raw = json.dumps(dict(model=rule["model"], instructions=rule["instructions"], input="collected"))
        before = len(self.rows(0))
        assert self.send(raw)[0] == 200
        assert len(self.rows(before+1)) == before+1


case = Browser()
case.setUp()
try:
    with patch("public_repo.get",side_effect=github):
        print(case.proxy.server_port,flush=True)
        for line in sys.stdin:
            action=line.strip()
            if action=="miss":
                case.click("Different label")
            elif action.isdigit():
                for _ in range(int(action)):
                    case.click("Picked up")
            print(len(case.upstream.calls),flush=True)
finally:
    case.doCleanups()
