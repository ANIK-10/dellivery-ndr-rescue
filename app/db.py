"""SQLite store. One process owns the file; WAL keeps console reads from blocking writes."""
import json
import sqlite3
import threading
import uuid
from pathlib import Path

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


class DB:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.c = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.c.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.c.execute("PRAGMA journal_mode=WAL")
        self.c.execute("PRAGMA synchronous=FULL")
        self.c.executescript(SCHEMA)
        have = {r["name"] for r in self.q("PRAGMA table_info(users)")}
        for col, kind in (("prev_login", "TEXT"), ("pw_changed_at", "TEXT"), ("sess", "INTEGER NOT NULL DEFAULT 0")):
            if col not in have:                   # databases made before these columns existed
                self.c.execute(f"ALTER TABLE users ADD COLUMN {col} {kind}")

    def q(self, sql: str, *args) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.c.execute(sql, args).fetchall()]

    def one(self, sql: str, *args) -> dict | None:
        rows = self.q(sql, *args)
        return rows[0] if rows else None

    def x(self, sql: str, *args) -> int:
        with self.lock:
            return self.c.execute(sql, args).rowcount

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
