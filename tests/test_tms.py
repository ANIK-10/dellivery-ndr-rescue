"""TMS client and outbox under the failures the brief warns about."""
import json
import time

import httpx
import pytest

from app.outbox import WritePending, WriteRejected
from app.tms import RateLimiter, TMSClient, TMSError, TMSUnavailable
from evals.run_eval import Harness


def client(handler, **kw):
    return TMSClient("k", base_url="http://tms", transport=httpx.MockTransport(handler), backoff=0.001, **kw)


async def test_retries_5xx_then_succeeds():
    calls = []

    def h(req):
        calls.append(1)
        return httpx.Response(500) if len(calls) < 4 else httpx.Response(200, json={"ok": 1})
    c = client(h)
    assert await c.request("GET", "/x") == {"ok": 1} and len(calls) == 4 and c.stats["retries"] == 3


async def test_4xx_is_final_and_not_retried():
    calls = []

    def h(req):
        calls.append(1)
        return httpx.Response(422, json={"error": {"code": "BAD_DATE", "message": "x"}})
    with pytest.raises(TMSError) as e:
        await client(h).request("POST", "/x", json={}, idem_key="a")
    assert e.value.code == "BAD_DATE" and len(calls) == 1


async def test_429_waits_for_retry_after():
    calls = []

    def h(req):
        calls.append(time.monotonic())
        return httpx.Response(429, headers={"retry-after": "0.3"}) if len(calls) == 1 else httpx.Response(200, json={})
    await client(h).request("GET", "/x")
    assert calls[1] - calls[0] >= 0.3


async def test_gives_up_at_the_deadline():
    with pytest.raises(TMSUnavailable):
        await client(lambda r: httpx.Response(503)).request("GET", "/x", deadline_s=0.05)


async def test_write_without_key_is_refused_before_it_is_sent():
    with pytest.raises(ValueError):
        await client(lambda r: httpx.Response(200, json={})).request("POST", "/x", json={})


async def test_limiter_never_exceeds_the_window_and_reserves_room_for_customers():
    lim, sent = RateLimiter(5, 2, window=0.3), []
    for _ in range(12):
        await lim.acquire(False, time.monotonic() + 10)
        sent.append(time.monotonic())
    assert all(sent[i + 5] - sent[i] >= 0.29 for i in range(len(sent) - 5))
    lim = RateLimiter(5, 2, window=30)
    for _ in range(2):
        await lim.acquire(True, time.monotonic() + 1)
    with pytest.raises(TMSUnavailable):
        await lim.acquire(True, time.monotonic() + 0.05)     # background share is used up
    await lim.acquire(False, time.monotonic() + 0.05)         # customers still get through


async def test_pagination_reads_every_ndr_once():
    h = Harness()
    for i in range(123):
        h.tms.add(f"A{i}")
    seen = [n["awb"] async for n in h.client.iter_ndrs()]
    assert len(seen) == 123 == len(set(seen))


async def booked(h, turns=("tomorrow evening", "yes"), **kw):
    return await h.play(list(turns), **kw)


async def test_lost_response_books_exactly_once():
    h = Harness()
    cid, _ = await h.start()
    await h.agent.receive(cid, "tomorrow evening")
    h.tms.lose_next = 3
    reply = await h.agent.receive(cid, "yes")
    assert h.tms.count("A1", "REATTEMPT_SCHEDULED") == 1 and "booked" in reply[0]
    assert h.tms.writes_without_key == 0 and h.client.stats["replays"] == 1


async def test_outage_is_not_reported_as_booked_and_recovers_with_the_same_key(monkeypatch):
    h = Harness()
    cid, _ = await h.start()
    await h.agent.receive(cid, "tomorrow evening")
    monkeypatch.setattr("app.config.settings.tms_deadline_s", 0.05)
    h.tms.down_after_write = True                             # applied, but we never hear back
    reply = await h.agent.receive(cid, "yes")
    assert "not confirmed yet" in reply[0] and h.db.conversation(cid)["status"] == "ops"
    row = h.db.one("SELECT * FROM outbox")
    assert row["status"] == "pending"
    h.tms.down = False
    await h.agent.retry_write(row)                            # what the worker does, also after a restart
    assert h.tms.count("A1", "REATTEMPT_SCHEDULED") == 1
    assert h.db.one("SELECT status FROM outbox")["status"] == "done" and h.db.conversation(cid)["status"] == "resolved"
    assert "booked" in h.db.messages(cid)[-1]["text"]
    await h.agent.retry_write(row)
    assert len([m for m in h.db.messages(cid) if "booked" in m["text"]]) == 1


async def test_newer_wish_cancels_an_unanswered_older_one(monkeypatch):
    h = Harness()
    cid, _ = await h.start()
    await h.agent.receive(cid, "tomorrow evening")
    monkeypatch.setattr("app.config.settings.tms_deadline_s", 0.05)
    h.tms.down = True
    await h.agent.receive(cid, "yes")
    old = h.db.one("SELECT * FROM outbox")
    h.tms.down = False
    monkeypatch.setattr("app.config.settings.tms_deadline_s", 5)
    await h.agent.receive(cid, "make it friday morning")
    await h.agent.receive(cid, "yes")
    await h.agent.retry_write(old)
    assert h.tms.ships["A1"]["next_attempt"] == {"date": "2026-12-25", "slot": "morning"} and h.tms.count("A1", "REATTEMPT_SCHEDULED") == 1


async def test_stale_replay_is_detected():
    """The sandbox answers 200 with another booking when a key is reused. We must not call that a success."""
    h = Harness()
    cid, _ = await h.start()
    conv = h.db.conversation(cid)
    h.db.x("INSERT INTO outbox(id,conv,awb,action,payload,idem_key,status,created_at) VALUES('x',?,'A1','reattempt',?,'K','pending','t')", cid, json.dumps({"date": "2026-12-23", "slot": "evening"}))
    h.tms.keys["K"] = {**h.tms.ships["A1"], "awb": "OTHER", "status": "REATTEMPT_SCHEDULED", "next_attempt": {"date": "2026-12-23", "slot": "evening"}}
    with pytest.raises(WriteRejected):
        await h.agent.outbox.send(conv, h.client, h.db.one("SELECT * FROM outbox"))


async def test_partial_outage_between_address_and_reattempt(monkeypatch):
    h = Harness()
    cid, _ = await h.start(reason="ADDRESS_ISSUE")
    await h.agent.receive(cid, "Flat 5, MG Road, near SBI ATM, 400021. Deliver tomorrow evening")
    monkeypatch.setattr("app.config.settings.tms_deadline_s", 0.05)
    h.tms.down = True
    await h.agent.receive(cid, "yes")
    h.tms.down = False
    monkeypatch.setattr("app.config.settings.tms_deadline_s", 5)
    await h.agent.retry_write(h.db.one("SELECT * FROM outbox WHERE status='pending'"))
    ship = h.tms.ships["A1"]
    assert ship["address"]["line1"] == "Flat 5, MG Road" and ship["next_attempt"] == {"date": "2026-12-23", "slot": "evening"}
    assert h.tms.count("A1", "ADDRESS_UPDATED") == h.tms.count("A1", "REATTEMPT_SCHEDULED") == 1


async def test_write_pending_is_raised_not_swallowed(monkeypatch):
    h = Harness()
    cid, _ = await h.start()
    h.tms.down = True
    monkeypatch.setattr("app.config.settings.tms_deadline_s", 0.02)
    with pytest.raises(WritePending):
        await h.agent.outbox.write(h.db.conversation(cid), h.client, "rto", {"reason": "x"})
