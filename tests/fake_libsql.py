"""An in-process stand-in for a hosted libSQL database (Turso): it answers the Hrana pipeline API over
httpx.MockTransport and keeps the data in an in-memory SQLite. Each instance is a fresh, empty database."""
import base64
import json
import sqlite3

import httpx

TOKEN = "test-token"


def _decode(a: dict):
    t = a["type"]
    if t == "null":
        return None
    if t == "integer":
        return int(a["value"])
    if t == "float":
        return float(a["value"])
    if t == "blob":
        return base64.b64decode(a["base64"])
    return a["value"]


def _encode(v) -> dict:
    if v is None:
        return {"type": "null"}
    if isinstance(v, int):
        return {"type": "integer", "value": str(v)}
    if isinstance(v, float):
        return {"type": "float", "value": v}
    if isinstance(v, bytes):
        return {"type": "blob", "base64": base64.b64encode(v).decode()}
    return {"type": "text", "value": v}


class FakeLibsql(httpx.MockTransport):
    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
        self.calls = 0      # statements run
        self.trips = 0      # HTTP round trips
        super().__init__(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"error": "Unauthorized"})
        if request.url.path != "/v2/pipeline":
            return httpx.Response(404)
        self.trips += 1
        results = []
        for req in json.loads(request.content)["requests"]:
            if req["type"] == "close":
                results.append({"type": "ok", "response": {"type": "close"}})
                continue
            stmt = req["stmt"]
            self.calls += 1
            try:
                cur = self.db.execute(stmt["sql"], [_decode(a) for a in stmt.get("args", [])])
                cols = [{"name": d[0], "decltype": None} for d in (cur.description or [])]
                rows = [[_encode(v) for v in row] for row in cur.fetchall()]
                results.append({"type": "ok", "response": {"type": "execute", "result": {
                    "cols": cols, "rows": rows, "affected_row_count": max(cur.rowcount, 0), "last_insert_rowid": str(cur.lastrowid) if cur.lastrowid else None}}})
            except sqlite3.IntegrityError as e:
                results.append({"type": "error", "error": {"message": f"SQLite error: {e}", "code": "SQLITE_CONSTRAINT"}})
            except sqlite3.Error as e:
                results.append({"type": "error", "error": {"message": f"SQLite error: {e}", "code": "SQLITE_ERROR"}})
        return httpx.Response(200, json={"baton": None, "base_url": None, "results": results})
