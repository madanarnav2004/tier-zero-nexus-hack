import json
from http.client import HTTPConnection
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from http.server import ThreadingHTTPServer

import scanner
from test_proxy import running, ProxyCase, response
import subprocess
import public_repo

NEEDLE = Path(__file__).resolve().parents[1] / "examples" / "needle-studio"
sys.path.insert(0, str(NEEDLE))
import app


class NeedleTests(unittest.TestCase):
    def test_app_no_background_requests_or_leaks(self):
        with running(ThreadingHTTPServer(("127.0.0.1", 0), app.Desk)) as srv:
            gateway = srv.gateway = Mock()
            def call(path, method="GET", **headers):
                conn = HTTPConnection("127.0.0.1", srv.server_port)
                conn.request(method, path, headers={"Content-Type":"application/json", **headers})
                res = conn.getresponse()
                data = res.read()
                conn.close()
                return res.status, data
            self.assertIn(b"Pickup desk", call("/")[1])
            self.assertEqual(call("/.env")[0], 404)
            self.assertEqual(len(json.loads(call("/orders")[1])), 3)
            self.assertEqual(call("/pickup/4019", "POST", Origin="https://example.org")[0], 403)
            self.assertEqual(call("/pickup/other", "POST")[0], 404)
            gateway.responses.create.assert_not_called()
            gateway.responses.create.return_value.output_text = "From the model"
            self.assertEqual(json.loads(call("/pickup/4019","POST")[1]), {"label":"From the model"})
            rule = scanner.scan(str(NEEDLE))
            self.assertEqual(rule["problems"], [])
            gateway.responses.create.assert_called_once_with(input="cutting", model="auto",
                instructions=rule["candidate"]["instructions"])
            gateway.responses.create.side_effect = RuntimeError("private information")
            self.assertNotIn(b"private", call("/pickup/4019","POST")[1])




class SDKTests(ProxyCase):
    @unittest.skipUnless((NEEDLE/".venv/bin/python").exists(), "Install the example's own SDK venv")
    def test_actual_desk_and_sdk_get_a_label_when_proxy_decision_throws(self):
        report = scanner.scan(str(NEEDLE))
        report.update(name="owner/shop", url="https://github.com/owner/shop", commit="a"*40)
        with patch.object(public_repo,"inspect",return_value=report):
            self.console.change("scan",{"url":report["url"]})
        self.console.change("connect",{"id":self.console.state()["id"]})
        self.payload(response("Provider fallback"))
        # Isolated interpreter, no real credentials, fail closed on any non-local socket.
        program = """
import sys
sys.path.insert(0, str(__import__("pathlib").Path.cwd()))
def guard(event,args):
    if event == "socket.connect" and args[1][0] != "127.0.0.1":
        raise PermissionError()
sys.addaudithook(guard)
import app, threading, json
from http.client import HTTPConnection
with app.client() as sdk, app.ThreadingHTTPServer(("127.0.0.1",0),app.Desk) as srv:
    srv.gateway = sdk
    sdk.base_url = "http://127.0.0.1:"+sys.argv[1]+"/v1"
    threading.Thread(target=srv.handle_request,daemon=True).start()
    conn=HTTPConnection("127.0.0.1",srv.server_port,timeout=6)
    conn.request("POST","/pickup/4018",headers={"Content-Type":"application/json"})
    res=conn.getresponse()
    assert res.status==200 and json.loads(res.read())=={"label":"Provider fallback"}
    conn.close()
"""
        with patch.object(self.console,"decide",side_effect=RuntimeError("forced")) as decision:
            run = subprocess.run([str(NEEDLE/".venv/bin/python"), "-IB", "-c", program, str(self.proxy.server_port)],
                                 env={"FIREWORKS_API_KEY":"test-sentinel"}, cwd=NEEDLE,
                                 timeout=15, capture_output=True)
        self.assertEqual(run.returncode,0,run.stderr)
        decision.assert_called_once()
        self.assertEqual(len(self.upstream.calls),1)
        path,raw,authorized=self.upstream.calls[0]
        self.assertTrue(authorized)
        self.assertEqual(path,"/inference/v1/responses")
        self.assertEqual(json.loads(raw),dict(input="at_counter",model="auto",
                                             instructions=report["candidate"]["instructions"]))
        self.assertEqual(self.rows()[0]["reason"],"pass through")
