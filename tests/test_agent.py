import asyncio
import re
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app import templates
from app.config import IST, brand_config
from app.nlu import _PROMISE
from app.pii import mask, mask_log
from evals.run_eval import NOW, Harness


async def test_two_yes_at_the_same_moment_book_once():
    h = Harness()
    cid, _ = await h.start()
    await h.agent.receive(cid, "tomorrow evening")
    await asyncio.gather(*(h.agent.receive(cid, "yes") for _ in range(5)))
    assert h.tms.count("A1", "REATTEMPT_SCHEDULED") == 1


async def test_start_is_idempotent_and_opted_out_customers_are_never_contacted():
    h = Harness()
    cid, first = await h.start()
    conv, again = await h.agent.start("t", "A1", "eval")
    assert conv["id"] == cid and again == first and len(h.db.messages(cid)) == 1
    _, texts = await h.start("A2", opted_out=True)
    assert texts == []
    assert await h.agent.start("t", "NOPE", "eval") is None


async def test_opt_out_holds_even_when_the_tms_is_down(monkeypatch):
    h = Harness()
    cid, _ = await h.start()
    monkeypatch.setattr("app.config.settings.tms_deadline_s", 0.03)
    h.tms.down = True
    assert len(await h.agent.receive(cid, "STOP")) == 1
    assert await h.agent.receive(cid, "hello") == []
    await h.agent.remind(cid)
    h.tms.down = False
    await h.agent.retry_write(h.db.one("SELECT * FROM outbox"))
    assert h.tms.ships["A1"]["opted_out"] and len([m for m in h.db.messages(cid) if m["sender"] == "agent"]) == 2
    assert (await h.agent.start("t", "A1", "eval"))[1] == []


async def test_one_reminder_then_the_desk():
    h = Harness()
    cid, _ = await h.start()
    for _ in range(3):
        await h.agent.remind(cid)
    assert len(h.db.messages(cid)) == 2
    await h.agent.give_up(cid)
    c = h.db.conversation(cid)
    assert (c["status"], c["outcome"]) == ("ops", "no_reply")
    await h.agent.remind(cid)
    assert len(h.db.messages(cid)) == 2


async def test_agent_is_silent_during_takeover_but_stop_still_works():
    h = Harness()
    cid, _ = await h.start()
    h.db.x("UPDATE conversations SET takeover=1, status='ops'")
    assert await h.agent.receive(cid, "tomorrow evening") == []
    assert len(await h.agent.receive(cid, "STOP")) == 1 and h.tms.ships["A1"]["opted_out"]


@pytest.mark.parametrize("weekday,text,expect", [(3, "day after tomorrow evening", "2026-12-26"), (4, "parso shaam", "2026-12-28"), (5, "kal shaam", "2026-12-28"), (6, "tomorrow evening", "2026-12-28")])
async def test_never_books_a_sunday(weekday, text, expect):
    now = datetime(2026, 12, 21, 10, 0, tzinfo=IST) + timedelta(days=weekday)     # 21 Dec 2026 is a Monday
    h = Harness(now=now)
    await h.play([text, "yes"])
    assert h.tms.ships["A1"]["next_attempt"] == {"date": expect, "slot": "evening"}


async def test_a_slot_that_is_over_today_is_not_booked():
    h = Harness(now=NOW.replace(hour=16))
    conv, replies = await h.play(["today morning", "evening", "yes"])
    assert "already passed" in replies[1][0] and h.tms.ships["A1"]["next_attempt"] == {"date": "2026-12-22", "slot": "evening"}


async def test_rto_after_booking_flags_the_courier_run():
    h = Harness()
    conv, _ = await h.play(["tomorrow evening", "yes", "cancel it, I don't want it", "yes"])
    assert conv["outcome"] == "rto" and any(e["kind"] == "CHECK_COURIER_RUN" for e in h.db.events(conv["id"]))


async def test_brand_policy_blocks_actions(monkeypatch):
    monkeypatch.setitem(__import__("app.config", fromlist=["BRANDS"]).BRANDS["brands"], "Plum", {"allowed_actions": ["reattempt"], "languages": ["en"]})
    h = Harness()
    conv, replies = await h.play(["UPI link bhej do"])
    assert conv["status"] == "ops" and not h.tms.ships["A1"]["timeline"] and "support team" in replies[1][0]
    assert brand_config("Plum")["tone"] == "formal"


def test_templates_are_complete_and_contain_no_promise():
    for key, by_lang in templates.T.items():
        assert set(by_lang) == set(templates.LANGS), key
        fields = {lang: set(re.findall(r"{(\w+)}", t)) for lang, t in by_lang.items()}
        assert len({frozenset(f) for f in fields.values()}) == 1, (key, fields)
        if _PROMISE.search(by_lang["en"]):
            assert "cannot offer or promise" in by_lang["en"], key


def test_masking():
    known = ["Kavya Sharma", "108, Civil Lines", "Mumbai"]
    out = mask("I am kavya, 9167021521 or +91 91670 21521, k@x.in, at Civil Lines 400013", known)
    for secret in ("kavya", "91670", "21521", "k@x.in", "Civil", "400013"):
        assert secret.lower() not in out.lower(), out
    assert "9167021521" not in mask_log("POST 9167021521 tms_abc123") and "tms_abc" not in mask_log("tms_abc123")


class FakeClaude:
    def __init__(self, answer):
        self.prompts, self.answer = [], answer
        self.beta = SimpleNamespace(messages=self)

    async def create(self, **kw):
        self.prompts.append(kw["messages"][0]["content"])
        if isinstance(self.answer, Exception):
            raise self.answer
        return SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(input_tokens=500, output_tokens=40), content=[SimpleNamespace(type="text", text=self.answer)])


async def test_llm_sees_masked_text_and_only_leads_to_a_confirmation():
    ai = FakeClaude('{"intent":"deliver","day":"tomorrow","slot":"evening"}')
    h = Harness(llm=ai)
    conv, replies = await h.play(["zzz Kavya wibble 9167021521 wobble"])
    assert ai.prompts and not re.search(r"kavya|9167021521", ai.prompts[0], re.I)
    assert "confirm" in replies[1][0].lower() and not h.tms.ships["A1"]["timeline"]
    assert h.db.one("SELECT cost_inr FROM llm_calls")["cost_inr"] > 0


async def test_addresses_are_never_sent_to_the_llm():
    ai = FakeClaude('{"intent":"unclear","day":"none","slot":"none"}')
    h = Harness(llm=ai)
    await h.play(["Flat 302, Shanti Apartments, Sector 21, near SBI ATM, 400021", "yes", "blorp"], reason="ADDRESS_ISSUE")
    assert not any("Shanti" in p or "400021" in p for p in ai.prompts)


@pytest.mark.parametrize("answer", ["not json", '{"intent":"give_refund"}', RuntimeError("down")])
async def test_llm_failure_falls_back_to_asking_again(answer):
    h = Harness(llm=FakeClaude(answer))
    conv, replies = await h.play(["zzz wibble"])
    assert "did not understand" in replies[1][0] and conv["status"] == "waiting"


async def test_known_pii_is_not_in_the_timeline():
    h = Harness()
    conv, _ = await h.play(["Flat 302, Shanti Apartments, near SBI ATM, 400021", "yes"], reason="ADDRESS_ISSUE")
    text = str(h.db.events(conv["id"])) + str(conv["phone_masked"])
    assert "Shanti" not in text and "9167021521" not in text and "Kavya" not in text


# ---------------------------------------------------------------- found by the customer test personas
async def test_a_phone_number_is_noted_and_never_read_as_no():
    h = Harness()
    conv, replies = await h.play(["my alternate no is 98765 43210", "yes"])
    assert "noted your number" in replies[1][0] and not conv["state"]["done"].get("rto") and conv["outcome"] != "rto"
    assert not h.tms.ships["A1"]["timeline"]
    assert any(e["kind"] == "PHONE_GIVEN" for e in h.db.events(conv["id"]))


@pytest.mark.parametrize("text", ["band karo", "band karo ye messages", "बंद करो", "please band karo"])
async def test_band_karo_opts_out(text):
    h = Harness()
    conv, _ = await h.play([text])
    assert conv["status"] == "opted_out"


async def test_after_handing_to_a_person_the_agent_does_not_start_over():
    h = Harness()
    conv, replies = await h.play(["mujhe kisi insaan se baat karni hai", "hello?? koi hai?"])
    assert conv["status"] == "ops"
    assert "support team" in replies[2][0].lower() and "?" not in replies[2][0]
    events = [e["kind"] for e in h.db.events(conv["id"])]
    assert events.count("HANDED_TO_OPS") == 1


# ---------------------------------------------------------------- apology, and START after STOP
@pytest.mark.parametrize("text", ["bhai 3 baar aaya hi nahi delivery boy, jhooth bol rahe ho", "Nobody came!!! worst service", "कोई नहीं आया, कितनी बार बोलूँ", "யாரும் வரவில்லை"])
async def test_an_upset_customer_gets_one_apology_then_help(text):
    h = Harness()
    conv, replies = await h.play([text, "still nobody came, kab tak?"])
    sorry = {t["apology"][lang] for t in [templates.T] for lang in t["apology"]} if hasattr(templates, "T") else None
    first, second = replies[1][0], replies[2][0]
    assert any(w in first.lower() for w in ("sorry", "खेद", "வருந்து")) and "?" in first          # sorry, then the question
    assert not any(w in second.lower() for w in ("sorry about the missed", "खेद", "வருந்து", "isse hui pareshani"))
    assert conv["status"] != "closed"


async def test_a_calm_customer_gets_no_apology():
    h = Harness()
    _, replies = await h.play(["tomorrow evening please"])
    assert "sorry" not in replies[1][0].lower()


async def test_start_after_stop_reopens_the_chat_for_the_desk():
    h = Harness()
    conv, replies = await h.play(["STOP", "hello", "START"])
    assert "START" in replies[1][0] and replies[2] == []
    assert "welcome back" in replies[3][0].lower()
    conv = h.db.conversation(conv["id"])
    assert conv["status"] == "ops" and conv["outcome"] is None and "START" in conv["needs_ops"]
    again = await h.agent.receive(conv["id"], "kal shaam")
    assert again and "support team" in again[0].lower() and not h.tms.count("A1", "REATTEMPT_SCHEDULED")
    assert len(await h.agent.receive(conv["id"], "STOP")) == 1 and h.db.conversation(conv["id"])["status"] == "opted_out"


@pytest.mark.parametrize("text", ["START", "start again", "unstop", "please start", "messages phir se bhejo", "शुरू करो", "phir se shuru karo"])
async def test_start_words(text):
    h = Harness()
    conv, replies = await h.play(["STOP", text])
    assert h.db.conversation(conv["id"])["status"] == "ops", text


async def test_other_words_after_stop_stay_unanswered():
    h = Harness()
    conv, replies = await h.play(["STOP", "start the delivery tomorrow"])
    assert replies[2] == [] and h.db.conversation(conv["id"])["status"] == "opted_out"


@pytest.mark.parametrize("text, clock", [("tomorrow evening", "evening (4–8 pm)"), ("kal subah", "subah (9–12 baje)"),
                                         ("kal dopahar", "dopahar (12–4 baje)"), ("நாளை மாலை", "மாலை (4–8 மணி)")])
async def test_slots_are_shown_with_clock_times(text, clock):
    h = Harness()
    _, replies = await h.play([text])
    assert clock in replies[1][0]


async def test_the_first_question_lists_the_slot_times():
    h = Harness()
    _, replies = await h.play(["hi"])
    assert "morning (9 am–12 pm), afternoon (12–4 pm) or evening (4–8 pm)" in " ".join(replies[1])


@pytest.mark.parametrize("text, slot", [("aaj raat 10 baje", "evening"), ("tomorrow 8:30 pm", "evening"), ("tomorrow 7 am", "morning")])
async def test_a_time_outside_courier_hours_gets_the_nearest_slot_and_a_note(text, slot):
    h = Harness()
    conv, replies = await h.play([text, "yes"])
    assert "nearest" in replies[1][0] or "sabse paas" in replies[1][0]
    assert h.tms.ships["A1"]["next_attempt"]["slot"] == slot


@pytest.mark.parametrize("text", ["tomorrow 7 pm", "kal shaam 6 baje", "kal subah 10 baje"])
async def test_a_time_inside_courier_hours_gets_no_note(text):
    h = Harness()
    _, replies = await h.play([text])
    assert "nearest" not in replies[1][0] and "sabse paas" not in replies[1][0]
