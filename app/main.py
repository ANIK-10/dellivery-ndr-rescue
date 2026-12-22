import asyncio
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import random
import re
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import mailer, metrics, quiet
from .agent import Agent
from .config import ROOT, now_ist, settings
from .db import DB, iso
from .llm import LLM
from .nlu import SLOTS, allowed_days, desk_promises_money, slots_for
from .outbox import Outbox, WritePending, WriteRejected
from .pii import mask, setup_logging
from .tms import TMSClient, TMSError, TMSUnavailable
from .translate import LANGS, MAX_ITEMS, REPLY, Translator, message_lang
from .worker import Worker

setup_logging()
mimetypes.add_type("font/woff2", ".woff2")   # not known on Windows or in the slim Docker image
log = logging.getLogger("api")
STATIC = ROOT / "app" / "static"


class Registry:
    """One TMS client (and so one rate limiter) per API key."""

    def __init__(self, db: DB):
        self.db, self.clients = db, {}

    def add(self, api_key: str) -> str:
        tenant = hashlib.sha256(api_key.encode()).hexdigest()[:16]
        self.db.x("INSERT INTO tenants VALUES(?,?) ON CONFLICT DO NOTHING", tenant, api_key)
        return tenant

    def __call__(self, tenant: str) -> TMSClient:
        if tenant not in self.clients:
            self.clients[tenant] = TMSClient(self.db.one("SELECT api_key FROM tenants WHERE id=?", tenant)["api_key"])
        return self.clients[tenant]


async def _register_webhook() -> None:
    s = app.state
    try:
        await s.tms_for(s.tenant).request("POST", "/v1/webhooks", json={"url": f"{settings.public_url}/webhooks/tms"},
                                          idem_key=f"webhook-{hashlib.sha256(settings.public_url.encode()).hexdigest()[:16]}", background=True)
        s.db.set("webhook_url", settings.public_url)
    except (TMSError, TMSUnavailable) as e:
        log.warning("webhook not registered (polling still covers it): %s", e)


def _start() -> None:
    s = app.state
    quiet.window()          # a malformed QUIET_HOURS stops the start here, not at 21:00
    s.db = DB(settings.db_path, settings.db_url, settings.db_token)
    s.tms_for = Registry(s.db)
    s.tenant = s.tms_for.add(settings.tms_api_key) if settings.tms_api_key else None
    s.agent = Agent(s.db, Outbox(s.db), LLM(s.db), s.tms_for)
    s.worker = Worker(s.db, s.agent, s.tms_for, s.tenant)
    s.translator = Translator(s.db, s.agent.llm.client)
    s.jobs = set()
    if settings.serverless:
        # No process stays alive between requests: the tick endpoint does the worker's rounds and registers the webhook.
        log.info("serverless mode: storage=%s, background work runs in /api/cron/tick", "hosted libSQL" if s.db.remote else f"{settings.db_path} (temporary)")
        if not s.db.remote:
            log.warning("no hosted database (TURSO_DATABASE_URL): data is kept in %s and is lost whenever the host restarts", settings.db_path)
    else:
        s.worker.start()
        if s.tenant and settings.public_url and settings.poll_enabled:
            _spawn(app, _register_webhook())
    if settings.open_signup:
        log.warning("OPEN_SIGNUP is on: anyone who can open the desk can create an account and read customer chats")
    elif not settings.ops_password:
        log.warning("OPS_PASSWORD (the team access code) is not set: accounts can only be created on this computer")
    log.info("password reset emails: %s", mailer.describe() if mailer.ready() else "off (SMTP_HOST is not set), links go to this log")
    log.info("started: eval_hooks=%s poller=%s llm=%s quiet_hours=%s", settings.eval_hooks, bool(s.tenant and settings.poll_enabled), s.agent.llm.enabled, settings.quiet_hours or "off")


@asynccontextmanager
async def lifespan(app: FastAPI):
    _start()
    yield
    await app.state.worker.stop()
    for c in app.state.tms_for.clients.values():
        await c.close()


app = FastAPI(title="Dellivery NDR Rescue", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/fonts", StaticFiles(directory=STATIC / "fonts"), name="fonts")


def _spawn(app: FastAPI, coro) -> None:
    task = asyncio.create_task(coro)
    app.state.jobs.add(task)
    task.add_done_callback(app.state.jobs.discard)


async def _later(coro) -> None:
    """Work that may finish after the reply. A serverless host can freeze the process once the reply is sent,
    so there it finishes first."""
    if settings.serverless:
        await coro
    else:
        _spawn(app, coro)


_start_lock = asyncio.Lock()


@app.middleware("http")
async def started(request: Request, call_next):
    """Some serverless hosts never send the startup event; then the first request starts the app."""
    if not hasattr(app.state, "db"):
        async with _start_lock:
            if not hasattr(app.state, "db"):
                _start()
    return await call_next(request)


# People who open a broken link get a page, not JSON. The API, webhooks and health check keep JSON errors.
_ERROR_PAGE = (STATIC / "error.html").read_text(encoding="utf-8")
_LINK_GONE = ("This link isn't working", "The link may be incomplete or out of date. Open the latest message from Dellivery about your order and use the link there.",
              '<p class="alt" lang="hi">यह लिंक काम नहीं कर रहा। Dellivery के नए संदेश में दिया लिंक खोलें।</p>', "", "")


@app.exception_handler(StarletteHTTPException)
async def page_errors(request: Request, exc: StarletteHTTPException):
    path = request.url.path
    if request.method != "GET" or path.startswith(("/api/", "/webhooks/", "/healthz", "/fonts/")):
        return await http_exception_handler(request, exc)
    if path.startswith(("/chat/", "/call/")):
        title, body, alt, href, action = _LINK_GONE
        mark = "D"
    elif exc.status_code == 404:
        title, body, alt, href, action, mark = "Page not found", "There is nothing at this address. Check the link, or go to the desk.", "", "/ops", "Go to the NDR desk", "N"
    else:
        title, body, alt, href, action, mark = "Something went wrong", "Please try again in a moment.", "", "/ops", "Go to the NDR desk", "N"
    html = _ERROR_PAGE
    for k, v in {"title": title, "body": body, "alt": alt, "href": href, "action": action, "mark": mark, "code": f"Error {exc.status_code}"}.items():
        html = html.replace("{{" + k + "}}", v)
    return HTMLResponse(html, status_code=exc.status_code, headers=getattr(exc, "headers", None))


@app.middleware("http")
async def headers(request: Request, call_next):
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    path = request.url.path
    if path.startswith(("/chat/", "/call/")):
        # The desk console shows these two pages in a panel on the same site. No other site may frame them.
        r.headers["X-Frame-Options"] = "SAMEORIGIN"
        r.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
    else:
        r.headers["X-Frame-Options"] = "DENY"
        r.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    r.headers["Referrer-Policy"] = "no-referrer"
    # Fonts never change under the same name, so browsers may keep them. Everything else holds live data.
    r.headers["Cache-Control"] = "public, max-age=31536000, immutable" if request.url.path.startswith("/fonts/") else "no-store"
    return r


# ---------------------------------------------------------------- background rounds
async def _round() -> dict:
    s = app.state
    if not settings.serverless:
        return {"ran": False, "why": "the always-on worker does this"}
    if s.tenant and settings.public_url and settings.poll_enabled and s.db.get("webhook_url") != settings.public_url:
        await _register_webhook()
    return await s.worker.round()


@app.api_route("/api/cron/tick", methods=["GET", "POST"])
async def cron_tick(request: Request):
    """For schedulers (Vercel Cron, the GitHub Action). They send Authorization: Bearer <CRON_SECRET>."""
    sent = request.headers.get("authorization", "")
    if not settings.cron_secret or not hmac.compare_digest(sent.encode(), f"Bearer {settings.cron_secret}".encode()):
        raise HTTPException(401, "Not allowed")
    return await _round()


@app.get("/healthz")
async def healthz():
    db = app.state.db
    return {"ok": True, "eval_hooks": settings.eval_hooks, "llm": app.state.agent.llm.enabled, "last_poll": db.get("last_poll") or None,
            "quiet_hours": quiet.status(now_ist()), "storage": "hosted" if db.remote else ("temporary" if settings.serverless else "file"),
            "last_tick": db.get("last_tick") or None}


# ---------------------------------------------------------------- evaluation hooks
class EvalStart(BaseModel):
    awb: str = Field(min_length=1, max_length=64, pattern=r"^[\w-]+$")
    tms_api_key: str = Field(min_length=1, max_length=200)


class TextIn(BaseModel):
    text: str = Field(max_length=4000)


def eval_only():
    if not settings.eval_hooks:
        raise HTTPException(404)


@app.post("/api/eval/conversations", dependencies=[Depends(eval_only)])
async def eval_start(body: EvalStart):
    tenant = app.state.tms_for.add(body.tms_api_key)
    try:
        res = await app.state.agent.start(tenant, body.awb, "eval")
    except TMSUnavailable:
        raise HTTPException(503, "The TMS is not answering, try again")
    except TMSError as e:
        raise HTTPException(401 if e.status == 401 else 404 if e.status == 404 else 502, f"TMS: {e.code}")
    if not res:
        raise HTTPException(404, "No NDR for this AWB")
    conv, texts = res
    return {"conversation_id": conv["id"], "messages": [{"text": t} for t in texts]}


@app.post("/api/eval/conversations/{cid}/messages", dependencies=[Depends(eval_only)])
async def eval_message(cid: str, body: TextIn):
    texts = await app.state.agent.receive(cid, body.text)
    if texts is None:
        raise HTTPException(404, "No such conversation")
    return {"messages": [{"text": t} for t in texts]}


# ---------------------------------------------------------------- customer channel (WhatsApp-style web chat, voice call)
def chat_conv(token: str) -> dict:
    conv = app.state.db.by_token(token)
    if not conv:
        raise HTTPException(404)
    return conv


@app.get("/chat/{token}")
async def chat_page(token: str):
    chat_conv(token)
    return FileResponse(STATIC / "chat.html")


@app.get("/call/{token}")
async def call_page(token: str):
    chat_conv(token)
    return FileResponse(STATIC / "call.html")


@app.get("/api/chat/{token}")
async def chat_read(token: str, after: int = Query(0, ge=0, le=2**62)):
    c = chat_conv(token)
    done = (c.get("state") or {}).get("done") or {}
    # Only what the first message already tells the customer, plus what was agreed in this chat. No address or phone.
    order = {"awb": c["awb"], "item": c["item"], "cod": c["cod_amount"], "paid": bool(done.get("prepaid")), "booked": done.get("reattempt"),
             "returning": bool(done.get("rto")), "address": bool(done.get("address"))}
    return {"brand": c["brand"], "lang": c["lang"], "opted_out": c["status"] == "opted_out", "order": order, "call": bool(c["call_requested_at"]) and c["status"] not in ("opted_out", "resolved", "closed"),
            "messages": [m for m in app.state.db.messages(c["id"], after)]}


_chat_sent: dict[str, list[float]] = {}
CHAT_PER_MINUTE = 20


@app.post("/api/chat/{token}")
async def chat_send(token: str, body: TextIn):
    c = chat_conv(token)
    now = time.time()
    recent = _chat_sent[token] = [t for t in _chat_sent.get(token, []) if now - t < 60]
    if len(recent) >= CHAT_PER_MINUTE:
        raise HTTPException(429, "Too many messages. Please wait a minute.")
    recent.append(now)
    texts = await app.state.agent.receive(c["id"], body.text)
    return {"messages": [{"text": t} for t in texts or []], "lang": app.state.db.conversation(c["id"])["lang"]}


# ---------------------------------------------------------------- TMS webhook
@app.post("/webhooks/tms")
async def tms_webhook(request: Request):
    """The webhook is unsigned, so its body is only a hint: we take the AWB and read the NDR from the TMS ourselves."""
    raw = await request.body()
    if len(raw) > 50_000 or not app.state.tenant:
        raise HTTPException(400)
    m = re.search(rb'"awb"\s*:\s*"([\w-]{4,64})"', raw)
    if m and len(app.state.jobs) < 50:
        awb = m.group(1).decode()

        async def intake():
            try:
                ndr = await app.state.tms_for(app.state.tenant).request("GET", "/v1/ndr", params={"awb": awb}, background=True)
                for n in ndr["data"]:
                    if n["awb"] == awb:
                        app.state.worker.enqueue(app.state.tenant, n)
                await app.state.worker.contact(5)
            except (TMSError, TMSUnavailable) as e:
                log.warning("webhook intake failed, polling will pick it up: %s", e)
        await _later(intake())
    return {"ok": True}


# ---------------------------------------------------------------- ops console
# Every desk member has an account. Anyone who knows the team access code (OPS_PASSWORD) can create one;
# after that each person signs in with their own email and password, and desk actions carry their name.
SESSION_HOURS = 12
_LOCAL = {"127.0.0.1", "localhost", "::1", "[::1]"}
_login_failures: dict[str, list[float]] = {}
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    return f"scrypt${salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32).hex()}"


def _check(password: str, stored: str) -> bool:
    try:
        return hmac.compare_digest(_hash(password, bytes.fromhex(stored.split("$")[1])), stored)
    except (ValueError, IndexError):
        return False


_NOBODY = _hash(os.urandom(8).hex())      # checked against when the email is unknown, so both cases take as long


def _sign(uid: int, exp: int, pw: str, sess: int) -> str:
    """The password hash and the session counter are part of what is signed, so a new password or
    "sign out everywhere" ends every older session."""
    msg = f"{uid}.{exp}"
    return f"{msg}.{hmac.new(settings.session_secret.encode(), f'{msg}.{pw}.{sess}'.encode(), hashlib.sha256).hexdigest()}"


def ops_only(request: Request) -> dict:
    parts = request.cookies.get("ops", "").split(".")
    if len(parts) != 3 or not parts[0].isdigit() or not parts[1].isdigit() or int(parts[1]) < time.time():
        raise HTTPException(401, "Please sign in")
    user = app.state.db.one("SELECT id, name, email, pw, sess FROM users WHERE id=?", int(parts[0]))
    if not user or not hmac.compare_digest(".".join(parts), _sign(user["id"], int(parts[1]), user["pw"], user["sess"])):
        raise HTTPException(401, "Please sign in")
    return {"id": user["id"], "name": user["name"], "email": user["email"], "exp": int(parts[1])}


def _throttle(request: Request) -> tuple[list[float], float]:
    now, who = time.time(), request.client.host if request.client else "?"
    fails = _login_failures[who] = [t for t in _login_failures.get(who, []) if now - t < 300]
    if len(fails) >= 20:
        raise HTTPException(429, "Too many attempts. Wait 5 minutes and try again.")
    return fails, now


def _start_session(request: Request, response: Response, user: dict, signing_in: bool = True) -> dict:
    _login_failures.pop(request.client.host if request.client else "?", None)
    db = app.state.db
    if signing_in:
        db.x("UPDATE users SET prev_login=last_login, last_login=? WHERE id=?", iso(), user["id"])
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    row = db.one("SELECT pw, sess FROM users WHERE id=?", user["id"])
    response.set_cookie("ops", _sign(user["id"], int(time.time() + SESSION_HOURS * 3600), row["pw"], row["sess"]), httponly=True, samesite="strict", secure=secure,
                        max_age=SESSION_HOURS * 3600)
    return {"name": user["name"], "email": user["email"]}


def _from_this_computer(request: Request) -> bool:
    """True only for a browser on the server's own machine: loopback client, loopback address, and no proxy in between."""
    client = request.client.host if request.client else ""
    return (client in ("127.0.0.1", "::1") and request.url.hostname in _LOCAL
            and not any(h in request.headers for h in ("x-forwarded-for", "forwarded", "x-real-ip")))


def _code_needed(request: Request) -> bool:
    return not (settings.open_signup or _from_this_computer(request))


@app.get("/api/ops/signup-info")
async def signup_info(request: Request):
    return {"code_needed": _code_needed(request)}


class Login(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class Signup(Login):
    name: str = Field(max_length=80)
    code: str = Field("", max_length=200)


@app.post("/api/ops/signup")
async def signup(body: Signup, request: Request, response: Response):
    fails, now = _throttle(request)
    if _code_needed(request):
        if not settings.ops_password:
            raise HTTPException(403, "Sign-up is closed: the server has no team access code set.")
        if not hmac.compare_digest(body.code.encode(), settings.ops_password.encode()):
            fails.append(now)
            raise HTTPException(403, "That team access code is not right. Ask your team lead for it.")
    name, email = " ".join(body.name.split()), body.email.strip().lower()
    if not name:
        raise HTTPException(422, "Enter your name.")
    if not _EMAIL.match(email):
        raise HTTPException(422, "Enter a valid email address.")
    if len(body.password) < 8:
        raise HTTPException(422, "Use a password of at least 8 characters.")
    db = app.state.db
    with db.lock:
        if db.one("SELECT 1 FROM users WHERE email=?", email):
            raise HTTPException(409, "There is already an account with this email. Sign in instead.")
        db.x("INSERT INTO users(name, email, pw, created_at) VALUES(?,?,?,?)", name, email, _hash(body.password), iso())
        user = db.one("SELECT id, name, email FROM users WHERE email=?", email)
    log.info("desk account created: user %s", user["id"])
    return _start_session(request, response, user)


@app.post("/api/ops/login")
async def login(body: Login, request: Request, response: Response):
    fails, now = _throttle(request)
    user = app.state.db.one("SELECT id, name, email, pw FROM users WHERE email=?", body.email.strip().lower())
    if not _check(body.password, user["pw"] if user else _NOBODY) or not user:
        fails.append(now)
        raise HTTPException(401, "Wrong email or password")
    return _start_session(request, response, user)


RESET_MINUTES = 30


def _reset_key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()        # only the hash is stored, so a copy of the database holds no working link


def _link_base(request: Request) -> str | None:
    """Where reset links point. Never taken from a Host header someone else could set, or a link could lead to their site."""
    if settings.public_url:
        return settings.public_url
    return str(request.base_url).rstrip("/") if request.url.hostname in _LOCAL else None


def _send_reset(user: dict, link: str, email: bool) -> None:
    if email:
        try:
            mailer.send(user["email"], *mailer.reset_email(user["name"], link, RESET_MINUTES))
            log.info("password reset email sent to desk user %s", user["id"])
            return
        except mailer.MailError as e:
            log.error("password reset email to desk user %s not sent: %s", user["id"], e)
    log.warning("PASSWORD RESET for desk user %s (%s), valid %s min: %s", user["id"], user["name"], RESET_MINUTES, link)


class Forgot(BaseModel):
    email: str = Field(max_length=200)


class Reset(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field("", max_length=200)


@app.post("/api/ops/forgot")
async def forgot(body: Forgot, request: Request):
    fails, now = _throttle(request)
    fails.append(now)                       # every request counts, so nobody can flood an inbox or the log
    db = app.state.db
    user = db.one("SELECT id, name, email FROM users WHERE email=?", body.email.strip().lower())
    emailed = mailer.ready() and _link_base(request) is not None
    if user:
        token = secrets.token_urlsafe(32)
        with db.lock:
            db.x("DELETE FROM password_resets WHERE user_id=? OR expires_at<?", user["id"], now)   # only the newest link works
            db.x("INSERT INTO password_resets(token, user_id, expires_at) VALUES(?,?,?)", _reset_key(token), user["id"], now + RESET_MINUTES * 60)
        base = _link_base(request)
        link = f"{base or str(request.base_url).rstrip('/')}/ops#reset={token}"
        if settings.serverless:
            await asyncio.to_thread(_send_reset, user, link, emailed)
        else:
            asyncio.get_running_loop().run_in_executor(None, _send_reset, user, link, emailed)
    elif settings.serverless and emailed:
        await asyncio.sleep(random.uniform(0.8, 1.6))      # about as long as sending would take, so timing does not tell
    # The same answer whether or not the email has an account.
    return {"minutes": RESET_MINUTES, "emailed": emailed}


def _reset_user(token: str) -> dict:
    row = app.state.db.one("SELECT u.id, u.name, u.email FROM password_resets r JOIN users u ON u.id=r.user_id WHERE r.token=? AND r.expires_at>?",
                           _reset_key(token), time.time())
    if not row:
        raise HTTPException(400, "This reset link has expired or was already used. Ask for a new one.")
    return row


@app.post("/api/ops/reset/check")
async def reset_check(body: Reset, request: Request):
    _throttle(request)
    user = _reset_user(body.token)
    return {"name": user["name"], "email": user["email"]}


@app.post("/api/ops/reset")
async def reset(body: Reset, request: Request, response: Response):
    fails, now = _throttle(request)
    if len(body.password) < 8:
        raise HTTPException(422, "Use a password of at least 8 characters.")
    db = app.state.db
    with db.lock:
        try:
            user = _reset_user(body.token)
        except HTTPException:
            fails.append(now)
            raise
        db.x("UPDATE users SET pw=?, pw_changed_at=? WHERE id=?", _hash(body.password), iso(), user["id"])
        db.x("DELETE FROM password_resets WHERE user_id=?", user["id"])
    log.info("desk user %s reset their password", user["id"])
    return _start_session(request, response, user)


def _account(user: dict) -> dict:
    row = app.state.db.one("SELECT name, email, created_at, prev_login, pw_changed_at FROM users WHERE id=?", user["id"])
    ends = datetime.fromtimestamp(user["exp"], timezone.utc).isoformat() if user.get("exp") else None
    return {**row, "session_ends": ends}


@app.get("/api/ops/me")
async def me(user: dict = Depends(ops_only)):
    return _account(user)


def _confirm_password(request: Request, user: dict, password: str) -> None:
    fails, now = _throttle(request)
    stored = app.state.db.one("SELECT pw FROM users WHERE id=?", user["id"])["pw"]
    if not password or not _check(password, stored):
        fails.append(now)
        raise HTTPException(403, "Your current password is not right.")       # not 401: the session itself is fine


class Profile(BaseModel):
    name: str = Field(max_length=80)
    email: str = Field(max_length=200)
    password: str = Field("", max_length=200)


@app.post("/api/ops/me/profile")
async def update_profile(body: Profile, request: Request, user: dict = Depends(ops_only)):
    name, email = " ".join(body.name.split()), body.email.strip().lower()
    if not name:
        raise HTTPException(422, "Enter your name.")
    if not _EMAIL.match(email):
        raise HTTPException(422, "Enter a valid email address.")
    db = app.state.db
    if email != user["email"]:
        _confirm_password(request, user, body.password)          # an open laptop alone is not enough to take over the account
    with db.lock:
        if email != user["email"] and db.one("SELECT 1 FROM users WHERE email=? AND id<>?", email, user["id"]):
            raise HTTPException(409, "Another account already uses this email.")
        db.x("UPDATE users SET name=?, email=? WHERE id=?", name, email, user["id"])
    log.info("desk user %s updated their profile", user["id"])
    return _account(user)


class NewPassword(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


@app.post("/api/ops/me/password")
async def change_password(body: NewPassword, request: Request, response: Response, user: dict = Depends(ops_only)):
    _confirm_password(request, user, body.current)
    if len(body.new) < 8:
        raise HTTPException(422, "Use a new password of at least 8 characters.")
    if body.new == body.current:
        raise HTTPException(422, "Choose a password different from the current one.")
    db = app.state.db
    db.x("UPDATE users SET pw=?, pw_changed_at=? WHERE id=?", _hash(body.new), iso(), user["id"])
    db.x("DELETE FROM password_resets WHERE user_id=?", user["id"])
    log.info("desk user %s changed their password", user["id"])
    _start_session(request, response, user, signing_in=False)      # this browser stays signed in; every other session ends
    return _account({**user, "exp": int(time.time() + SESSION_HOURS * 3600)})


@app.post("/api/ops/me/logout-everywhere")
async def logout_everywhere(response: Response, user: dict = Depends(ops_only)):
    app.state.db.x("UPDATE users SET sess=sess+1 WHERE id=?", user["id"])
    response.delete_cookie("ops")
    log.info("desk user %s signed out everywhere", user["id"])
    return {"ok": True}


@app.post("/api/ops/tick")
async def desk_tick(user: dict = Depends(ops_only)):
    """The open desk page calls this every minute, so reminders and retries keep moving while the team works."""
    return await _round()


@app.post("/api/ops/logout")
async def logout(response: Response):
    response.delete_cookie("ops", httponly=True, samesite="strict")
    return {"ok": True}


@app.get("/")
async def root():
    return RedirectResponse("/ops")


@app.get("/ops")
async def ops_page():
    return FileResponse(STATIC / "ops.html")


ops = [Depends(ops_only)]


@app.get("/api/ops/conversations", dependencies=ops)
async def ops_list(status: str = "", reason: str = "", brand: str = "", lang: str = "", outcome: str = "", source: str = "", q: str = "", limit: int = 100, offset: int = 0):
    where, args = ["1=1"], []
    for col, v in (("status", status), ("reason", reason), ("brand", brand), ("lang", lang), ("outcome", outcome), ("source", source)):
        if v == "open" and col == "status":
            where.append("status IN ('waiting','confirming')")
        elif v == "takeover" and col == "status":
            where.append("takeover=1")
        elif v:
            where.append(f"{col}=?")
            args.append(v)
    q = q.strip()
    if q:
        where.append("(awb LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\')")
        like = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        args += [f"%{like}%"] * 2
    w = " AND ".join(where)
    db = app.state.db
    live = source in ("", "live")
    rows, total, brands, queued = db.batch(        # one round trip to the database
        (f"""SELECT id,awb,name,phone_masked,brand,reason,city,lang,status,outcome,takeover,needs_ops,source,contacted_at,updated_at,reminded_at,
        (SELECT text FROM messages WHERE conv=conversations.id ORDER BY id DESC LIMIT 1) last_text,
        (SELECT sender FROM messages WHERE conv=conversations.id ORDER BY id DESC LIMIT 1) last_sender
        FROM conversations WHERE {w} ORDER BY (status='ops') DESC, updated_at DESC LIMIT ? OFFSET ?""", *args, max(1, min(limit, 200)), max(offset, 0)),
        (f"SELECT COUNT(*) n FROM conversations WHERE {w}", *args),
        ("SELECT DISTINCT brand FROM conversations ORDER BY brand",),
        ("SELECT COUNT(*) n FROM ndr_queue WHERE state='new'",))
    return {"total": total[0]["n"], "rows": rows, "brands": [r["brand"] for r in brands], "queued": queued[0]["n"] if live else 0}


def ops_conv(cid: str) -> dict:
    c = app.state.db.conversation(cid)
    if not c:
        raise HTTPException(404)
    return c


@app.get("/api/ops/conversations/{cid}", dependencies=ops)
async def ops_detail(cid: str):
    db, now = app.state.db, now_ist()
    conv, history, msgs, timeline, writes = db.batch(       # one round trip to the database
        ("SELECT * FROM conversations WHERE id=?", cid),
        ("""SELECT h.id,h.created_at,h.status,h.outcome,h.source FROM conversations h JOIN conversations c ON c.id=?
            WHERE h.tenant=c.tenant AND h.awb=c.awb AND h.id<>c.id ORDER BY h.created_at DESC LIMIT 10""", cid),
        ("SELECT id,at,sender,text FROM messages WHERE conv=? AND id>? ORDER BY id", cid, 0),
        ("SELECT at,kind,detail FROM events WHERE conv=? ORDER BY id", cid),
        ("SELECT action,status,attempts,error,created_at,done_at,idem_key FROM outbox WHERE conv=? ORDER BY created_at", cid))
    if not conv:
        raise HTTPException(404)
    c = db._hydrate(conv[0])
    c["booked"] = c.pop("state").get("done") or {}
    c.pop("tenant")
    return {"conversation": c, "messages": [{**m, "lang": message_lang(m["text"])} for m in msgs], "timeline": timeline, "history": history,
            "writes": writes,
            "slots": [{"date": d.isoformat(), "label": d.strftime("%a %d %b"), "slots": slots_for(d, now)} for d in allowed_days(now)]}


@app.get("/api/ops/conversations/{cid}/tms", dependencies=ops)
async def ops_tms(cid: str):
    """The courier side of the story, straight from the TMS."""
    c = ops_conv(cid)
    try:
        s = await app.state.tms_for(c["tenant"]).shipment(c["awb"], deadline_s=20)
    except (TMSError, TMSUnavailable):
        raise HTTPException(503, "The TMS is busy or not answering (it allows 30 calls a minute). Try again in a minute.")
    return {k: s.get(k) for k in ("status", "payment_mode", "next_attempt", "opted_out", "timeline")}


@app.post("/api/ops/conversations/{cid}/takeover", dependencies=ops)
async def takeover(cid: str, on: bool = True, user: dict = Depends(ops_only)):
    async with app.state.agent.locks[cid]:
        c = ops_conv(cid)
        if c["status"] == "opted_out":
            raise HTTPException(409, "The customer opted out. Nobody can message them.")
        c["takeover"] = int(on)
        if on:
            c["status"], c["needs_ops"] = "ops", "taken over by the desk"
        elif c["status"] == "ops":
            c["status"], c["needs_ops"] = ("resolved" if c["resolved_at"] else "waiting"), None
        app.state.db.save(c, "takeover", "status", "needs_ops")
        app.state.db.event(c, "DESK_TOOK_OVER" if on else "RETURNED_TO_AGENT", f"by {user['name']}")
    return {"ok": True}


class OpsMessage(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    original: str | None = Field(None, max_length=2000)    # what the desk wrote, when it sends a translation
    lang: str | None = Field(None, max_length=10)


@app.post("/api/ops/conversations/{cid}/messages", dependencies=ops)
async def ops_message(cid: str, body: OpsMessage):
    async with app.state.agent.locks[cid]:
        c = ops_conv(cid)
        if c["status"] == "opted_out":
            raise HTTPException(409, "The customer opted out. Nobody can message them.")
        if not c["takeover"]:
            raise HTTPException(409, "Take over the conversation first")
        if not body.text.strip():
            raise HTTPException(422, "Write a message first")
        if body.lang is not None and body.lang not in REPLY:
            raise HTTPException(422, "Unknown reply language")
        if desk_promises_money(body.text) or (body.original and desk_promises_money(body.original)):
            app.state.db.event(c, "DESK_MESSAGE_BLOCKED", "mentioned a discount, refund or free delivery")
            raise HTTPException(422, "Not sent. Nobody may promise a discount, refund or free delivery. Please reword it.")
        app.state.db.add_message(cid, "ops", body.text.strip())
        if body.original:
            known = [c.get("name") or "", *(str(v) for v in c["address"].values() if v)]
            app.state.db.event(c, "DESK_REPLY_TRANSLATED", f"into {REPLY.get(body.lang or '', 'another language').split(' (')[0]}. The desk wrote: {mask(body.original, known)[:300]}")
        c["last_agent_at"] = iso()
        app.state.db.save(c, "last_agent_at")
    return {"ok": True}


class OpsAction(BaseModel):
    action: str = Field(pattern="^(reattempt|rto)$")
    date: str | None = None
    slot: str | None = None
    replace: bool = False      # the desk confirmed it wants to undo a return, or move a booking


@app.post("/api/ops/conversations/{cid}/action", dependencies=ops)
async def ops_action(cid: str, body: OpsAction):
    c = ops_conv(cid)
    if not c["takeover"]:
        raise HTTPException(409, "Take over the conversation first")
    done = (c.get("state") or {}).get("done") or {}
    if body.action == "rto" and done.get("rto"):
        raise HTTPException(409, "The return to the seller is already confirmed.")
    if body.action == "reattempt" and not body.replace:
        if done.get("rto"):
            raise HTTPException(409, "The return to the seller is already confirmed. Confirm that you want to cancel it and book a re-attempt.")
        b = done.get("reattempt")
        if b and (b["date"], b["slot"]) != (body.date, body.slot):       # the same slot again is a harmless repeat
            raise HTTPException(409, f"A re-attempt is already booked for {b['date']}, {b['slot']}. Confirm that you want to change it.")
    if body.action == "rto":
        payload = {"reason": "Return confirmed by the NDR desk"}
    else:
        ok = {d.isoformat(): slots_for(d, now_ist()) for d in allowed_days(now_ist())}
        if body.slot not in SLOTS or body.slot not in ok.get(body.date or "", []):
            raise HTTPException(422, "Pick a day within 3 days (no Sundays) and a slot that is still open")
        payload = {"date": body.date, "slot": body.slot, "note": "Booked by the NDR desk"}
    try:
        return {"text": await app.state.agent.desk_write(cid, body.action, payload)}
    except WriteRejected as e:
        if e.code == "OPTED_OUT":
            raise HTTPException(409, "The TMS still has this customer's opt-out and cannot undo it, so it refuses changes. Arrange the delivery with the courier team.")
        raise HTTPException(409, f"The TMS rejected it: {e.code}")
    except WritePending:
        raise HTTPException(503, "The TMS is not answering. It is queued and will be retried once, safely. Do not book it again.")


class TranslateIn(BaseModel):
    target: str = Field(pattern="^(" + "|".join(LANGS) + ")$")
    ids: list[int] = Field(min_length=1, max_length=MAX_ITEMS)


@app.post("/api/ops/conversations/{cid}/translate", dependencies=ops)
async def translate(cid: str, body: TranslateIn):
    """For the desk to read. The customer never sees a translation."""
    c, wanted = ops_conv(cid), set(body.ids)
    msgs = [m for m in app.state.db.messages(cid) if m["id"] in wanted]
    return {"engine": app.state.translator.engine, "items": await app.state.translator.run(c, msgs, body.target)}


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    target: str = Field(pattern="^(" + "|".join(REPLY) + ")$")
    source: str = Field("en", pattern="^(" + "|".join(LANGS) + ")$")


@app.post("/api/ops/conversations/{cid}/reply-translation", dependencies=ops)
async def reply_translation(cid: str, body: ReplyIn):
    """Translates the desk's draft for it to check. Nothing is sent here: the desk sends the text itself."""
    c = ops_conv(cid)
    if app.state.translator.engine != "claude":
        raise HTTPException(409, "No AI translator on the server. Set ANTHROPIC_API_KEY, or use Chrome to translate on this computer.")
    r = await app.state.translator.reply(c, body.text, body.target, body.source)
    if not r:
        raise HTTPException(502, "Could not translate that. Try again.")
    return r


@app.post("/api/ops/conversations/{cid}/call", dependencies=ops)
async def request_call(cid: str, user: dict = Depends(ops_only)):
    """Voice call for customers who do not reply. Started by a person, so it never becomes a second automatic nudge."""
    c = ops_conv(cid)
    if c["status"] == "opted_out":
        raise HTTPException(409, "The customer opted out. Nobody can contact them.")
    if end := quiet.ends_at(now_ist()):
        raise HTTPException(409, f"Quiet hours ({quiet.label()}). Calls can be placed from {end:%H:%M}.")
    c["call_requested_at"] = iso()
    app.state.db.save(c, "call_requested_at")
    app.state.db.event(c, "VOICE_CALL_PLACED", f"started by {user['name']}")
    return {"url": f"/call/{c['token']}"}


@app.get("/api/ops/metrics", dependencies=ops)
async def ops_metrics(source: str = ""):
    m = metrics.compute(app.state.db, source or None)
    m["tms"] = {k: sum(c.stats[k] for c in app.state.tms_for.clients.values()) for k in ("requests", "retries", "rate_limited", "server_errors", "network_errors", "replays")}
    m["flags"] = {"demo": settings.demo_mode, "llm": app.state.agent.llm.enabled, "poller": bool(app.state.tenant and settings.poll_enabled), "last_poll": m.pop("last_poll") or None,
                  "quiet": quiet.status(now_ist()), "translate": app.state.translator.engine}
    return m


# ---------------------------------------------------------------- demo tools (DEMO_MODE only, always labelled as simulated)
class DemoNdr(BaseModel):
    reason_code: str = Field("CUSTOMER_NOT_REACHABLE", pattern="^(CUSTOMER_NOT_REACHABLE|ADDRESS_ISSUE|FUTURE_DELIVERY_REQUESTED|CUSTOMER_REFUSED|COD_NOT_READY)$")
    language: str = Field("en", pattern="^(en|hi|ta)$")


def demo_only():
    if not settings.demo_mode or not app.state.tenant:
        raise HTTPException(404)


DEMO_NAMES = [f"{n} Demo" for n in ("Asha", "Ravi", "Meena", "Arjun", "Kavitha", "Rohit", "Sarah", "Imran", "Lakshmi", "Vikram", "Fatima", "Priya", "Sunil", "Divya")]


async def _new_demo_ndr(reason: str, lang: str) -> tuple[dict, list[str]]:
    tms = app.state.tms_for(app.state.tenant)
    ndr = await tms.request("POST", "/v1/sandbox/ndr", json={"reason_code": reason, "language": lang, "customer_name": random.choice(DEMO_NAMES)},
                            idem_key=f"demo-{uuid.uuid4().hex}")
    return await app.state.agent.start(app.state.tenant, ndr["awb"], "demo", ndr)


@app.post("/api/ops/demo/ndr", dependencies=[*ops, Depends(demo_only)])
async def demo_ndr(body: DemoNdr):
    try:
        conv, _ = await _new_demo_ndr(body.reason_code, body.language)
    except (TMSError, TMSUnavailable):
        raise HTTPException(503, "The TMS is busy or not answering (it allows 30 calls a minute). Try again in a minute.")
    return {"id": conv["id"], "chat": f"/chat/{conv['token']}"}


@app.post("/api/ops/demo/simulate", dependencies=[*ops, Depends(demo_only)])
async def demo_simulate(count: int = 10):
    """Plays customers from the pilot pack against the live sandbox so the console has traffic to look at."""
    pack = ROOT / "evals" / "sample_conversations.jsonl"
    if not pack.exists():
        raise HTTPException(503, "Simulate needs evals/sample_conversations.jsonl, which is not on this server. Use New demo NDR instead.")
    lines = pack.read_text(encoding="utf-8").splitlines()
    # On a serverless host the customers play before the reply, so fewer of them fit in one request.
    picks = random.sample([json.loads(line) for line in lines], min(max(count, 1), 4 if settings.serverless else 20))

    async def run():
        for p in picks:
            try:
                conv, _ = await _new_demo_ndr(p["reason_code"], p["language"] if p["language"] in ("en", "hi", "ta") else "en")
                for turn in p["customer_turns"]:
                    await app.state.agent.receive(conv["id"], turn)
            except (TMSError, TMSUnavailable) as e:
                log.warning("simulated customer skipped: %s", e)
    await _later(run())
    return {"started": len(picks)}
