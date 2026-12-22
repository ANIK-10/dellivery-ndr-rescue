from datetime import datetime, time

import pytest

from app import quiet
from app.config import IST, settings
from app.worker import Worker
from evals.run_eval import Harness
from tests.test_api import DESK, api, login, start  # noqa: F401  (the api fixture)

NIGHT = datetime(2026, 12, 22, 22, 30, tzinfo=IST)
MORNING = datetime(2026, 12, 23, 9, 5, tzinfo=IST)


def at(h: int, m: int = 0) -> datetime:
    return datetime(2026, 12, 22, h, m, tzinfo=IST)


def test_window_parsing():
    assert quiet.parse("21:00-09:00") == (time(21), time(9))
    assert quiet.parse(" 13:30 – 14:00 ") == (time(13, 30), time(14))
    for off in ("", "off", "OFF", "none", "09:00-09:00"):
        assert quiet.parse(off) is None
    for bad in ("9pm-9am", "25:00-09:00", "21:00"):
        with pytest.raises(ValueError):
            quiet.parse(bad)


def test_overnight_window_edges():
    win = quiet.parse("21:00-09:00")
    assert [quiet.active(at(h, m), win) for h, m in ((20, 59), (21, 0), (23, 59), (0, 0), (3, 0), (8, 59), (9, 0), (14, 0))] == \
           [False, True, True, True, True, True, False, False]
    assert quiet.ends_at(at(22), win) == datetime(2026, 12, 23, 9, 0, tzinfo=IST)
    assert quiet.ends_at(at(3), win) == datetime(2026, 12, 22, 9, 0, tzinfo=IST)
    assert quiet.ends_at(at(12), win) is None


def test_daytime_window_and_off(monkeypatch):
    win = quiet.parse("13:00-14:00")
    assert quiet.active(at(13, 30), win) and not quiet.active(at(14), win) and not quiet.active(at(12, 59), win)
    monkeypatch.setattr(settings, "quiet_hours", "off")
    assert not quiet.active(NIGHT) and quiet.status(NIGHT) == {"window": "off", "on": False, "active": False, "until": None}


def test_utc_clock_is_read_in_ist():
    # 16:00 UTC is 21:30 IST
    assert quiet.active(datetime.fromisoformat("2026-12-22T16:00:00+00:00"), quiet.parse("21:00-09:00"))


async def test_reminder_waits_for_the_morning():
    h = Harness(now=NIGHT)
    cid, _ = await h.start()
    await h.agent.remind(cid)
    assert len(h.db.messages(cid)) == 1 and h.db.conversation(cid)["reminded_at"] is None
    h.now = MORNING
    await h.agent.remind(cid)
    assert len(h.db.messages(cid)) == 2


async def test_customer_who_writes_at_night_still_gets_an_answer_and_a_booking():
    h = Harness(now=NIGHT)
    cid, _ = await h.start()
    assert await h.agent.receive(cid, "tomorrow evening")
    assert await h.agent.receive(cid, "yes")
    assert h.tms.count("A1", "REATTEMPT_SCHEDULED") == 1


async def test_new_ndrs_stay_queued_overnight():
    h = Harness(now=NIGHT)
    w = Worker(h.db, h.agent, lambda tenant: h.client, "t")
    w.enqueue("t", h.tms.add("A1"))
    await w.contact(5)
    assert h.db.latest_for_awb("t", "A1") is None
    assert h.db.one("SELECT state FROM ndr_queue WHERE awb='A1'")["state"] == "new"
    h.now = MORNING
    await w.contact(5)
    conv = h.db.latest_for_awb("t", "A1")
    assert conv and conv["contacted_at"] and h.db.one("SELECT state FROM ndr_queue WHERE awb='A1'")["state"] == "started"


def test_desk_cannot_place_a_call_at_night(api, monkeypatch):  # noqa: F811
    cid = start(api).json()["conversation_id"]
    login(api)
    monkeypatch.setattr("app.main.now_ist", lambda: NIGHT)
    r = api.post(f"/api/ops/conversations/{cid}/call")
    assert r.status_code == 409 and "09:00" in r.json()["detail"]
    assert api.get("/api/ops/metrics").json()["flags"]["quiet"]["active"] is True
    monkeypatch.setattr("app.main.now_ist", lambda: MORNING)
    assert api.post(f"/api/ops/conversations/{cid}/call").status_code == 200


def test_fonts_are_served_and_cached(api):  # noqa: F811
    r = api.get("/fonts/inter-latin-var.woff2")
    assert r.status_code == 200 and r.content[:4] == b"wOF2" and "immutable" in r.headers["cache-control"] and r.headers["content-type"] == "font/woff2"
    assert api.get("/healthz").headers["cache-control"] == "no-store"
