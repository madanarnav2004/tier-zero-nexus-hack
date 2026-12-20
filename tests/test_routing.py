import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time
from unittest.mock import patch

from test_proxy import ProxyCase, chat, response
from test_public_repo import URL, SHA, PICKUP, tar, tarfile
import public_repo
import server


class RoutingTests(ProxyCase):
    def new_take(self):
        self.proxy.shutdown()
        self.proxy.server_close()
        self.proxy = self.serve(server.make_server(0, database=self.path, new_take=True))
        self.console = self.proxy.console

    def test_recording_starts_empty_resumes_and_preserves_evidence(self):
        self.on()
        self.submit()
        with self.proxy.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM requests").fetchone()[0], 21)
        self.new_take()
        s = self.console.state()
        self.assertEqual((s["report"],s["requests"],s["events"],s["ready"],s["mode"]),
                         (None,0,[],False,"off"))
        self.assertIsNone(s["live"]["saved"])
        self.assertEqual(self.proxy.remaining,3)
        self.assertEqual(self.proxy.ledger.db.execute("SELECT count(*) FROM recording_log").fetchone()[0],0)
        self.scan()
        self.control("connect")
        self.fill(3)
        self.assertEqual(self.proxy.remaining,0)
        self.restart()
        self.assertEqual(self.console.state()["compared"],3)
        self.assertEqual(self.proxy.ledger.db.execute("SELECT count(*) FROM recording_log").fetchone()[0],3)
        self.assertEqual(len(self.rows(24)),24)
        self.new_take()
        self.assertEqual(self.proxy.ledger.db.execute("SELECT count(*) FROM recording_log").fetchone()[0],0)
        self.assertEqual(len(self.rows(24)),24)

    def test_recording_cannot_remove_a_disagreement(self):
        self.control("connect")
        self.submit(actual="Wrong")
        self.new_take()
        self.scan()
        s = self.control("connect")
        self.assertEqual(s["holds"][0]["model_answer"],"Wrong")
        self.assertEqual(s["events"],[])
        self.control("enable",400,approved=True)
        self.submit()
        self.assertEqual(self.console.state()["holds"],[])
        self.assertEqual(self.console.state()["compared"],1)
        self.console.fault=True
        with self.assertRaisesRegex(ValueError,"persistent log"):
            self.console.new_take()

    def setUp(self):
        super().setUp()
        self.scan()

    def scan(self):
        raw = tar(("root/shop/pickup.py", tarfile.REGTYPE, PICKUP))
        with patch.object(public_repo, "get", side_effect=[SHA,raw]):
            self.control("scan", url=URL)
        self.rule = self.console.state()["report"]["candidate"]

    def control(self, action, expected=200, **kwargs):
        data = dict(id=self.console.state()["id"])
        data.update(kwargs)
        status, _, body = self.send(json.dumps(data), "/api/"+action)
        self.assertEqual(status, expected, body)
        return json.loads(body)

    def raw(self, status="collected", **changes):
        data = dict(input=status, model="auto", instructions=self.rule["instructions"])
        data.update(changes)
        return json.dumps(data)

    def message(self, status="collected"):
        return dict(model="auto", messages=[dict(role="system",content=self.rule["instructions"]),
                                           dict(role="user",content=status)])

    def submit(self, status="collected", actual=None, use_chat=False, price=True):
        answer = self.rule["mapping"].get(status) if actual is None else actual
        provider = chat(answer) if use_chat else response(answer)
        if not price:
            provider["model"] = "unknown"
        self.payload(provider)
        size = len(self.rows(0))
        if use_chat:
            res = self.send(json.dumps(self.message(status)), "/v1/chat/completions")
        else:
            res = self.send(self.raw(status))
        self.assertEqual(res[0], 200, res[2])
        self.assertEqual(len(self.rows(size+1)),size+1)
        return json.loads(res[2])

    def fill(self, number=20):
        for _ in range(number):
            if self.proxy.remaining == 0:
                self.restart()
            self.submit()

    def on(self):
        self.control("connect")
        self.fill()
        return self.control("enable", approved=True)

    def test_off_and_stale_controls(self):
        self.submit()
        row = self.rows()[0]
        self.assertIn("pickup.py", row["site"])
        self.assertIsNone(row["comparison"])
        self.assertIsNone(row["code_answer"])
        self.control("connect", 400, id="stale")
        self.control("connect")
        self.control("enable", 400, approved=True)
        self.control("disable")
        self.submit()
        self.assertEqual(self.rows(2)[-1]["mode"],"off")
        self.assertEqual(self.console.state()["live"]["model"],1)
        self.assertIsNone(self.control("reset")["report"])
        self.control("connect",400)

    def test_exact_matches_both_endpoints(self):
        self.control("connect")
        self.submit("cutting")
        self.submit("at_counter",use_chat=True)
        self.assertEqual(self.console.state()["compared"],2)
        self.assertEqual([r["comparison"] for r in self.rows(2)],["same","same"])
        self.assertEqual(self.rows()[0]["contract"],self.rows()[1]["contract"])

    def test_nonmatches_passthrough_unchanged(self):
        self.control("connect")
        variants = [self.raw([]),self.raw("collected "),self.raw(model="AUTO"),
                    self.raw(instructions=self.rule["instructions"]+" "),
                    self.raw(stream=True),self.raw(stream=0),self.raw(store=True),
                    self.raw(tools=[]),self.raw(temperature=0),self.raw(input=None),
                    self.raw()[:-1]+',"input":"collected"}', "broken"]
        for raw in variants:
            if not self.proxy.remaining:
                self.restart()
            self.send(raw)
            self.assertEqual(self.upstream.calls[-1][1],raw.encode())
        for messages in [[*self.message()["messages"],dict(role="user",content="cutting")],
                         self.message(["collected"])["messages"],[],[{},{}]]:
            if not self.proxy.remaining:
                self.restart()
            self.send(json.dumps(dict(model="auto",messages=messages)),"/v1/chat/completions")
        self.assertTrue(all(r["site"] is None and r["reason"] == "not eligible"
                            for r in self.rows(len(variants)+4)))
        self.assertEqual(self.console.state()["compared"],0)

    def test_gate_race_sample_and_immediate_off(self):
        self.control("connect")
        self.fill(19)
        self.control("enable",400,approved=True)
        self.assertFalse(self.console.state()["ready"])
        self.submit()
        count = len(self.upstream.calls)
        state = self.console.state()
        self.assertEqual(state["compared"],20)
        race = state["race"]
        cost = self.rows()[0]["cost_pico"]
        self.assertEqual((race["before"],race["after"],race["percent"]),(20*cost,cost,95))
        self.assertEqual([e["model"] for e in race["events"]],[False]*19+[True])
        self.control("enable",400)
        self.control("enable",approved=True)
        self.control("reset",400)
        for i in range(19):
            value = self.submit("cutting",use_chat=bool(i%2))
            self.assertEqual(value["model"],"tier-zero")
            self.assertNotIn("usage",value)
            answer = (value["choices"][0]["message"]["content"] if i%2
                      else value["output"][0]["content"][0]["text"])
            self.assertEqual(answer,"Being made")
        self.assertEqual(len(self.upstream.calls),count)
        self.submit()
        self.assertEqual(len(self.upstream.calls),count+1)
        self.assertEqual(self.rows(40)[-1]["reason"],"sample")
        live = self.console.state()["live"]
        self.assertEqual((live["model"],live["code"],live["spent"],live["saved"]),
                         (21,19,21*cost,19*cost))
        self.control("disable")
        self.assertEqual(self.send(self.raw())[0],429)
        self.assertEqual(self.console.state()["mode"],"off")
        self.restart()
        self.submit()
        self.assertEqual(self.rows(42)[-1]["route"],"model")

    def test_full_contract_holds_rescan_and_correct_replay(self):
        self.control("connect")
        self.submit("cutting","Not ready")
        self.submit("at_counter","Ready")
        self.submit("collected")
        self.restart()
        self.scan()
        self.control("connect")
        self.fill()
        state = self.console.state()
        self.assertFalse(state["ready"])
        self.assertEqual([h["status"] for h in state["holds"]],["at_counter","cutting"])
        self.assertEqual(state["holds"][0]["model_answer"],"Ready")
        self.submit("cutting")
        self.control("enable",400,approved=True)
        self.restart()
        self.submit("at_counter")
        self.assertTrue(self.console.state()["ready"])

    def test_sample_disagreement_drops_whole_site_and_resets_gate(self):
        self.on()
        for _ in range(19):
            self.submit()
        self.submit("cutting","Being Made")
        state = self.console.state()
        self.assertEqual((state["mode"],state["compared"],state["ready"]),("compare",0,False))
        self.assertEqual(state["holds"][0]["status"],"cutting")
        self.restart()
        self.submit("at_counter")
        self.assertEqual(self.rows(41)[-1]["route"],"model")
        self.submit("cutting")
        self.assertEqual(self.console.state()["holds"],[])
        self.control("enable",400,approved=True)

    def test_malformed_answers_and_unknown_model(self):
        self.control("connect")
        partial = response()
        partial["output"].append({"type":"function_call"})
        for obj in [partial,dict(response(),status="incomplete"),dict(response(),error={"message":"error"})]:
            self.payload(obj)
            self.send(self.raw())
        self.rows(3)
        self.assertEqual(self.console.state()["compared"],0)
        self.restart()
        self.submit(price=False)
        self.fill(19)
        state = self.console.state()
        self.assertTrue(state["ready"])
        self.assertEqual(state["race"]["tokens"],2200)
        for key in ("before","after","percent"):
            self.assertIsNone(state["race"][key])
        for key in ("spent","saved"):
            self.assertIsNone(state["live"][key])

    def test_throw_while_on_and_stream_always_go_to_model(self):
        self.on()
        with patch.object(self.console,"decide",side_effect=RuntimeError("forced")) as decision:
            self.assertEqual(self.submit()["model"],response()["model"])
            decision.assert_called_once()
        self.assertEqual(self.rows(21)[-1]["reason"],"pass through")
        self.assertEqual(self.send(self.raw(stream=True))[0],429)
        self.assertEqual(self.rows(22)[-1]["reason"],"cap reached")
        self.assertEqual(self.submit()["model"],"tier-zero")

    def test_turn_off_while_probe_is_in_flight(self):
        self.on()
        for _ in range(19):
            self.submit()
        started, finish = Event(), Event()
        def pause(out):
            started.set()
            finish.wait(3)
            out.write(json.dumps(response("wrong")).encode())
        self.upstream.next = 200, {"Content-Type":"application/json"}, pause
        with ThreadPoolExecutor(1) as worker:
            pending = worker.submit(self.send,self.raw())
            self.assertTrue(started.wait(2))
            try:
                self.assertEqual(self.control("disable")["mode"],"off")
            finally:
                finish.set()
            self.assertEqual(pending.result()[0],200)
        self.rows(40)
        self.assertEqual(self.console.state()["mode"],"off")
        self.assertEqual(len(self.console.state()["holds"]),1)

    def test_overlapping_comparison_cannot_resolve_a_later_hold(self):
        self.control("connect")
        started, finish = Event(), Event()
        def pause(out):
            started.set()
            finish.wait(3)
            out.write(json.dumps(response()).encode())
        self.upstream.next = 200, {"Content-Type":"application/json"}, pause
        with ThreadPoolExecutor(1) as worker:
            pending = worker.submit(self.send,self.raw())
            self.assertTrue(started.wait(2))
            try:
                self.submit(actual="Wrong")
                self.assertEqual(len(self.console.state()["holds"]),1)
            finally:
                finish.set()
            self.assertEqual(pending.result()[0],200)
        self.rows(2)
        self.assertEqual(len(self.console.state()["holds"]),1)
        self.submit()
        self.assertFalse(self.console.state()["holds"])

    def test_hold_survives_answer_retention_and_is_resolvable(self):
        self.control("connect")
        self.submit(actual="Wrong")
        with self.proxy.ledger.transaction() as db:
            db.execute("UPDATE requests SET time=0")
        self.restart()
        state = self.console.state()
        self.assertEqual(state["requests"],0)
        self.assertEqual(state["holds"],[dict(status="collected",code_answer=None,model_answer=None)])
        self.submit()
        self.assertEqual(self.console.state()["holds"],[])
