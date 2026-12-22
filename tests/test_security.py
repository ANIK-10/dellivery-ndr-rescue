"""Findings from the security pass: the desk's money-promise guard, logins, the chat link and desk replies."""
import pytest

from app import main
from app.main import app
from app.nlu import desk_promises_money
from tests.test_api import DESK, api, login, start  # noqa: F401  (fixture)

DODGES = ["रिफ़ंड", "re-fund", "r e f u n d", "cash-back", "money-back", "dis\u200bcount", "re\u00adfund", "rеfund", "ｒｅｆｕｎｄ",
          "diskount", "disc0unt", "refnd", "ten percent off", "₹50 kam", "50 rupees off", "delivery is free", "डिलीवरी मुफ्त है",
          "पैसे लौटा देंगे", "we will reimburse you", "we will give your money back"]
FINE = ["We will come tomorrow evening", "Your parcel will be returned to the seller", "पार्सल लौटा देंगे", "Please keep ₹399 ready",
        "We are fundamentally committed", "count on us", "refine your address", "the discussion", "I have booked Wednesday morning"]


@pytest.mark.parametrize("text", DODGES)
def test_the_desk_cannot_promise_money_by_spelling_it_differently(text):
    assert desk_promises_money(text)


@pytest.mark.parametrize("text", FINE)
def test_ordinary_desk_replies_still_go_through(text):
    assert not desk_promises_money(text)


def _taken_over(api):
    cid = start(api).json()["conversation_id"]
    assert login(api).status_code == 200
    api.post(f"/api/ops/conversations/{cid}/takeover?on=true")
    return cid


def test_desk_replies_are_checked(api):
    cid = _taken_over(api)
    url = f"/api/ops/conversations/{cid}/messages"
    before = len(app.state.db.messages(cid))
    assert api.post(url, json={"text": "r e f u n d tomorrow"}).status_code == 422
    assert api.post(url, json={"text": "   "}).status_code == 422
    assert api.post(url, json={"text": "Kal aayenge", "original": "We come tomorrow", "lang": "xx"}).status_code == 422
    assert len(app.state.db.messages(cid)) == before
    assert api.post(url, json={"text": "We will come tomorrow"}).status_code == 200


def test_a_stranger_cannot_lock_the_desk_out(api, monkeypatch):
    monkeypatch.setattr(main, "_login_failures", {"203.0.113.9": [main.time.time()] * 20})
    assert login(api).status_code == 200


def test_too_many_wrong_passwords_from_one_place_are_refused(api, monkeypatch):
    monkeypatch.setattr(main, "_login_failures", {})
    for _ in range(20):
        assert api.post("/api/ops/login", json={"email": DESK["email"], "password": "wrong"}).status_code == 401
    assert login(api).status_code == 429


def test_sign_out_ends_the_session(api):
    _taken_over(api)
    assert api.get("/api/ops/metrics").status_code == 200
    assert api.post("/api/ops/logout").status_code == 200
    assert api.get("/api/ops/metrics").status_code == 401


def test_the_chat_link_is_bounded(api, monkeypatch):
    cid = _taken_over(api)
    token = app.state.db.conversation(cid)["token"]
    assert api.get(f"/api/chat/{token}?after=99999999999999999999").status_code == 422
    assert api.get(f"/api/chat/{token}?after=-1").status_code == 422
    monkeypatch.setattr(main, "_chat_sent", {token: [main.time.time()] * main.CHAT_PER_MINUTE})
    assert api.post(f"/api/chat/{token}", json={"text": "hello"}).status_code == 429


def test_search_treats_percent_as_a_letter(api):
    _taken_over(api)
    assert api.get("/api/ops/conversations?q=%25").json()["total"] == 0
    assert api.get("/api/ops/conversations?q=A1").json()["total"] >= 1


def test_the_desk_cannot_silently_undo_a_return_or_move_a_booking(api):
    cid = _taken_over(api)
    base = f"/api/ops/conversations/{cid}/action"
    assert api.post(base, json={"action": "reattempt", "date": "2026-12-23", "slot": "morning"}).status_code == 200
    moved = api.post(base, json={"action": "reattempt", "date": "2026-12-23", "slot": "evening"})
    assert moved.status_code == 409 and "Confirm" in moved.json()["detail"]
    assert api.post(base, json={"action": "reattempt", "date": "2026-12-23", "slot": "evening", "replace": True}).status_code == 200
    assert api.post(base, json={"action": "rto"}).status_code == 200
    assert api.post(base, json={"action": "rto"}).status_code == 409
    back = api.post(base, json={"action": "reattempt", "date": "2026-12-24", "slot": "morning"})
    assert back.status_code == 409 and "return" in back.json()["detail"].lower()
    assert api.post(base, json={"action": "reattempt", "date": "2026-12-24", "slot": "morning", "replace": True}).status_code == 200


def test_sign_up_needs_the_team_access_code(api, monkeypatch):
    monkeypatch.setattr(main, "_login_failures", {})
    who = {"name": "Arjun Rao", "email": "arjun@desk.test", "password": "arjun-pass-1"}
    r = api.post("/api/ops/signup", json={**who, "code": "guess"})
    assert r.status_code == 403 and "team access code" in r.json()["detail"]
    assert api.get("/api/ops/me").status_code == 401
    r = api.post("/api/ops/signup", json={**who, "email": "  Arjun@Desk.TEST ", "code": "test-only"})
    assert r.status_code == 200 and r.json() == {"name": "Arjun Rao", "email": "arjun@desk.test"}
    assert api.get("/api/ops/me").json()["name"] == "Arjun Rao"
    assert api.post("/api/ops/signup", json={**who, "code": "test-only"}).status_code == 409


@pytest.mark.parametrize("change, words", [({"password": "short"}, "8 characters"), ({"email": "not-an-email"}, "valid email"), ({"name": "   "}, "your name")])
def test_sign_up_checks_the_details(api, change, words):
    who = {"name": "Meera Iyer", "email": "meera@desk.test", "password": "meera-pass-1", "code": "test-only", **change}
    r = api.post("/api/ops/signup", json=who)
    assert r.status_code == 422 and words in r.json()["detail"]


def test_sign_up_is_closed_without_a_team_code(api, monkeypatch):
    monkeypatch.setattr(main.settings, "ops_password", "")
    r = api.post("/api/ops/signup", json={"name": "X", "email": "x@desk.test", "password": "long-enough", "code": ""})
    assert r.status_code == 403


def test_each_person_signs_in_with_their_own_password(api, monkeypatch):
    monkeypatch.setattr(main, "_login_failures", {})
    login(api)
    api.post("/api/ops/logout")
    assert api.post("/api/ops/login", json={"email": DESK["email"], "password": "test-only"}).status_code == 401    # the team code is not a password
    wrong_user = api.post("/api/ops/login", json={"email": "ghost@desk.test", "password": DESK["password"]})
    assert wrong_user.status_code == 401 and wrong_user.json()["detail"] == "Wrong email or password"
    r = api.post("/api/ops/login", json={"email": DESK["email"].upper(), "password": DESK["password"]})
    assert r.status_code == 200 and api.get("/api/ops/me").json()["email"] == DESK["email"]
    stored = main.app.state.db.one("SELECT pw FROM users WHERE email=?", DESK["email"])["pw"]
    assert stored.startswith("scrypt$") and DESK["password"] not in stored


def test_desk_actions_carry_the_person_s_name(api):
    cid = start(api).json()["conversation_id"]
    login(api)
    api.post(f"/api/ops/conversations/{cid}/takeover?on=true")
    timeline = api.get(f"/api/ops/conversations/{cid}").json()["timeline"]
    assert any(e["kind"] == "DESK_TOOK_OVER" and e["detail"] == f"by {DESK['name']}" for e in timeline)


def test_a_session_for_a_removed_account_stops_working(api):
    login(api)
    main.app.state.db.x("DELETE FROM users WHERE email=?", DESK["email"])
    assert api.get("/api/ops/me").status_code == 401


def _ask_reset(api, monkeypatch, email):
    sent = []
    monkeypatch.setattr(main, "_send_reset", lambda user, link, email: sent.append((user["email"], link, email)))
    r = api.post("/api/ops/forgot", json={"email": email})
    for _ in range(100):
        if sent:
            break
        main.time.sleep(0.01)
    return r, sent


def test_forgot_password_gives_the_same_answer_for_any_email(api, monkeypatch):
    monkeypatch.setattr(main, "_login_failures", {})
    login(api)
    known, sent = _ask_reset(api, monkeypatch, DESK["email"].upper())
    unknown, nothing = _ask_reset(api, monkeypatch, "ghost@desk.test")
    assert known.status_code == unknown.status_code == 200 and known.json() == unknown.json()
    assert sent and sent[0][0] == DESK["email"] and "/ops#reset=" in sent[0][1] and not nothing


def test_a_reset_link_sets_a_new_password_once_and_ends_old_sessions(api, monkeypatch):
    monkeypatch.setattr(main, "_login_failures", {})
    login(api)
    old_cookie = api.cookies.get("ops")
    _, sent = _ask_reset(api, monkeypatch, DESK["email"])
    token = sent[0][1].split("#reset=")[1]
    assert main.app.state.db.one("SELECT 1 FROM password_resets WHERE token=?", token) is None     # only the hash is stored
    assert api.post("/api/ops/reset/check", json={"token": token}).json()["email"] == DESK["email"]
    assert api.post("/api/ops/reset", json={"token": token, "password": "short"}).status_code == 422
    r = api.post("/api/ops/reset", json={"token": token, "password": "brand-new-pass"})
    assert r.status_code == 200 and r.json()["name"] == DESK["name"] and api.get("/api/ops/me").status_code == 200
    again = api.post("/api/ops/reset", json={"token": token, "password": "another-pass-1"})
    assert again.status_code == 400 and "expired or was already used" in again.json()["detail"]
    api.cookies.clear()
    api.cookies.set("ops", old_cookie)
    assert api.get("/api/ops/me").status_code == 401                                               # the session from before the reset is over
    api.cookies.clear()
    assert api.post("/api/ops/login", json={"email": DESK["email"], "password": DESK["password"]}).status_code == 401
    assert api.post("/api/ops/login", json={"email": DESK["email"], "password": "brand-new-pass"}).status_code == 200


def test_only_the_newest_reset_link_works_and_links_expire(api, monkeypatch):
    monkeypatch.setattr(main, "_login_failures", {})
    login(api)
    _, first = _ask_reset(api, monkeypatch, DESK["email"])
    _, second = _ask_reset(api, monkeypatch, DESK["email"])
    old, new = (s[0][1].split("#reset=")[1] for s in (first, second))
    assert api.post("/api/ops/reset/check", json={"token": old}).status_code == 400
    main.app.state.db.x("UPDATE password_resets SET expires_at=?", main.time.time() - 1)
    assert api.post("/api/ops/reset/check", json={"token": new}).status_code == 400


class FakeSMTP:
    sent: list = []
    fail: Exception | None = None

    def __init__(self, host, port, timeout):
        FakeSMTP.sent.append(("connect", host, port))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        FakeSMTP.sent.append(("tls",))

    def login(self, user, pw):
        if FakeSMTP.fail:
            raise FakeSMTP.fail
        FakeSMTP.sent.append(("login", user))

    def send_message(self, msg):
        FakeSMTP.sent.append(("mail", msg))


@pytest.fixture
def smtp(monkeypatch):
    from app import mailer
    FakeSMTP.sent, FakeSMTP.fail = [], None
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    for k, v in {"smtp_host": "smtp.gmail.com", "smtp_port": 587, "smtp_user": "desk@mail.test", "smtp_password": "x", "mail_from": "desk@mail.test",
                 "public_url": ""}.items():
        monkeypatch.setattr(main.settings, k, v)
    return FakeSMTP


def test_reset_email_has_a_button_and_a_plain_text_copy(smtp):
    main._send_reset({"id": 1, "name": "Fatima <Khan>", "email": "fatima@desk.test"}, "http://127.0.0.1:8000/ops#reset=abc", True)
    assert smtp.sent[0] == ("connect", "smtp.gmail.com", 587) and ("tls",) in smtp.sent and ("login", "desk@mail.test") in smtp.sent
    msg = smtp.sent[-1][1]
    assert msg["To"] == "fatima@desk.test" and "desk@mail.test" in msg["From"] and msg["Subject"] == "Reset your NDR desk password"
    text, page = msg.get_body(("plain",)).get_content(), msg.get_body(("html",)).get_content()
    assert "http://127.0.0.1:8000/ops#reset=abc" in text and "30 minutes" in text
    assert 'href="http://127.0.0.1:8000/ops#reset=abc"' in page and "Fatima &lt;Khan&gt;" in page and "<Khan>" not in page


def test_a_refused_mail_login_is_explained_and_the_link_still_reaches_the_log(smtp, caplog):
    import smtplib
    smtp.fail = smtplib.SMTPAuthenticationError(535, b"Username and Password not accepted")
    main._send_reset({"id": 7, "name": "Fatima Khan", "email": "fatima@desk.test"}, "http://127.0.0.1:8000/ops#reset=abc", True)
    assert "app password" in caplog.text and "PASSWORD RESET for desk user 7" in caplog.text and "#reset=abc" in caplog.text


def test_reset_links_are_emailed_only_with_an_address_nobody_can_forge(api, smtp, monkeypatch):
    monkeypatch.setattr(main, "_login_failures", {})
    login(api)
    assert api.post("/api/ops/forgot", json={"email": DESK["email"]}).json()["emailed"] is False      # Host header "testserver" is not trusted
    assert api.post("http://127.0.0.1:8000/api/ops/forgot", json={"email": DESK["email"]}).json()["emailed"] is True
    monkeypatch.setattr(main.settings, "public_url", "https://desk.example")
    assert api.post("/api/ops/forgot", json={"email": DESK["email"]}).json()["emailed"] is True
    monkeypatch.setattr(main.settings, "smtp_host", "")
    assert api.post("http://127.0.0.1:8000/api/ops/forgot", json={"email": "ghost@desk.test"}).json()["emailed"] is False


def _req(client="127.0.0.1", host="127.0.0.1:8000", extra=()):
    from starlette.requests import Request
    headers = [(b"host", host.encode()), *((k.encode(), v.encode()) for k, v in extra)]
    return Request({"type": "http", "method": "POST", "scheme": "http", "path": "/api/ops/signup", "query_string": b"",
                    "client": (client, 5000), "server": ("127.0.0.1", 8000), "headers": headers})


@pytest.mark.parametrize("request_, local", [
    (_req(), True), (_req(host="localhost:8000"), True), (_req(client="::1", host="[::1]:8000"), True),
    (_req(client="203.0.113.9"), False),                                    # another machine
    (_req(host="desk.example.com"), False),                                 # a proxy on this machine serving a public name
    (_req(extra=[("x-forwarded-for", "203.0.113.9")]), False),              # anything that came through a proxy
    (_req(extra=[("forwarded", "for=203.0.113.9")]), False),
])
def test_only_a_browser_on_this_computer_skips_the_team_code(request_, local):
    assert main._from_this_computer(request_) is local


def test_no_team_code_is_needed_on_this_computer(api, monkeypatch):
    monkeypatch.setattr(main, "_login_failures", {})
    who = {"name": "Local Lead", "email": "lead@desk.test", "password": "lead-pass-1"}
    assert api.get("/api/ops/signup-info").json() == {"code_needed": True}
    assert api.post("/api/ops/signup", json=who).status_code == 403
    monkeypatch.setattr(main, "_from_this_computer", lambda request: True)
    assert api.get("/api/ops/signup-info").json() == {"code_needed": False}
    r = api.post("/api/ops/signup", json=who)
    assert r.status_code == 200 and api.get("/api/ops/me").json()["name"] == "Local Lead"


def test_open_signup_drops_the_team_code_everywhere(api, monkeypatch):
    monkeypatch.setattr(main.settings, "open_signup", True)
    monkeypatch.setattr(main.settings, "ops_password", "")
    assert api.get("/api/ops/signup-info").json() == {"code_needed": False}
    assert api.post("/api/ops/signup", json={"name": "Anyone", "email": "any@desk.test", "password": "any-pass-12"}).status_code == 200


def test_the_account_shows_when_it_was_made_and_last_used(api, monkeypatch):
    monkeypatch.setattr(main, "_login_failures", {})
    api.post("/api/ops/signup", json={**DESK, "code": "test-only"})
    first = api.get("/api/ops/me").json()
    assert first["name"] == DESK["name"] and first["created_at"] and first["session_ends"] and first["prev_login"] is None
    api.post("/api/ops/login", json={"email": DESK["email"], "password": DESK["password"]})
    assert api.get("/api/ops/me").json()["prev_login"]                                       # the sign-in before this one


def test_changing_name_is_free_but_changing_email_needs_the_password(api, monkeypatch):
    monkeypatch.setattr(main, "_login_failures", {})
    login(api)
    r = api.post("/api/ops/me/profile", json={"name": "  Fatima   K. ", "email": DESK["email"]})
    assert r.status_code == 200 and r.json()["name"] == "Fatima K."
    assert api.post("/api/ops/me/profile", json={"name": "Fatima", "email": "new@desk.test"}).status_code == 403
    assert api.post("/api/ops/me/profile", json={"name": "Fatima", "email": "new@desk.test", "password": "wrong-one"}).status_code == 403
    assert api.post("/api/ops/me/profile", json={"name": "", "email": DESK["email"]}).status_code == 422
    assert api.post("/api/ops/me/profile", json={"name": "Fatima", "email": "nope"}).status_code == 422
    other = {"name": "Arjun", "email": "arjun@desk.test", "password": "arjun-pass-1"}
    api.post("/api/ops/signup", json={**other, "code": "test-only"})                          # signs this client in as Arjun
    assert api.post("/api/ops/me/profile", json={"name": "Arjun", "email": DESK["email"], "password": other["password"]}).status_code == 409
    api.post("/api/ops/login", json={"email": DESK["email"], "password": DESK["password"]})
    r = api.post("/api/ops/me/profile", json={"name": "Fatima", "email": "New@Desk.test", "password": DESK["password"]})
    assert r.status_code == 200 and r.json()["email"] == "new@desk.test"
    api.post("/api/ops/logout")
    assert api.post("/api/ops/login", json={"email": "new@desk.test", "password": DESK["password"]}).status_code == 200


def test_changing_the_password_keeps_this_browser_and_ends_the_others(api, monkeypatch):
    monkeypatch.setattr(main, "_login_failures", {})
    login(api)
    other_browser = api.cookies.get("ops")
    api.post("/api/ops/login", json={"email": DESK["email"], "password": DESK["password"]})
    assert api.post("/api/ops/me/password", json={"current": "wrong-one", "new": "fresh-pass-1"}).status_code == 403
    assert api.post("/api/ops/me/password", json={"current": DESK["password"], "new": "short"}).status_code == 422
    assert api.post("/api/ops/me/password", json={"current": DESK["password"], "new": DESK["password"]}).status_code == 422
    before = api.get("/api/ops/me").json()["prev_login"]
    r = api.post("/api/ops/me/password", json={"current": DESK["password"], "new": "fresh-pass-1"})
    assert r.status_code == 200 and r.json()["pw_changed_at"] and r.json()["prev_login"] == before     # not counted as a sign-in
    assert api.get("/api/ops/me").status_code == 200                                         # this browser is still in
    mine = api.cookies.get("ops")
    api.cookies.clear()
    api.cookies.set("ops", other_browser)
    assert api.get("/api/ops/me").status_code == 401                                         # the other one is out
    api.cookies.clear()
    api.cookies.set("ops", mine)
    assert api.get("/api/ops/me").status_code == 200


def test_sign_out_everywhere_ends_every_session(api, monkeypatch):
    monkeypatch.setattr(main, "_login_failures", {})
    login(api)
    other_browser = api.cookies.get("ops")
    assert api.post("/api/ops/me/logout-everywhere").status_code == 200
    assert api.get("/api/ops/me").status_code == 401
    api.cookies.clear()
    api.cookies.set("ops", other_browser)
    assert api.get("/api/ops/me").status_code == 401
    api.cookies.clear()
    assert api.post("/api/ops/login", json={"email": DESK["email"], "password": DESK["password"]}).status_code == 200
    assert api.get("/api/ops/me").status_code == 200


def test_an_older_database_gets_the_new_account_columns(tmp_path):
    import sqlite3
    from app.db import DB
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, pw TEXT NOT NULL, created_at TEXT NOT NULL, last_login TEXT)")
    old.execute("INSERT INTO users(name, email, pw, created_at) VALUES('A', 'a@desk.test', 'x', '2026-01-01')")
    old.commit(); old.close()
    row = DB(str(path)).one("SELECT sess, prev_login, pw_changed_at FROM users")
    assert row == {"sess": 0, "prev_login": None, "pw_changed_at": None}


def test_simulate_explains_a_missing_customer_pack(api, monkeypatch, tmp_path):
    monkeypatch.setattr(main.settings, "demo_mode", True)
    monkeypatch.setattr(main.app.state, "tenant", "t1")          # demo tools only show with a TMS account
    monkeypatch.setattr(main, "ROOT", tmp_path)                 # a server without evals/
    login(api)
    r = api.post("/api/ops/demo/simulate?count=2")
    assert r.status_code == 503 and "New demo NDR" in r.json()["detail"]


def test_the_image_ships_the_customer_pack():
    from pathlib import Path
    root = Path(main.__file__).resolve().parent.parent
    docker, ignore = (root / "Dockerfile").read_text(), (root / ".dockerignore").read_text().split()
    assert "COPY evals/sample_conversations.jsonl evals/sample_conversations.jsonl" in docker
    assert "!evals/sample_conversations.jsonl" in ignore and "evals" not in ignore
    assert (root / "evals" / "sample_conversations.jsonl").exists()
