"""The only source of request counts and measured list prices."""
import gzip
import io
import json
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from pricing import picodollars

DATABASE = Path(__file__).with_name("traffic.sqlite3")
RETENTION = 30 * 86400
CAPTURE = 2 * 1024 * 1024
SECRET = re.compile(r"(?i)authorization|bearer\s|(?:api[ _-]?key|access[ _-]?token)|"
                    r"(?:sk-|fw_|fw-|gh[pousr]_|github_pat_|AKIA)[\w-]{8,}")
MODEL = re.compile(r"[A-Za-z0-9_./:-]{1,200}")


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate fields")
    return obj


def reject_number(value):
    raise ValueError("Invalid JSON number")


def parse(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject_number)


def single_text(data):
    """Only compare one completed, plain assistant answer. Reasoning isn't answer text."""
    if data.get("error") or data.get("incomplete_details"):
        return
    if "choices" in data:
        if data.get("object") != "chat.completion":
            return
        choice, = data["choices"]
        msg = choice["message"]
        if (choice.get("finish_reason") != "stop" or msg.get("role") != "assistant"
                or any(msg.get(k) for k in ("refusal", "function_call", "tool_calls", "audio"))):
            return
        return msg["content"]
    if data.get("object") != "response" or data.get("status") != "completed":
        return
    msg, = [item for item in data["output"] if item.get("type") != "reasoning"]
    if (msg.get("type"), msg.get("role"), msg.get("status")) != ("message", "assistant", "completed"):
        return
    part, = msg["content"]
    if part.get("type") == "output_text" and not part.get("annotations"):
        return part["text"]


def stream_summary(raw):
    """Read a copy of already relayed SSE chunks. Never use stream text for routing."""
    data, fragments = {}, []
    for line in raw.splitlines():
        if not line.startswith(b"data:") or line[5:].strip() == b"[DONE]":
            continue
        event = parse(line[5:].strip())
        if event.get("type") == "response.completed":
            return event["response"], None
        for key in ("model", "usage"):
            if event.get(key) is not None:
                data[key] = event[key]
        for choice in event.get("choices", []):
            if choice.get("index") == 0:
                fragments.append(choice.get("delta", {}).get("content") or "")
    return data, "".join(fragments) or None


def metering(raw, encoding, mime, headers):
    """Whitelist fields, never persist wire data, IDs, errors, headers or prompts."""
    if encoding == "gzip":
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            raw = stream.read(CAPTURE+1)
    if len(raw) > CAPTURE:
        return {}
    data, answer = stream_summary(raw) if mime == "text/event-stream" else (parse(raw), None)
    sensitive = [part for name, value in headers.items()
                 if name.lower() in ("authorization", "proxy-authorization", "cookie") or "key" in name.lower()
                 for part in value.split() if part.lower() != "bearer"]

    def safe(value):
        return (isinstance(value, str) and len(value) <= 16384 and not SECRET.search(value)
                and not any(part in value for part in sensitive)
                and value.encode("utf8", "replace").decode() == value)

    model = data.get("model")
    if not safe(model) or not MODEL.fullmatch(model):
        model = None
    usage = data.get("usage")
    if type(usage) is not dict:
        usage = None
    if usage is not None:
        # Only numerical token statistics and their nested breakdowns are retained.
        def counts(obj):
            return {key: counts(value) if type(value) is dict else value
                    for key, value in obj.items() if safe(key) and re.fullmatch("[a-z_]{1,64}", key)
                    and (type(value) is dict or type(value) is int and 0 <= value <= 10**9)}
        filtered = counts(usage)
        # Provider-specific billing metadata never determines the price.
        cost = picodollars(model, usage)
    else:
        filtered = cost = None
    try:
        answer = answer or single_text(data)
    except (AttributeError, KeyError, ValueError, TypeError):
        answer = None
    return dict(model=model, usage=json.dumps(filtered) if filtered is not None else None,
                cost_pico=cost, model_answer=answer if safe(answer) else None)


class Ledger:
    def __init__(self, path=DATABASE):
        if str(path) != ":memory:":
            os.close(os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600))
            os.chmod(path, 0o600)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=0.25)
        self.db.row_factory = sqlite3.Row
        with self.transaction() as db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("""CREATE TABLE IF NOT EXISTS requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT, time REAL NOT NULL, endpoint TEXT NOT NULL,
                connection TEXT, site TEXT, contract TEXT, status TEXT, mode TEXT, reason TEXT,
                route TEXT NOT NULL, forwarded INTEGER NOT NULL, http_status INTEGER NOT NULL,
                model TEXT, usage TEXT, latency_ms REAL NOT NULL, cost_pico INTEGER,
                code_answer TEXT, model_answer TEXT, comparison TEXT)""")
            if "cost_nano" in {r[1] for r in db.execute("PRAGMA table_info(requests)")}:
                db.execute("ALTER TABLE requests RENAME COLUMN cost_nano TO cost_pico")
                db.execute("UPDATE requests SET cost_pico=cost_pico*1000")
                for row in db.execute("SELECT id,model,usage FROM requests WHERE cost_pico IS NULL AND usage IS NOT NULL"):
                    db.execute("UPDATE requests SET cost_pico=? WHERE id=?",
                               (picodollars(row["model"], json.loads(row["usage"])), row["id"]))
            db.execute("CREATE INDEX IF NOT EXISTS by_time ON requests(time)")
            db.execute("CREATE INDEX IF NOT EXISTS by_session ON requests(connection,id)")
            self.prune()

    @contextmanager
    def transaction(self):
        with self.lock, self.db:
            yield self.db

    def prune(self):
        self.db.execute("DELETE FROM requests WHERE time < ?", (time.time()-RETENTION,))

    def insert(self, record):
        self.prune()
        names = ",".join(record)
        marks = ",".join("?" for key in record)
        return self.db.execute(f"INSERT INTO requests({names}) VALUES({marks})",
                               tuple(record.values())).lastrowid

    def close(self):
        self.db.close()
