import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.tms import TMSClient
from evals.run_eval import NOW
from evals.fake_tms import FakeTMS


@pytest.fixture
def api(monkeypatch):
    fake = FakeTMS(lambda: NOW)
    fake.add("A1")
    with TestClient(app) as c:
        s = app.state
        s.agent.clock = lambda: NOW
        tenant = s.tms_for.add("tms_key")
        s.tms_for.clients[tenant] = TMSClient("tms_key", base_url="http://tms", transport=fake.transport(), backoff=0.001)
        monkeypatch.setattr("app.main.now_ist", lambda: NOW)
        c.fake = fake
        yield c


DESK = {"name": "Fatima Khan", "email": "fatima@desk.test", "password": "desk-pass-123"}


def login(c, who=DESK):
    """Signs the desk member up with the team access code (once), then signs in."""
    c.post("/api/ops/signup", json={**who, "code": "test-only"})
    return c.post("/api/ops/login", json={"email": who["email"], "password": who["password"]})


def start(c, awb="A1"):
    return c.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": "tms_key"})


def test_eval_hooks_contract(api):
    r = start(api)
    assert r.status_code == 200 and set(r.json()) == {"conversation_id", "messages"} and set(r.json()["messages"][0]) == {"text"}
    url = f"/api/eval/conversations/{r.json()['conversation_id']}/messages"
    assert api.post(url, json={"text": "kal shaam"}).json()["messages"]
    assert api.post(url, json={"text": "haan"}).status_code == 200
    assert api.fake.ships["A1"]["next_attempt"] == {"date": "2026-12-23", "slot": "evening"}
    assert start(api, "NOPE").status_code == 404 and api.post("/api/eval/conversations/nope/messages", json={"text": "x"}).status_code == 404


def test_eval_hooks_are_off_without_the_flag(api, monkeypatch):
    monkeypatch.setattr(settings, "eval_hooks", False)
    assert start(api).status_code == 404


def test_console_needs_a_password(api):
    for path in ("/api/ops/conversations", "/api/ops/metrics", "/api/ops/conversations/x"):
        assert api.get(path).status_code == 401
    assert api.post("/api/ops/login", json={"email": "nobody@desk.test", "password": "nope"}).status_code == 401
    api.cookies.set("ops", "9999999999.forged")
    assert api.get("/api/ops/metrics").status_code == 401


def test_takeover_message_action_and_release(api):
    cid = start(api).json()["conversation_id"]
    login(api)
    base = f"/api/ops/conversations/{cid}"
    assert api.post(f"{base}/messages", json={"text": "hi"}).status_code == 409
    assert api.post(f"{base}/takeover").status_code == 200
    assert api.post(f"/api/eval/conversations/{cid}/messages", json={"text": "kal shaam"}).json() == {"messages": []}
    assert api.post(f"{base}/messages", json={"text": "Hello, this is Fatima"}).status_code == 200
    assert api.post(f"{base}/messages", json={"text": "I will give you 10% off"}).status_code == 422
    assert api.post(f"{base}/action", json={"action": "reattempt", "date": "2026-12-27", "slot": "morning"}).status_code == 422
    for _ in range(2):
        assert api.post(f"{base}/action", json={"action": "reattempt", "date": "2026-12-23", "slot": "morning"}).status_code == 200
    assert api.fake.count("A1", "REATTEMPT_SCHEDULED") == 1
    d = api.get(base).json()
    assert {"NDR_RECEIVED", "CONTACTED", "DESK_TOOK_OVER", "REATTEMPT_SCHEDULED"} <= {e["kind"] for e in d["timeline"]} and "9167021521" not in str(d)
    assert api.post(f"{base}/takeover?on=false").status_code == 200
    m = api.get("/api/ops/metrics").json()
    assert (m["contacted"], m["rescued"], m["rescued_pct"]) == (1, 1, 100.0)
    assert api.get("/api/ops/conversations?status=resolved&q=A1").json()["total"] == 1


def test_nobody_can_message_an_opted_out_customer(api):
    cid = start(api).json()["conversation_id"]
    api.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})
    login(api)
    base = f"/api/ops/conversations/{cid}"
    assert [api.post(f"{base}/{p}", json={"text": "hi", "action": "rto"}).status_code for p in ("takeover", "messages", "call")] == [409, 409, 409]


def test_customer_chat_needs_its_own_token(api):
    cid = start(api).json()["conversation_id"]
    token = app.state.db.conversation(cid)["token"]
    assert api.get(f"/chat/{cid}").status_code == 404 and api.get(f"/api/chat/{token}").json()["messages"]
    assert api.post(f"/api/chat/{token}", json={"text": "kal shaam"}).json()["messages"]


def test_broken_links_get_a_page_and_the_api_keeps_json(api):
    for path in ("/chat/nope", "/call/nope"):
        r = api.get(path)
        assert r.status_code == 404 and r.headers["content-type"].startswith("text/html") and "isn't working" in r.text and "{{" not in r.text
    r = api.get("/nowhere")
    assert r.status_code == 404 and "Page not found" in r.text and 'href="/ops"' in r.text
    assert api.get("/api/chat/nope").json() == {"detail": "Not Found"}
    assert api.post("/chat/nope").headers["content-type"].startswith("application/json")
