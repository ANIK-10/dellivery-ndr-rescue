"""Translation is for the desk only: masked before it leaves, cached, never sent to the customer."""
import json
import re
from types import SimpleNamespace

from app.main import app
from app.translate import hide, message_lang, reading, unhide
from tests.test_api import DESK, api, login, start  # noqa: F401  (fixture)

AT = "2026-12-22T06:00:00.000+00:00"   # 11:30 IST, Tuesday


def test_language_tags():
    assert message_lang("kal shaam ko bhej do") == "hinglish"
    assert message_lang("naalai maalai anuppunga") == "ta-latn"
    assert message_lang("நாளை மாலை அனுப்புங்கள்") == "ta"
    assert message_lang("मुझे कल शाम चाहिए") == "hi"
    assert message_lang("ok") is None


def test_rules_reading_uses_the_time_the_message_was_sent():
    assert reading("kal shaam ko bhej do", AT) == "Wants delivery Wed 23 Dec, evening."
    assert reading("kal shaam ko bhej do", "2026-12-24T06:00:00.000+00:00") == "Wants delivery Fri 25 Dec, evening."
    assert reading("nahi chahiye mujhe", AT) == "Does not want the parcel."
    assert reading("STOP", AT) == "Asks us to stop messaging."
    assert reading("zzz qqq", AT) is None


def test_hide_and_put_back():
    text, found = hide("Main Kavya, 9167021521, Civil Lines 400013", ["Kavya Sharma", "Civil Lines"])
    assert not re.search(r"kavya|9167|civil|400013", text, re.I)
    assert unhide(text.replace("Main", "I am"), found) == "I am Kavya, 9167021521, Civil Lines 400013"
    assert unhide("[9] stays", found) == "[9] stays"


def _chat(api, *texts):
    cid = start(api).json()["conversation_id"]
    for t in texts:
        api.post(f"/api/eval/conversations/{cid}/messages", json={"text": t})
    login(api)
    return cid, api.get(f"/api/ops/conversations/{cid}").json()["messages"]


def test_without_a_model_romanised_text_gets_the_rules_reading(api):
    cid, msgs = _chat(api, "kal shaam ko bhej do")
    mine = next(m for m in msgs if m["sender"] == "customer")
    assert mine["lang"] == "hinglish"
    r = api.post(f"/api/ops/conversations/{cid}/translate", json={"target": "en", "ids": [m["id"] for m in msgs]}).json()
    assert r["engine"] == "rules" and [i["id"] for i in r["items"]] == [mine["id"]]
    assert r["items"][0]["text"].startswith("Wants delivery") and r["items"][0]["engine"] == "rules"
    assert api.get("/api/ops/metrics").json()["flags"]["translate"] == "rules"
    # the customer's chat is untouched
    token = app.state.db.conversation(cid)["token"]
    assert all("Wants delivery" not in m["text"] for m in api.get(f"/api/chat/{token}").json()["messages"])


def test_translate_needs_the_desk_and_a_known_language(api):
    cid = start(api).json()["conversation_id"]
    assert api.post(f"/api/ops/conversations/{cid}/translate", json={"target": "en", "ids": [1]}).status_code == 401
    login(api)
    assert api.post(f"/api/ops/conversations/{cid}/translate", json={"target": "xx", "ids": [1]}).status_code == 422
    assert api.post(f"/api/ops/conversations/{cid}/translate", json={"target": "en", "ids": []}).status_code == 422
    assert api.post("/api/ops/conversations/nope/translate", json={"target": "en", "ids": [1]}).status_code == 404


class FakeClaude:
    def __init__(self):
        self.prompts = []
        self.beta = SimpleNamespace(messages=self)

    async def create(self, **kw):
        prompt = kw["messages"][0]["content"]
        self.prompts.append(prompt)
        items = json.loads(prompt.split("Messages:\n", 1)[1])
        out = [{"id": i["id"], "source": "Hindi (romanised)", "text": "EN: " + i["text"]} for i in items]
        return SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(input_tokens=300, output_tokens=60),
                               content=[SimpleNamespace(type="text", text=json.dumps({"items": out}))])


def test_with_claude_text_is_masked_restored_and_cached(api, monkeypatch):
    fake = FakeClaude()
    monkeypatch.setattr(app.state.translator, "client", fake)
    cid, msgs = _chat(api, "mera number 9167021521 hai, kal bhejo")
    conv = app.state.db.conversation(cid)
    ids = [m["id"] for m in msgs]
    r = api.post(f"/api/ops/conversations/{cid}/translate", json={"target": "en", "ids": ids}).json()
    assert r["engine"] == "claude" and len(r["items"]) == len(ids)
    sent = fake.prompts[0]
    assert "9167021521" not in sent and (not conv["name"] or conv["name"].split()[0].lower() not in sent.lower())
    mine = next(i for i in r["items"] if "kal bhejo" in i["text"])
    assert "9167021521" in mine["text"]               # put back for the desk, who can see it anyway
    api.post(f"/api/ops/conversations/{cid}/translate", json={"target": "en", "ids": ids})
    assert len(fake.prompts) == 1                      # second time from the cache
    assert app.state.db.one("SELECT COUNT(*) n FROM llm_calls WHERE conv=?", cid)["n"] == 1


class FakeReplyClaude:
    def __init__(self):
        self.prompts = []
        self.beta = SimpleNamespace(messages=self)

    async def create(self, **kw):
        prompt = kw["messages"][0]["content"]
        self.prompts.append(prompt)
        msg = prompt.split("Agent's message:\n", 1)[1]
        out = {"text": "TA: " + msg, "back": "EN: " + msg}
        return SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(input_tokens=200, output_tokens=40),
                               content=[SimpleNamespace(type="text", text=json.dumps(out))])


def test_reply_translation_needs_the_ai_and_sends_nothing(api):
    cid, _ = _chat(api, "naalai maalai")
    before = len(app.state.db.messages(cid))
    r = api.post(f"/api/ops/conversations/{cid}/reply-translation", json={"text": "We will come tomorrow", "target": "ta"})
    assert r.status_code == 409 and len(app.state.db.messages(cid)) == before


def test_reply_translation_is_masked_and_only_returned(api, monkeypatch):
    fake = FakeReplyClaude()
    monkeypatch.setattr(app.state.translator, "client", fake)
    cid, _ = _chat(api, "naalai maalai")
    conv = app.state.db.conversation(cid)
    before = len(app.state.db.messages(cid))
    text = f"Hi {conv['name'] or 'there'}, call 9167021521 if needed"
    r = api.post(f"/api/ops/conversations/{cid}/reply-translation", json={"text": text, "target": "ta-latn"}).json()
    assert "9167021521" not in fake.prompts[0] and "Tamil written in English letters" in fake.prompts[0]
    if conv["name"]:
        assert conv["name"].split()[0] not in fake.prompts[0]
    assert r["text"] == "TA: " + text and r["back"] == "EN: " + text      # values put back for the desk
    assert len(app.state.db.messages(cid)) == before                        # nothing was sent
    assert api.post(f"/api/ops/conversations/{cid}/reply-translation", json={"text": "x", "target": "zz"}).status_code == 422


def test_sending_a_translated_reply_checks_the_original_and_records_it(api):
    cid, _ = _chat(api, "naalai maalai")
    api.post(f"/api/ops/conversations/{cid}/takeover?on=true")
    blocked = api.post(f"/api/ops/conversations/{cid}/messages", json={"text": "நாளை வருவோம்", "original": "We will come tomorrow and give you a refund", "lang": "ta"})
    assert blocked.status_code == 422
    ok = api.post(f"/api/ops/conversations/{cid}/messages", json={"text": "நாளை வருவோம்", "original": "We will come tomorrow", "lang": "ta"})
    assert ok.status_code == 200
    assert app.state.db.messages(cid)[-1]["text"] == "நாளை வருவோம்"
    ev = [e for e in app.state.db.events(cid) if e["kind"] == "DESK_REPLY_TRANSLATED"]
    assert ev and "into Tamil" in ev[0]["detail"] and "We will come tomorrow" in ev[0]["detail"]
