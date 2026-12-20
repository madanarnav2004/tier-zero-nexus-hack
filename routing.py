"""Single-operator routing. All evidence and decisions use the same SQLite transaction."""
import hashlib
import json
import secrets
import threading
import time
from contextlib import contextmanager

import public_repo
from ledger import parse
from pricing import tokens

GATE = 20
INTERVAL = 20
GATE_LABEL = "Hack gate: 20 compared · launch gate: 500 over 7 days"


def match(rule, path, raw, headers):
    """The scanner proves only the literal, stateless, one-string label contract."""
    if (not rule or len(raw) > 8192 or headers.get_content_type() != "application/json"
            or len(headers.get_all("Content-Type", [])) != 1 or "Content-Encoding" in headers
            or len(headers.get_all("Authorization", [])) != 1
            or not headers["Authorization"].startswith("Bearer ") or not headers["Authorization"][7:].strip()
            or "text/event-stream" in headers.get("Accept", "").lower()):
        return
    try:
        body = parse(raw)
    except (ValueError, RecursionError):
        return
    if (type(body) is not dict or body.get("model") != rule["model"]
            or body.get("stream", False) is not False or body.get("store", False) is not False):
        return
    if path == "/v1/responses":
        if set(body) - {"model", "instructions", "input", "stream", "store"}:
            return
        prompt, value = body.get("instructions"), body.get("input")
    elif path == "/v1/chat/completions":
        if set(body) - {"model", "messages", "stream", "store"}:
            return
        messages = body.get("messages")
        if (type(messages) is not list or len(messages) != 2
                or any(type(m) is not dict or set(m) != {"role", "content"} for m in messages)
                or [m["role"] for m in messages] != ["system", "user"]):
            return
        prompt, value = [m["content"] for m in messages]
    else:
        return
    if prompt == rule["instructions"] and type(value) is str and value in rule["mapping"]:
        return value


def local_response(path, answer):
    serial = secrets.token_hex(12)
    now = int(time.time())
    if path == "/v1/chat/completions":
        return dict(id="chatcmpl-"+serial, object="chat.completion", created=now, model="tier-zero",
                    choices=[dict(index=0, finish_reason="stop",
                                  message=dict(role="assistant", content=answer))])
    part = dict(type="output_text", text=answer, annotations=[])
    return dict(id="resp_"+serial, object="response", created_at=now, model="tier-zero",
                status="completed", error=None, incomplete_details=None,
                output=[dict(id="msg_"+serial, type="message", role="assistant",
                             status="completed", content=[part])])


def identity(rule):
    # Location and revision changes cannot clear a hold on the same rendered contract.
    pair = json.dumps([rule["model"], rule["instructions"]]).encode()
    return hashlib.sha256(pair).hexdigest()


def empty(report=None):
    rule = report["candidate"] if report and not report["problems"] else None
    return dict(id=secrets.token_hex(12), report=report, mode="off", connected=False,
                contract=identity(rule) if rule else None, after=0, streak=0)


def totals(rows):
    if not rows or any(r["cost_pico"] is None for r in rows):
        return None
    return sum(r["cost_pico"] for r in rows)


def token_count(rows):
    counts = [tokens(json.loads(r["usage"])) if r["usage"] else None for r in rows]
    if rows and all(counts):
        return sum(a+b for a, _, b in counts)


def replay(rows):
    """Keep exactly the same 20th, 40th, ... calls the live policy would send."""
    baseline = totals(rows)
    probes = rows[INTERVAL-1::INTERVAL]
    with_code = totals(probes) if baseline is not None else None
    return dict(n=len(rows), before=baseline, after=with_code,
                percent=round(100*(baseline-with_code)/baseline,1) if baseline and with_code is not None else None,
                tokens=token_count(rows), modelCalls=len(probes),
                events=[dict(id=r["id"], model=(i % INTERVAL == 0)) for i,r in enumerate(rows,1)][-60:])


def live(rows):
    forwarded = [r for r in rows if r["forwarded"]]
    answered = sum(r["route"] == "code" for r in rows)
    site = [r for r in forwarded if r["site"]]
    spent = totals(forwarded)
    measured = totals(site)
    saved = round(answered*measured/len(site)) if measured is not None and spent is not None else None
    return dict(model=len(forwarded), code=answered, spent=spent, saved=saved,
                tokens=token_count(forwarded), measured=len(site))


class Console:
    def __init__(self, ledger):
        self.ledger = ledger
        self.probe = threading.Lock()
        self.comparing = 0
        self.fault = False
        with ledger.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS session (singleton INTEGER PRIMARY KEY, data TEXT)")
            db.execute("""CREATE TABLE IF NOT EXISTS holds (
                       contract TEXT, status TEXT, event INTEGER, PRIMARY KEY(contract,status))""")
            if not db.execute("SELECT 1 FROM session").fetchone():
                self.save(db, empty())
            else:
                # A restart can resume evidence collection but cannot grant approval.
                s = self.load(db)
                if s["mode"] == "on":
                    s["mode"] = "compare"
                    self.save(db,s)

    @staticmethod
    def load(db):
        return json.loads(db.execute("SELECT data FROM session WHERE singleton=1").fetchone()[0])

    @staticmethod
    def save(db, s):
        db.execute("INSERT OR REPLACE INTO session VALUES(1,?)", (json.dumps(s),))

    def new_take(self):
        """Start an empty recording log without losing holds or old receipts."""
        if self.fault:
            raise ValueError("Recording requires a persistent log.")
        with self.ledger.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS recording (singleton INTEGER PRIMARY KEY, after_id INTEGER)")
            db.execute("INSERT OR REPLACE INTO recording SELECT 1, coalesce(max(id),0) FROM requests")
            db.execute("""CREATE VIEW IF NOT EXISTS recording_log AS
                          SELECT * FROM requests WHERE id > (SELECT after_id FROM recording WHERE singleton=1)""")
            self.save(db, empty())

    @staticmethod
    def holds(db, s):
        rows = db.execute("""SELECT h.status, r.code_answer, r.model_answer FROM holds h
                             LEFT JOIN requests r ON r.id=h.event WHERE h.contract=? ORDER BY h.event DESC""",
                          (s["contract"],))
        return [dict(r) for r in rows]

    def evidence(self, db, s):
        self.ledger.prune()
        rows = db.execute("SELECT * FROM requests WHERE connection=? ORDER BY id", (s["id"],)).fetchall()
        compared = [r for r in rows if r["id"] > s["after"] and r["mode"] == "compare"
                    and r["comparison"] == "same"]
        holds = self.holds(db,s)
        ready = len(compared) >= GATE and not holds and not self.fault
        return rows, compared, holds, ready

    def accept_private(self, scan_id, report):
        with self.ledger.transaction() as db:
            s = self.load(db)
            if s["id"] != scan_id or s["mode"] == "on":
                raise ValueError("Scan changed. Refresh this page.")
            self.save(db,empty(report))

    def change(self, action, data):
        if action == "scan":
            # Fetch outside the database lock. A slow GitHub request mustn't block Turn off.
            with self.ledger.transaction() as db:
                initial = self.load(db)
                if initial["mode"] == "on":
                    raise ValueError("Turn off first.")
            report = public_repo.inspect(data.get("url"))
        with self.ledger.transaction() as db:
            s = self.load(db)
            if (data.get("id", s["id"] if action == "scan" else None) != s["id"]
                    or action == "scan" and initial["id"] != s["id"]):
                raise ValueError("Scan changed. Refresh this page.")
            if action == "disable":
                s["mode"] = "off"
            elif s["mode"] == "on":
                raise ValueError("Turn off first.")
            elif action in ("scan", "reset"):
                s = empty(report if action == "scan" else None)
            elif not s["contract"]:
                raise ValueError("Scan a supported call first.")
            elif action == "connect":
                s.update(connected=True, mode="compare")
            elif action == "enable":
                if (s["mode"] != "compare" or data.get("approved") is not True
                        or not self.evidence(db,s)[3] or self.probe.locked() or self.comparing):
                    raise ValueError("Complete Compare and explicitly turn on.")
                s["mode"] = "on"
            else:
                raise ValueError("Unknown action.")
            self.save(db,s)

    def state(self):
        with self.ledger.transaction() as db:
            s = self.load(db)
            rows, compared, holds, ready = self.evidence(db,s)
            events = []
            for r in rows[-40:]:
                event = {k: r[k] for k in ("id","time","route","mode","reason","status","model",
                                           "comparison","latency_ms","cost_pico","http_status","forwarded")}
                event["usage"] = json.loads(r["usage"]) if r["usage"] else None
                events.append(event)
            return dict(id=s["id"], report=s["report"], mode="off" if self.fault else s["mode"],
                        connected=s["connected"], fault=self.fault, requests=len(rows), events=events,
                        holds=holds, gate=GATE, gateLabel=GATE_LABEL, compared=len(compared),
                        ready=ready, race=replay(compared) if ready else None, live=live(rows))

    @contextmanager
    def routing(self, path, raw, headers, row):
        # A queued match cannot slip past an outstanding sample. Controls use a
        # separate lock so Turn off never waits on a provider socket.
        acquired = comparing = False
        local = None
        try:
            with self.ledger.transaction() as db:
                s = self.load(db)
                if s["connected"]:
                    row["connection"] = s["id"]
                rule = s["report"]["candidate"] if s["contract"] else None
                status = match(rule, path, raw, headers)
                if status is not None:
                    row.update(site=s["report"]["name"]+"/"+rule["path"]+":"+str(rule["line"]),
                               contract=s["contract"], status=status, mode=s["mode"], reason="off")
                    if s["mode"] == "compare" and not self.fault:
                        self.comparing += 1
                        comparing = True
            if status is not None and s["mode"] != "off" and not self.fault:
                if not comparing:
                    acquired = self.probe.acquire(timeout=2)
                if acquired or comparing:
                    local = self.decide(s,rule,status,row)
                else:
                    row["reason"] = "pass through"
            yield local
        finally:
            if acquired:
                self.probe.release()
            if comparing:
                with self.ledger.lock:
                    self.comparing -= 1

    def decide(self, snapshot, rule, status, row):
        with self.ledger.transaction() as db:
            s = self.load(db)
            if s["id"] != snapshot["id"] or s["mode"] == "off" or self.fault:
                return
            row.update(code_answer=rule["mapping"][status], mode=s["mode"], reason="compare")
            if s["mode"] != "on":
                return
            if not self.evidence(db,s)[3]:
                s["mode"] = row["mode"] = "compare"
                self.save(db,s)
                return
            if s["streak"] >= INTERVAL-1:
                row["reason"] = "sample"
                return
            payload = json.dumps(local_response(row["endpoint"], row["code_answer"])).encode()
            row.update(route="code", reason="on", model="tier-zero", http_status=200,
                       latency_ms=max(0, (time.time()-row["time"])*1000))
            self.ledger.insert(row)
            s["streak"] += 1
            self.save(db,s)
            return payload

    def record(self, row):
        code, actual = row.get("code_answer"), row.get("model_answer")
        if code is not None and actual is not None and row.get("model") and row["http_status"] == 200:
            row["comparison"] = "same" if actual == code else "different"
        with self.ledger.transaction() as db:
            event = self.ledger.insert(row)
            if code is None:
                return
            s = self.load(db)
            current = row["connection"] == s["id"]
            if current and row["mode"] == "on" and row["forwarded"]:
                s["streak"] = 0
                if not row.get("comparison") and s["mode"] == "on":
                    s["mode"] = "compare"
                    s["after"] = event
            if row.get("comparison") == "different":
                db.execute("INSERT OR REPLACE INTO holds VALUES(?,?,?)",
                           (row["contract"], row["status"], event))
                if s["contract"] == row["contract"]:
                    s["after"], s["streak"] = event, 0
                    if s["mode"] == "on":
                        s["mode"] = "compare"
            elif current and row.get("comparison") == "same" and row["mode"] == "compare":
                # Only a request that started after the conflicting observation
                # can clear it. Concurrent older answers are not a replay.
                db.execute("""DELETE FROM holds WHERE contract=? AND status=?
                            AND (event NOT IN (SELECT id FROM requests)
                                 OR (SELECT time+latency_ms/1000 FROM requests WHERE id=event) <= ?)""",
                           (row["contract"],row["status"],row["time"]))
            self.save(db,s)
