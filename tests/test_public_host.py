"""Real worker processes and HTTP. All network destinations in this suite are loopback."""
import functools
import json
import os
import subprocess
import tarfile
import tempfile
import time
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import public_host as host
import public_repo
from test_proxy import Receiver, response, running
from test_public_repo import URL, PICKUP, SHA, tar

HOST = "tier-zero-public-abc-test.a.run.app"
ORIGIN = "https://"+HOST
AUTH = {"Authorization":"Bearer test-sentinel"}


def isolated_worker(storage, port, directory, name, create, ready):
    """Exercise the deployed entry point with a file in place of the GCS object."""
    def store(self, method, path, data=None):
        target = Path(storage)/self.name
        if method == "GET":
            return (200, "1", target.read_bytes()) if target.exists() else (404, None, b"")
        target.write_bytes(data)
        return 200, None, b'{"generation":"1"}'

    def upstream(domain, dest, timeout):
        assert (domain, dest) == ("api.fireworks.ai", 443)
        return HTTPConnection("127.0.0.1", port, timeout=4)

    def github(domain, path, *_):
        if domain == "api.github.com":
            return SHA
        assert domain == "codeload.github.com"
        return tar(("root/shop/pickup.py", tarfile.REGTYPE, PICKUP))

    with patch.dict(os.environ, TIER_ZERO_BUCKET="test-public"), \
            patch.object(host.VisitorSnapshot, "interval", 0), patch.object(host.VisitorSnapshot, "request", store), \
            patch.object(public_repo, "get", github), \
            patch("server.HTTPSConnection", upstream):
        host.run_worker(directory, name, create, ready)


def broken_worker(*args):
    with patch("routing.Console.decide", side_effect=RuntimeError("routing unavailable")):
        isolated_worker(*args)


class Sink(Receiver):
    def do_POST(self):
        self.server.received = self.headers
        super().do_POST()


class PublicTest(unittest.TestCase):
    def test_pace_durable_writes_and_retry_only_the_same_generation(self):
        snap = host.VisitorSnapshot("one-bucket","a"*32+".sqlite3")
        success = (200,None,b'{"generation":"9"}')
        with patch.object(snap, "request", side_effect=[success,(429,None,b""),(503,None,b""),success]) as send, \
                patch("time.monotonic", return_value=40), patch("time.sleep") as sleep:
            snap.save(b"empty")
            send.assert_not_called()
            snap.armed = True
            snap.save(b"first")
            snap.save(b"second")
            self.assertEqual(send.call_count,4)
            self.assertAlmostEqual(sleep.call_args_list[0].args[0],1.05)
            self.assertEqual([call.args[0] for call in sleep.call_args_list[1:]],[1.1,2.2])
            for call in send.call_args_list[1:]:
                self.assertIn("ifGenerationMatch=9",call.args[1])
                self.assertEqual(call.args[2],b"second")
        with self.assertRaises(ValueError):
            host.VisitorSnapshot("one-bucket","../traffic.sqlite3")

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.storage = Path(directory.name)
        self.provider = self.serve(ThreadingHTTPServer(("127.0.0.1",0), Sink))
        self.provider.calls = []
        self.answer()
        target = functools.partial(isolated_worker, directory.name, self.provider.server_port)
        self.server = self.serve(host.PublicServer(("127.0.0.1",0), target=target))

    def serve(self, srv):
        ctx = running(srv)
        self.addCleanup(ctx.__exit__,None,None,None)
        return ctx.__enter__()

    def answer(self, text="Picked up"):
        body = json.dumps(response(text)).encode()
        self.provider.next = 200, {"Content-Type":"application/json","Set-Cookie":"unsafe=1",
                                   "Content-Length":str(len(body)), "X-Request-ID":"receipt"}, body

    def request(self, path="/api/state", body=None, cookie=None, expect=200, **headers):
        if cookie:
            headers["Cookie"] = cookie
        if body is not None:
            headers.setdefault("Content-Type", "application/json")
            if path.startswith("/api/"):
                headers.setdefault("Origin", ORIGIN)
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=8)
        conn.request("GET" if body is None else "POST", path, body, {"Host":HOST, **headers})
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        self.assertEqual(res.status, expect, raw[:160])
        self.headers = res.headers
        return json.loads(raw) if res.headers.get_content_type()=="application/json" else raw

    def visitor(self):
        state = self.request()
        cookie = self.headers["Set-Cookie"]
        for option in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(option, cookie)
        self.assertIsNone(state["proxy_path"])
        self.assertFalse(state["github"])
        return cookie.split(";")[0], state

    def connect(self):
        cookie, state = self.visitor()
        report = self.request("/api/scan", dict(id=state["id"],url=URL), cookie)
        self.assertIsNone(report["proxy_path"])
        state = self.request("/api/connect", dict(id=report["id"]), cookie)
        self.assertRegex(state["proxy_path"], r"^/w/[0-9a-f]{32}/v1$")
        rule = state["report"]["candidate"]
        payload = dict(model=rule["model"], instructions=rule["instructions"], input="collected")
        self.assertNotIn(cookie.split("=")[1],json.dumps(state))
        return cookie, state, payload

    def test_no_public_controls_or_shared_log(self):
        self.assertIn(b"Tier Zero", self.request("/?ref=github", **{"Sec-Fetch-Site":"cross-site"}))
        self.request(Host="different.run.app",expect=403)
        cookie, initial = self.visitor()
        self.assertFalse(list(self.storage.iterdir()))
        self.request(cookie=cookie,Origin="https://other.test",expect=403)
        self.request("/api/scan",{},expect=403)
        self.request("/api/scan",{},cookie,expect=403,Origin="null")
        self.request("/api/github/start",{},cookie,expect=404)
        self.request("/v1/responses",{},expect=404,**AUTH)
        self.request("/w/"+"0"*32+"/v1/responses",{},expect=404,**AUTH)
        self.assertFalse(list(self.storage.iterdir()))
        cookie1, one, payload = self.connect()
        cookie2, two, _ = self.connect()
        self.assertNotEqual(one["proxy_path"],two["proxy_path"])
        self.assertEqual(self.request(cookie=cookie),initial)
        url = one["proxy_path"]+"/responses"
        self.request(url,{},expect=401)
        self.request(url,{},expect=401,Authorization="Bearer eyJidentity")
        self.request(url,{},expect=401,**AUTH,**{"X-Serverless-Authorization":"Bearer internal"})
        self.request(one["proxy_path"]+"/api/state",expect=404)
        self.request("/api/enable",dict(id=one["id"],approved=True),cookie2,expect=400)
        self.request("/api/restart",dict(id=one["id"]),cookie1,expect=400)
        self.assertFalse(self.provider.calls)
        self.assertEqual(self.request(url,payload,cookie2,**AUTH,**{"X-Forwarded-For":"hidden",
                         "X-Goog-Identity":"hidden", "X-Cloud-Trace-Context":"hidden"}),response())
        self.assertIsNone(self.headers.get("Set-Cookie"))
        self.assertEqual(self.headers.get("X-Request-ID"),"receipt")
        self.assertEqual(self.provider.calls,[("/inference/v1/responses",json.dumps(payload).encode(),True)])
        for key in ("Cookie","X-Goog-Identity","X-Forwarded-For","X-Cloud-Trace-Context"):
            self.assertNotIn(key,self.provider.received)
        self.assertEqual(self.request(cookie=cookie2),two)
        current = self.request(cookie=cookie1)
        self.assertEqual((current["compared"],current["remaining"]),(1,20))
        for file in self.storage.iterdir():
            for value in (b"test-sentinel",cookie1.encode().split(b"=")[1],cookie2.encode().split(b"=")[1]):
                self.assertNotIn(value,file.read_bytes())

    def test_recorded_run_is_read_only_and_independent(self):
        replay = self.request("/api/history/needle-studio")
        self.assertNotIn("Set-Cookie", self.headers)
        self.assertFalse(self.server.workers)
        self.assertFalse(list(self.storage.iterdir()))
        cookie, state, _ = self.connect()
        self.assertEqual(self.request("/api/history/needle-studio",cookie=cookie),replay)
        self.request("/api/history/needle-studio",{},cookie,expect=404)
        self.assertEqual(self.request(cookie=cookie),state)
        self.assertFalse(self.provider.calls)
        self.assertEqual(set(replay),{"date","model","race","live","events"})
        self.assertEqual(len(replay["events"]),40)
        for row in replay["events"]:
            self.assertEqual(set(row),{"status","route","comparison","forwarded","mode"})
        race = replay["race"]
        self.assertEqual((race["n"],race["modelCalls"],race["percent"]),(20,1,96.8))
        self.assertEqual((race["before"],race["after"]),(1470000000,46875000))
        self.assertEqual(replay["live"],dict(model=21,code=19,spent=1543875000,
                                             saved=1396839286,tokens=2053,measured=21))
        self.assertTrue(all(e["forwarded"] is False for e in replay["events"][20:39]))
        self.assertEqual(replay["events"][-1]["comparison"],"same")

    def test_real_restart_preserves_cap_evidence_turn_off_and_hold(self):
        cookie, state, payload = self.connect()
        path = state["proxy_path"]+"/responses"
        name = path.split("/")[2]
        action = dict(id=state["id"])
        for _ in range(20):
            self.request(path,payload,**AUTH)
        ready = self.request(cookie=cookie)
        self.assertEqual(ready["race"]["n"],20)
        self.assertEqual(ready["race"]["before"],20*ready["race"]["after"])
        self.request("/api/enable",dict(action,approved=True),cookie)
        self.assertEqual(self.request(path,payload,**AUTH)["model"],"tier-zero")
        self.assertEqual(self.request("/api/disable",action,cookie)["mode"],"off")
        self.request("/api/connect",action,cookie)
        self.request("/api/enable",dict(action,approved=True),cookie)
        for _ in range(18):
            self.assertEqual(self.request(path,payload,**AUTH)["model"],"tier-zero")
        self.assertEqual(len(self.provider.calls),20)
        self.answer("Other")
        self.request(path,payload,**AUTH)
        self.assertEqual(len(self.provider.calls),21)
        self.request(path,payload,expect=429,**AUTH)
        self.assertEqual(len(self.provider.calls),21)
        with self.server.lock:
            self.assertTrue(self.server.lock.wait_for(lambda: not self.server.workers[name].active,timeout=3))
            self.server.workers.pop(name).close()
        self.assertEqual(self.request(cookie=cookie)["remaining"],0)
        old = self.server.workers[name].child.pid
        state = self.request("/api/restart",action,cookie)
        self.assertEqual(state["remaining"],21)
        self.assertEqual(self.request(cookie=cookie)["live"]["model"],21)
        self.assertNotEqual(self.server.workers[name].child.pid,old)
        self.assertEqual(state["live"]["code"],19)
        self.assertEqual(state["live"]["saved"],19*161200000)
        self.assertEqual(state["mode"],"compare")
        self.assertEqual(self.request(cookie=cookie)["holds"][0]["model_answer"],"Other")
        self.request("/api/enable",dict(action,approved=True),cookie,expect=400)
        self.assertNotEqual(self.request(path,dict(payload,input="cutting"),**AUTH)["model"],"tier-zero")
        self.assertEqual(len(self.provider.calls),22)

    def test_public_routing_exception_forwards_original_once(self):
        self.server.target = functools.partial(broken_worker,self.storage,self.provider.server_port)
        cookie, state, payload = self.connect()
        raw = json.dumps(payload, indent=2).encode()
        self.assertEqual(self.request(state["proxy_path"]+"/responses",raw,**AUTH),response())
        self.assertEqual(self.provider.calls,[("/inference/v1/responses",raw,True)])
        after = self.request(cookie=cookie)
        self.assertEqual(after["events"][0]["reason"],"pass through")
        self.assertEqual((after["remaining"],after["compared"]),(20,0))
        self.assertIsNone(after["race"])

    def test_cold_start_resumes_comparison_and_public_cap(self):
        cookie, state, payload = self.connect()
        name = state["proxy_path"].split("/")[2]
        for _ in range(3):
            self.request(state["proxy_path"]+"/responses",payload,**AUTH)
        with self.server.lock:
            self.assertTrue(self.server.lock.wait_for(lambda:not self.server.workers[name].active,timeout=3))
            self.server.workers.pop(name).close()
        after = self.request(cookie=cookie)
        self.assertEqual((after["remaining"],after["compared"],after["id"]),(18,3,state["id"]))
        self.assertIsNone(after["race"])
        self.request("/api/restart",dict(id=state["id"]),cookie,expect=400)

    def test_off_and_stream_keep_wire_format_and_expire_idle_worker(self):
        cookie, state, payload = self.connect()
        url = state["proxy_path"]+"/chat/completions?version=2"
        self.request("/api/disable",dict(id=state["id"]),cookie)
        self.provider.next = 200, {"Content-Type":"text/event-stream"}, b"data: [DONE]\n\n"
        raw = b' { "stream":true, "model":"auto" } '
        self.assertEqual(self.request(url,raw,**AUTH),self.provider.next[2])
        self.assertEqual(self.provider.calls,[("/inference/v1/chat/completions?version=2",raw,True)])
        with self.server.lock:
            self.assertTrue(self.server.lock.wait_for(
                lambda: all(not w.active for w in self.server.workers.values()), timeout=3))
            for w in self.server.workers.values():
                w.last = time.monotonic()-host.IDLE-1
        self.server.service_actions()
        self.assertFalse(self.server.workers)
        self.assertEqual(self.request(cookie=cookie)["remaining"],20)

    def test_deployment_stages_only_public_worker_and_runtime(self):
        root = Path(__file__).resolve().parents[1]
        cli = self.storage / "gcloud"
        cli.write_text('#!/bin/sh\nfor a do echo "$a"; case "$a" in --source=*) cd "${a#--source=}" ;; esac; done\nfind . -type f\n')
        cli.chmod(0o700)
        env = dict(PATH=str(self.storage)+os.pathsep+os.defpath, TIER_ZERO_PROJECT="test-project",
                   TIER_ZERO_REGION="test-region", TIER_ZERO_BUCKET="test-storage",
                   TIER_ZERO_SERVICE_ACCOUNT="tier-zero-runtime@test-project.iam.gserviceaccount.com")
        def run():
            return subprocess.run(["/bin/sh",str(root/"deploy/cloud-run.sh"),"public"],
                                  env=env,text=True,capture_output=True)
        self.assertNotEqual(run().returncode,0)
        env["TIER_ZERO_SERVICE_ACCOUNT"]="tier-zero-public@test-project.iam.gserviceaccount.com"
        result = run()
        self.assertEqual(result.returncode,0,result.stderr)
        for item in ("tier-zero-public", "--no-invoker-iam-check","./public_host.py","./needle-run.json","--args=-IB,public_host.py"):
            self.assertIn(item,result.stdout.splitlines())
        for part in ("tier-zero-nexus",".env",".sqlite","tests/","docs/","examples/","github_signin.py"):
            self.assertNotIn(part,result.stdout)
