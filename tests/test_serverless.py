"""Running on a serverless host (Vercel): hosted database, background rounds, starting on the first request."""
import asyncio
import os
import sqlite3

import httpx
import pytest

from app import db as dbmod
from app import main
from app.main import app
from tests.fake_libsql import TOKEN, FakeLibsql
from tests.test_api import DESK, api, login, start  # noqa: F401  (fixture)


def remote_db() -> dbmod.DB:
    old = dbmod.REMOTE_TRANSPORT_FACTORY
    dbmod.REMOTE_TRANSPORT_FACTORY = FakeLibsql
    try:
        return dbmod.DB("", "libsql://fake-db.test", TOKEN)
    finally:
        dbmod.REMOTE_TRANSPORT_FACTORY = old


def test_the_suite_uses_the_storage_it_was_asked_for(api):
    assert app.state.db.remote is (os.environ.get("TEST_DB") == "remote")


def test_hosted_database_round_trips_every_kind_of_value():
    db = remote_db()
    assert db.backend.url == "https://fake-db.test/v2/pipeline"
    db.x("CREATE TABLE t(a INTEGER, b REAL, c TEXT, d BLOB, e TEXT)")
    big = 2**62 + 7
    assert db.x("INSERT INTO t VALUES(?,?,?,?,?)", big, 1.5, "कल शाम ko bhej do", b"\x00\xff", None) == 1
    assert db.one("SELECT * FROM t") == {"a": big, "b": 1.5, "c": "कल शाम ko bhej do", "d": b"\x00\xff", "e": None}
    assert db.x("UPDATE t SET e='x'") == 1 and db.x("UPDATE t SET e='y' WHERE a=0") == 0
    assert db.q("SELECT a FROM t WHERE a>?", 0) == [{"a": big}]


def test_hosted_database_reports_constraint_and_auth_errors():
    db = remote_db()
    db.x("INSERT INTO users(name, email, pw, created_at) VALUES('A', 'a@desk.test', 'x', 'now')")
    with pytest.raises(sqlite3.IntegrityError):
        db.x("INSERT INTO users(name, email, pw, created_at) VALUES('B', 'a@desk.test', 'y', 'now')")
    with pytest.raises(sqlite3.OperationalError):
        db.q("SELECT nope FROM users")
    bad = dbmod._Remote("libsql://fake-db.test", "wrong-token", FakeLibsql())
    with pytest.raises(sqlite3.OperationalError, match="TURSO_AUTH_TOKEN"):
        bad.run("SELECT 1", ())


def test_hosted_database_retries_a_read_but_never_a_write():
    fake, tries = FakeLibsql(), []

    def flaky(request):
        tries.append(1)
        if len(tries) == 1:
            raise httpx.ConnectError("dropped")
        return fake.handle(request)
    r = dbmod._Remote("libsql://fake-db.test", TOKEN, httpx.MockTransport(flaky))
    assert r.run("SELECT 1 AS one", ())[0] == [{"one": 1}] and len(tries) == 2
    tries.clear()
    with pytest.raises(httpx.ConnectError):
        r.run("CREATE TABLE z(a)", ())
    assert len(tries) == 1


def test_an_existing_hosted_database_is_upgraded_in_place(monkeypatch):
    fake = FakeLibsql()
    fake.db.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, pw TEXT NOT NULL, created_at TEXT NOT NULL, last_login TEXT)")
    fake.db.execute("INSERT INTO users(name, email, pw, created_at) VALUES('A', 'a@desk.test', 'x', 'now')")
    monkeypatch.setattr(dbmod, "REMOTE_TRANSPORT_FACTORY", lambda: fake)
    db = dbmod.DB("", "libsql://fake-db.test", TOKEN)
    assert db.one("SELECT name, sess, prev_login, pw_changed_at FROM users") == {"name": "A", "sess": 0, "prev_login": None, "pw_changed_at": None}


# --- background rounds ------------------------------------------------------
def test_the_scheduler_needs_the_cron_secret(api, monkeypatch):
    monkeypatch.setattr(main.settings, "serverless", True)
    monkeypatch.setattr(main.settings, "cron_secret", "")
    assert api.get("/api/cron/tick", headers={"Authorization": "Bearer "}).status_code == 401      # no secret set: closed
    monkeypatch.setattr(main.settings, "cron_secret", "s3cret-cron")
    assert api.get("/api/cron/tick").status_code == 401
    assert api.get("/api/cron/tick", headers={"Authorization": "Bearer wrong"}).status_code == 401
    r = api.get("/api/cron/tick", headers={"Authorization": "Bearer s3cret-cron"})
    assert r.status_code == 200 and r.json()["ran"] is True and app.state.db.get("last_tick")
    assert api.get("/healthz").json()["last_tick"]


def test_only_one_round_runs_at_a_time(api, monkeypatch):
    monkeypatch.setattr(main.settings, "serverless", True)
    w = app.state.worker
    assert w.lease(55) is True and w.lease(55) is False                  # a second process finds it taken
    assert asyncio.run(w.round()) == {"ran": False, "why": "another round is running"}
    app.state.db.x("UPDATE kv SET v='0' WHERE k='tick_lease'")
    assert asyncio.run(w.round())["ran"] is True
    assert w.lease(55) is True                                          # the round gave the lease back


def test_a_round_sends_due_reminders(api, monkeypatch):
    monkeypatch.setattr(main.settings, "serverless", True)
    monkeypatch.setattr("app.quiet.active", lambda now: False)
    cid = start(api).json()["conversation_id"]
    app.state.db.x("UPDATE conversations SET last_agent_at='2000-01-01T00:00:00+00:00', last_customer_at=NULL WHERE id=?", cid)
    assert asyncio.run(app.state.worker.round())["ran"] is True
    assert app.state.db.conversation(cid)["reminded_at"]


def test_the_open_desk_keeps_rounds_going(api, monkeypatch):
    assert api.post("/api/ops/tick").status_code == 401
    login(api)
    assert api.post("/api/ops/tick").json() == {"ran": False, "why": "the always-on worker does this"}
    monkeypatch.setattr(main.settings, "serverless", True)
    assert api.post("/api/ops/tick").json()["ran"] is True


def test_work_after_the_reply_finishes_first_on_serverless(monkeypatch):
    done = []

    async def job():
        await asyncio.sleep(0)
        done.append(1)
    monkeypatch.setattr(main.settings, "serverless", True)
    asyncio.run(main._later(job()))
    assert done == [1]


def test_reset_email_is_sent_before_the_reply_on_serverless(api, monkeypatch):
    monkeypatch.setattr(main.settings, "serverless", True)
    monkeypatch.setattr(main, "_login_failures", {})
    login(api)
    sent = []
    monkeypatch.setattr(main, "_send_reset", lambda user, link, email: sent.append(link))
    assert api.post("/api/ops/forgot", json={"email": DESK["email"]}).status_code == 200
    assert len(sent) == 1 and "#reset=" in sent[0]                     # no waiting: it happened inside the request


def test_the_first_request_starts_the_app_when_the_host_skips_startup(monkeypatch):
    monkeypatch.delattr(app.state, "db", raising=False)

    async def call():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://desk.test") as c:   # no startup event
            return await c.get("/healthz")
    r = asyncio.run(call())
    assert r.status_code == 200 and r.json()["ok"] is True and hasattr(app.state, "db")


def test_links_point_at_the_vercel_address(monkeypatch):
    from app.config import Settings
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "ndr-desk.vercel.app")
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("DB_PATH", raising=False)
    s = Settings()
    assert s.public_url == "https://ndr-desk.vercel.app" and s.serverless and s.db_path == "/tmp/ndr.db"


def test_the_code_runs_on_python_312():
    """Vercel's Python is 3.12; the code must not use anything newer."""
    import ast
    from pathlib import Path
    root = Path(main.__file__).resolve().parent.parent
    for f in (root / "app").glob("*.py"):
        ast.parse(f.read_text(encoding="utf-8"), filename=str(f), feature_version=(3, 12))


def test_the_desk_reads_take_one_trip_to_the_hosted_database(monkeypatch):
    """Each trip to a hosted database is a network round trip; the screens the desk refreshes every few
    seconds must each cost one, plus one for the sign-in check."""
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        db = remote_db()
        monkeypatch.setattr(app.state, "db", db)
        monkeypatch.setattr(app.state.agent, "db", db, raising=False)
        login(c)
        cid = db.create_conversation(tenant="t1", awb="AWB-TRIPS", name="Trip Test", phone_masked="xx", brand="B", reason="CUSTOMER_NOT_REACHABLE",
                                     city="Pune", lang="en", status="waiting", source="live")["id"]
        fake = db.backend.http._transport
        for path in ("/api/ops/conversations", "/api/ops/metrics?source=live", f"/api/ops/conversations/{cid}"):
            before = fake.trips
            assert c.get(path).status_code == 200, path
            assert fake.trips - before <= 2, (path, fake.trips - before)
        assert c.get(f"/api/ops/conversations/{cid}").json()["conversation"]["awb"] == "AWB-TRIPS"
        assert c.get("/api/ops/conversations/conv_missing").status_code == 404


def test_hosted_database_queries_do_not_wait_for_each_other():
    db = remote_db()
    assert db._io is not db.lock                  # the local file keeps its lock; the hosted client does not need it
    local = dbmod.DB(":memory:")
    assert local._io is local.lock
