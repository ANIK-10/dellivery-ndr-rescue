"""The store. Locally a SQLite file (one process owns it; WAL keeps console reads from blocking writes). On a
serverless host, where there is no lasting disk, the same SQL goes to a hosted libSQL database (Turso) over HTTPS."""
import base64
import contextlib
import json
import sqlite3
import threading
import uuid
from pathlib import Path

import httpx

from .config import now_utc

SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants(id TEXT PRIMARY KEY, api_key TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS conversations(
  id TEXT PRIMARY KEY, token TEXT UNIQUE NOT NULL, tenant TEXT NOT NULL, awb TEXT NOT NULL, ndr_id TEXT,
  source TEXT NOT NULL, brand TEXT, reason TEXT, remark TEXT, attempt_no INTEGER, attempted_at TEXT,
  name TEXT, phone_masked TEXT, city TEXT, item TEXT, cod_amount REAL, address TEXT NOT NULL DEFAULT '{}',
  lang TEXT NOT NULL, state TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL, outcome TEXT, takeover INTEGER NOT NULL DEFAULT 0,
  needs_ops TEXT, created_at TEXT NOT NULL, contacted_at TEXT, last_agent_at TEXT, last_customer_at TEXT,
  reminded_at TEXT, resolved_at TEXT, updated_at TEXT NOT NULL, call_requested_at TEXT);
CREATE INDEX IF NOT EXISTS conv_awb ON conversations(tenant, awb);
CREATE INDEX IF NOT EXISTS conv_status ON conversations(status, updated_at);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, conv TEXT NOT NULL, at TEXT NOT NULL, sender TEXT NOT NULL, text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS msg_conv ON messages(conv, id);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, conv TEXT NOT NULL, awb TEXT NOT NULL, at TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT);
CREATE INDEX IF NOT EXISTS ev_conv ON events(conv, id);
CREATE TABLE IF NOT EXISTS outbox(
  id TEXT PRIMARY KEY, conv TEXT NOT NULL, awb TEXT NOT NULL, action TEXT NOT NULL, payload TEXT NOT NULL,
  idem_key TEXT UNIQUE NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, error TEXT,
  result TEXT, created_at TEXT NOT NULL, done_at TEXT);
CREATE INDEX IF NOT EXISTS out_status ON outbox(status);
CREATE TABLE IF NOT EXISTS llm_calls(id INTEGER PRIMARY KEY, conv TEXT, at TEXT, model TEXT, tokens_in INTEGER, tokens_out INTEGER, cost_inr REAL);
CREATE TABLE IF NOT EXISTS ndr_queue(tenant TEXT, awb TEXT, ndr TEXT NOT NULL, attempted_at TEXT, seen_at TEXT, state TEXT NOT NULL, PRIMARY KEY(tenant, awb));
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, pw TEXT NOT NULL, created_at TEXT NOT NULL, last_login TEXT);
CREATE TABLE IF NOT EXISTS password_resets(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires_at REAL NOT NULL);
"""


def iso() -> str:
    return now_utc().isoformat(timespec="milliseconds")


class _SQLite:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.c = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA journal_mode=WAL")
        self.c.execute("PRAGMA synchronous=FULL")

    def run(self, sql: str, args: tuple) -> tuple[list[dict], int]:
        cur = self.c.execute(sql, args)
        return [dict(r) for r in cur.fetchall()], cur.rowcount

    def run_many(self, stmts: list[tuple[str, tuple]]) -> list[tuple[list[dict], int]]:
        return [self.run(sql, args) for sql, args in stmts]


class _Remote:
    """libSQL over HTTPS (the Hrana pipeline API that Turso serves). Every call is one round trip and
    autocommits, exactly like the local file with isolation_level=None."""

    def __init__(self, url: str, token: str, transport: httpx.BaseTransport | None = None):
        base = url.strip().rstrip("/")
        for scheme in ("libsql://", "wss://", "ws://"):
            if base.startswith(scheme):
                base = "https://" + base[len(scheme):]
        self.url = base + "/v2/pipeline"
        self.http = httpx.Client(headers={"Authorization": f"Bearer {token}"} if token else {}, timeout=15, transport=transport)

    @staticmethod
    def _arg(v) -> dict:
        if v is None:
            return {"type": "null"}
        if isinstance(v, bool) or isinstance(v, int):
            return {"type": "integer", "value": str(int(v))}
        if isinstance(v, float):
            return {"type": "float", "value": v}
        if isinstance(v, bytes):
            return {"type": "blob", "base64": base64.b64encode(v).decode()}
        return {"type": "text", "value": str(v)}

    @staticmethod
    def _val(v: dict):
        t = v.get("type")
        if t == "integer":
            return int(v["value"])
        if t == "float":
            return float(v["value"])
        if t == "blob":
            return base64.b64decode(v.get("base64", ""))
        return None if t == "null" else v.get("value")

    def run(self, sql: str, args: tuple) -> tuple[list[dict], int]:
        return self.run_many([(sql, args)])[0]

    def run_many(self, stmts: list[tuple[str, tuple]]) -> list[tuple[list[dict], int]]:
        """Several statements in one round trip, run in order. Raises on the first one that fails."""
        body = {"requests": [{"type": "execute", "stmt": {"sql": sql, "args": [self._arg(a) for a in args]}} for sql, args in stmts] + [{"type": "close"}]}
        reading = all(sql.lstrip()[:6].upper() in ("SELECT", "PRAGMA") for sql, _ in stmts)
        for attempt in (1, 2):
            try:
                r = self.http.post(self.url, json=body)
                break
            except httpx.TransportError:
                if attempt == 2 or not reading:       # a write that may have landed is never sent twice
                    raise
        if r.status_code in (401, 403):
            raise sqlite3.OperationalError("the database refused the auth token (check TURSO_AUTH_TOKEN)")
        r.raise_for_status()
        out = []
        for res in r.json()["results"][:len(stmts)]:
            if res.get("type") == "error":
                err = res.get("error") or {}
                msg, code = err.get("message", "database error"), err.get("code") or ""
                raise (sqlite3.IntegrityError if "CONSTRAINT" in code.upper() or "constraint failed" in msg else sqlite3.OperationalError)(msg)
            res = res["response"]["result"]
            names = [c.get("name") for c in res.get("cols", [])]
            out.append(([{n: self._val(v) for n, v in zip(names, row)} for row in res.get("rows", [])], int(res.get("affected_row_count") or 0)))
        return out


# Tests set this to make each hosted database an in-process fake.
REMOTE_TRANSPORT_FACTORY = None


class DB:
    def __init__(self, path: str, remote_url: str = "", remote_token: str = ""):
        self.remote = bool(remote_url)
        transport = REMOTE_TRANSPORT_FACTORY() if REMOTE_TRANSPORT_FACTORY else None
        self.backend = _Remote(remote_url, remote_token, transport) if self.remote else _SQLite(path)
        self.lock = threading.RLock()            # for read-check-write steps in the app; see also _io
        # The local file is one shared connection, so every statement takes the lock. The hosted client is safe
        # to use from several requests at once, and making them queue behind each other's network trips is slow.
        self._io = contextlib.nullcontext() if self.remote else self.lock
        stmts = [(stmt,) for stmt in filter(str.strip, SCHEMA.split(";"))] + [("PRAGMA table_info(users)",)]
        have = {r["name"] for r in self.batch(*stmts)[-1]}           # the whole schema in one round trip
        for col, kind in (("prev_login", "TEXT"), ("pw_changed_at", "TEXT"), ("sess", "INTEGER NOT NULL DEFAULT 0")):
            if col not in have:                   # databases made before these columns existed
                self.x(f"ALTER TABLE users ADD COLUMN {col} {kind}")

    def q(self, sql: str, *args) -> list[dict]:
        with self._io:
            return self.backend.run(sql, args)[0]

    def batch(self, *stmts: tuple) -> list[list[dict]]:
        """Run several (sql, *args) statements in one round trip to the database; returns each one's rows."""
        with self._io:
            return [rows for rows, _ in self.backend.run_many([(st[0], tuple(st[1:])) for st in stmts])]

    def one(self, sql: str, *args) -> dict | None:
        rows = self.q(sql, *args)
        return rows[0] if rows else None

    def x(self, sql: str, *args) -> int:
        with self._io:
            return self.backend.run(sql, args)[1]

    # --- conversations -------------------------------------------------
    def create_conversation(self, **f) -> dict:
        t = iso()
        f = {"id": "conv_" + uuid.uuid4().hex[:16], "token": uuid.uuid4().hex, "created_at": t, "updated_at": t, **f}
        for k in ("state", "address"):
            f[k] = json.dumps(f.get(k) or {}, ensure_ascii=False)
        self.x(f"INSERT INTO conversations({','.join(f)}) VALUES({','.join('?' * len(f))})", *f.values())
        return self.conversation(f["id"])

    @staticmethod
    def _hydrate(row: dict | None) -> dict | None:
        if row:
            row["state"], row["address"] = json.loads(row["state"]), json.loads(row["address"])
        return row

    def conversation(self, cid: str) -> dict | None:
        return self._hydrate(self.one("SELECT * FROM conversations WHERE id=?", cid))

    def by_token(self, token: str) -> dict | None:
        return self._hydrate(self.one("SELECT * FROM conversations WHERE token=?", token))

    def latest_for_awb(self, tenant: str, awb: str) -> dict | None:
        return self._hydrate(self.one(
            "SELECT * FROM conversations WHERE tenant=? AND awb=? ORDER BY created_at DESC, rowid DESC LIMIT 1", tenant, awb))

    def save(self, conv: dict, *fields: str) -> None:
        conv["updated_at"] = iso()
        cols = (*fields, "updated_at")
        vals = [json.dumps(conv[c], ensure_ascii=False) if c in ("state", "address") else conv[c] for c in cols]
        self.x(f"UPDATE conversations SET {','.join(c + '=?' for c in cols)} WHERE id=?", *vals, conv["id"])

    def add_message(self, cid: str, sender: str, text: str) -> None:
        self.x("INSERT INTO messages(conv,at,sender,text) VALUES(?,?,?,?)", cid, iso(), sender, text)

    def messages(self, cid: str, after: int = 0) -> list[dict]:
        return self.q("SELECT id,at,sender,text FROM messages WHERE conv=? AND id>? ORDER BY id", cid, after)

    def event(self, conv: dict, kind: str, detail: str = "") -> None:
        self.x("INSERT INTO events(conv,awb,at,kind,detail) VALUES(?,?,?,?,?)", conv["id"], conv["awb"], iso(), kind, detail)

    def events(self, cid: str) -> list[dict]:
        return self.q("SELECT at,kind,detail FROM events WHERE conv=? ORDER BY id", cid)

    def get(self, k: str, default: str = "") -> str:
        row = self.one("SELECT v FROM kv WHERE k=?", k)
        return row["v"] if row else default

    def set(self, k: str, v) -> None:
        self.x("INSERT INTO kv VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", k, str(v))
