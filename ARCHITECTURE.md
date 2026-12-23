# Architecture

This is the map for a developer joining the project. It explains how the parts fit together and why some of them are built the way they are. For what the product does and how to run it, start with [README.md](README.md). For what we learned about the TMS sandbox, see [docs/discovery.md](docs/discovery.md).

## The problem in one paragraph

A courier tries to deliver a parcel and fails: nobody was home, the address was wrong, the cash for a COD order was not ready. The TMS (the courier's shipment system) records this as an NDR, a non-delivery report. If nobody acts, the parcel goes back to the seller (RTO), which costs money. This app contacts the customer in their own language (English, Hindi, Hinglish or Tamil) and agrees a fix with them: a new delivery day and slot, a corrected address, prepaying, or a return. It then writes that fix back to the TMS. When the agent cannot handle a chat, a person on the ops desk takes over.

## The big picture

```
                      ┌─────────────── TMS (courier system) ───────────────┐
                      │  GET /v1/ndr (poll)    POST writes (idempotency key) │
                      └──────▲──────────┬───────────────────────▲────────────┘
                 webhook hint │          │ new NDRs              │ re-attempt / address / RTO / opt-out
                              │          ▼                       │
  ┌──────────────┐     ┌──────┴──────────────┐   draft → read-back → "yes"   ┌──────────┐
  │ customer     │◄───►│ agent.py            │──────────────────────────────►│ outbox   │
  │ chat / call  │     │ state machine       │                               │ .py      │
  │ (web pages)  │     │  nlu.py  rules      │                               └────┬─────┘
  └──────────────┘     │  llm.py  optional   │                                    │ retries
                       │  templates.py text  │◄──── worker.py: poll, first contact,│ until a
                       └──────┬──────────────┘      reminder, hand-off, retries ───┘ definite answer
                              │ everything is stored
                              ▼
                       ┌─────────────────────┐        ┌─────────────────────────┐
                       │ db.py               │◄──────►│ ops desk (ops.html)     │
                       │ SQLite file, or     │        │ list, chat, take over,  │
                       │ Turso over HTTPS    │        │ translate, metrics      │
                       └─────────────────────┘        └─────────────────────────┘
```

It is one Python process: [FastAPI](https://fastapi.tiangolo.com/) plus three static HTML pages, with no front-end build step. All state lives in one database.

## Where things are

```
app/
  main.py        HTTP layer: every route, sign-in, start-up, middleware, the serverless tick
  agent.py       the conversation state machine (the heart of the app)
  nlu.py         understanding customer messages: language, day, slot, yes/no, STOP, address, mood
  templates.py   every sentence the agent can send, in every language
  address.py     address extraction (never leaves our server)
  llm.py         optional Claude step that classifies unclear messages; never writes to customers
  outbox.py      TMS writes: stored with a key before sending, retried, checked against the TMS
  tms.py         TMS client: rate limiter, retries with backoff, pagination, idempotency keys
  worker.py      background jobs: polling, first contact, reminder, hand-off, finishing writes
  db.py          the store: schema, SQLite and hosted (Turso) back ends, small helpers
  translate.py   translation for the desk to read (Claude on the server, or Chrome in the browser)
  metrics.py     pilot numbers: contacted, replied, rescued, cost per rescue
  quiet.py       quiet hours (IST): what may and may not go out at night
  pii.py         masking phones, emails and keys in logs, prompts and the timeline
  mailer.py      SMTP for password-reset emails
  config.py      every setting, read from the environment
  static/        ops.html (desk), chat.html (customer), call.html (voice call), error.html, fonts/
config/brands.json   per-brand tone, languages and which actions the agent may take
evals/               replays recorded conversations against a fake TMS that fails on purpose
tests/               pytest suite; tests/fake_libsql.py stands in for Turso
scripts/live_check.py  acceptance run against a deployment and the real TMS sandbox
```

## Life of an NDR

Follow one parcel through the code.

1. **It arrives.** [worker.py](app/worker.py) `poll()` pages through `GET /v1/ndr` and puts each new NDR in the `ndr_queue` table. The TMS webhook ([main.py](app/main.py) `/webhooks/tms`) is unsigned and drops events, so it is only a hint: we take the shipment number (AWB) from its body and read the NDR from the TMS ourselves. Polling is the source of truth.
2. **First contact.** `Worker.contact()` takes queued NDRs, except during quiet hours, and calls `Agent.start()`. That creates a row in `conversations` with a random `token`, chooses the language from the brand's settings and the city, and sends the opening template. The customer's link is `/chat/{token}`. The token is the only thing that identifies them.
3. **The customer writes.** `chat.html` polls `GET /api/chat/{token}` every 2.5 s and posts replies to the same address. `Agent.receive()` takes the conversation's lock and runs `nlu.analyze()` on the text. That returns an `Understanding`: the language, any day or slot, yes or no, STOP or START, address parts, abuse, frustration and so on. If the rules cannot place the message and an API key is set, `llm.py` labels it, after `pii.py` has masked it.
4. **The draft.** The agent keeps one draft of what the customer wants in `conversations.state` (JSON: `draft, asked, unclear, bad_pins, done`). Each message updates the draft. When it is complete, the agent reads it back ("Delivery tomorrow, Wed 23 Dec, evening 4–8 pm. Is that right?") and sets the status to `confirming`.
5. **Only an explicit yes writes.** A yes to the read-back calls `Outbox.write()`. The intent and a fresh idempotency key are stored in the `outbox` table first, then sent ([outbox.py](app/outbox.py)). The TMS answer is compared with what we asked for, see [Writes cannot double-book](#writes-cannot-double-book) below. On success the conversation becomes `resolved` with an outcome such as `reattempt`.
6. **Silence.** `Worker.tick()` sends one reminder after `REMINDER_AFTER_MIN` (held during quiet hours). After `HANDOFF_AFTER_MIN` more it hands the chat to the desk (status `ops`).
7. **The desk.** A desk member sees the chat in `ops.html`. They can take over (the agent stops answering), write to the customer (messages promising refunds or discounts are blocked), book a slot from a menu, place a voice call, and hand back. Every step is an event in the timeline, with the person's name.

Conversation statuses: `waiting` and `confirming` (the agent waits for the customer), `ops` (needs the desk), `resolved`, `closed` (politely ended) and `opted_out` (STOP).

## The rules that shape the code

These are the decisions most likely to surprise you. Keep them when you change things.

### The AI never talks to the customer
Every sentence a customer sees comes from [templates.py](app/templates.py), in all four languages. The optional Claude step in [llm.py](app/llm.py) only *classifies* a message the rules could not place. Its output goes through the same draft and read-back as anything else. That is how "never promise a refund or discount" is guaranteed: nothing can generate that sentence. Desk messages go through `nlu.desk_promises_money()`, which also catches spellings with hyphens, hidden characters and look-alike letters.

### Writes cannot double-book
The TMS sandbox has an unusual rule: an idempotency key is global per tenant and the request body is not compared. Reusing a key with another date returns `200` with the *old* booking. So:
- A key is never built from data. Each stored intent gets a random key (`ndr-{awb}-{action}-{uuid}`), and every retry of that intent reuses it, even after a restart.
- The intent is stored before the first call, so a crash or a lost response never leads to a second, different key for the same booking.
- A `200` is not trusted. `tms.matches()` checks the answer against the request. If it does not match, the real shipment is read before anything is believed (`STATE_MISMATCH`).
- If the customer changes their mind while a write is still unanswered, the old intent is marked `superseded`, so it can never land after the new one.
- An unclear answer (timeout, 5xx) raises `WritePending`. The worker finishes it later with `flush_outbox()`. After 24 hours it gives up, except for opt-outs.

### One conversation at a time
`Agent.locks` holds one `asyncio.Lock` per conversation, so two messages from the same customer never interleave. This lock lives in memory, in one process. On Vercel, two instances could each hold their own; see [Known limits](#known-limits).

### The TMS budget is shared
The sandbox allows about 30 calls a minute per key. [tms.py](app/tms.py) `RateLimiter` allows 28, and at most 12 of them for background work (polling, first contact). That way a customer waiting for an answer is never stuck behind a poll. `Retry-After` is honoured. There is one `TMSClient`, and so one limiter, per API key (`Registry` in main.py).

### Quiet hours
From 21:00 to 09:00 IST ([quiet.py](app/quiet.py)) nothing *we* start goes out: first messages, the reminder and voice calls wait. Answers to a customer who writes to us, and confirmed writes, still go through.

### Personal data stays here
Only the last four phone digits are stored. Addresses are parsed by [address.py](app/address.py) on our side and are never sent to the AI. Names, numbers and address words are masked before any text goes to Claude, for classifying or for translating. Logs pass through `pii.MaskingFilter`.

## Data model

Defined in `SCHEMA` in [db.py](app/db.py). `CREATE TABLE IF NOT EXISTS` runs on every start, and new columns are added by small checks just after it.

| Table | One row is | Notes |
|---|---|---|
| `conversations` | one NDR conversation | `token` (customer link), `status`, `outcome`, `state` (JSON draft), `takeover`, timestamps |
| `messages` | one chat message | `sender` is `customer`, `agent` or `ops` (the desk) |
| `events` | one timeline entry | `kind` such as `WRITE_REQUESTED` or `DESK_TOOK_OVER`, with a short `detail` |
| `outbox` | one intended TMS write | `idem_key` is unique; `status` is pending, done, failed or superseded |
| `ndr_queue` | one NDR seen in the TMS | `state` new or started; the key is (tenant, awb) |
| `tenants` | one TMS API key | id is a hash of the key |
| `users` | one desk account | scrypt hash in `pw`; `sess` goes up to end every session |
| `password_resets` | one reset link | only a hash of the link is stored |
| `llm_calls` | one Claude call | tokens and cost, for the metrics |
| `translations` | one cached translation | made by translate.py |
| `kv` | one small setting | for example `last_poll`, `last_tick`, `tick_lease`, `webhook_url` |

All times are ISO strings in UTC. Times are shown in IST.

## Two ways to run

The same code runs as a normal always-on server or as a serverless function. [config.py](app/config.py) sets `settings.serverless` when `VERCEL=1` or `SERVERLESS=1`.

| | Always-on (local, Docker, Render) | Serverless (Vercel) |
|---|---|---|
| Background work | `Worker.start()` runs loops: `tick` every 10 s, `poll` every `POLL_INTERVAL_S` | No loops. `Worker.round()` runs when `/api/cron/tick` (needs `CRON_SECRET`) or `/api/ops/tick` (a signed-in desk) is called |
| Who calls the round | — | the open desk page every 60 s, `.github/workflows/tick.yml` every 10 min, Vercel cron daily |
| Work after a reply | `_spawn()` runs it in the background | `_later()` awaits it before the response, because the function stops after answering |
| Storage | SQLite file `data/ndr.db` | Turso (hosted libSQL) when `TURSO_DATABASE_URL` is set |
| Start-up | the `lifespan` event | `lifespan`, plus the `started` middleware in case the host skips it |

A round takes a 55-second lease in `kv` (`Worker.lease()`), so two overlapping callers never run it twice.

## Storage: SQLite or Turso

[db.py](app/db.py) has one `DB` class with two back ends behind it:
- `_SQLite`: one shared connection in WAL mode. Every statement takes `DB.lock`, because the connection is shared between threads.
- `_Remote`: Turso's HTTP API (the Hrana v2 `/v2/pipeline` endpoint). It needs no driver, only `httpx`. Each call is one HTTPS round trip and commits on its own, just like the local file. Reads are retried once on a network error; writes never are, because a write that may have landed must not be sent twice.

App code uses four methods and never needs to know which back end it has:
- `db.q(sql, *args)`: all rows
- `db.one(sql, *args)`: the first row or `None`
- `db.x(sql, *args)`: run a write, return the row count
- `db.batch((sql, *args), ...)`: several statements in **one** round trip

**Use `batch` for screens that are read often.** On a hosted database each round trip costs network time. The desk list, metrics and open chat each make exactly one trip, plus one for the sign-in check, and [tests/test_serverless.py](tests/test_serverless.py) fails if that grows. The database and the Vercel function are both in Mumbai (`bom1`). If you move one, move the other.

## The web side

- **Desk** ([static/ops.html](app/static/ops.html)): one page of plain HTML, CSS and JavaScript, with no framework and no build. It calls `/api/ops/*`. It refreshes the metrics, the list and the open chat every 4 s, and only redraws when the data changed. Windows such as Translation, Demo tools and Your account are `<dialog>` elements.
- **Customer chat** ([static/chat.html](app/static/chat.html)) and **voice call** ([static/call.html](app/static/call.html)): opened by token, in the customer's language, and they never show an address or phone number. The voice call is a web page that looks like a call, not a phone call.
- **Error pages**: unknown pages get the branded `error.html`; `/api/*` keeps JSON errors.

## Security boundaries

| Boundary | How it is protected |
|---|---|
| Desk API `/api/ops/*` | `ops_only()`: an HttpOnly, SameSite=Strict, Secure cookie `uid.expiry.hmac`. The HMAC covers the password hash and the `sess` counter, so changing the password or "sign out everywhere" ends older sessions. 12-hour sessions. |
| Creating accounts | needs the team code `OPS_PASSWORD`, except on the server's own computer or with `OPEN_SIGNUP=1` |
| Sign-in attempts | 20 failures per address in 5 minutes, then refused for a while (in memory) |
| Customer links | a random 32-character token per conversation; at most 20 messages a minute per link (in memory) |
| Background round | `/api/cron/tick` compares `Authorization: Bearer CRON_SECRET` in constant time; it is closed when the secret is not set |
| TMS webhook | not trusted; only the AWB is taken from it |
| Test hooks `/api/eval/*` | off unless `ENABLE_EVAL_HOOKS=1`; on at the live site for grading, so only sandbox TMS keys may be sent to it |
| Pages | `frame-ancestors 'none'`, `X-Frame-Options: DENY`, `nosniff`, `no-referrer` |

## Making common changes

- **A new phrase the customer might say.** Add it to the right pattern in [nlu.py](app/nlu.py) (`rx(latin=..., hi=..., ta=...)` covers the scripts). Add a test in `tests/test_nlu.py`, then run the evals.
- **A new sentence the agent says.** Add a key to `T` in [templates.py](app/templates.py) with every language filled in, and call `say(key, lang, ...)`.
- **A brand rule.** Edit [config/brands.json](config/brands.json). Removing an action from a brand sends that request to the desk.
- **A new desk endpoint.** Add it in main.py with `dependencies=ops`. If the desk calls it often, read with one `db.batch(...)`.
- **A new table or column.** Add it to `SCHEMA` for new databases. For existing ones, add a check after the schema in `DB.__init__`, like the `users` columns. Production data lives in Turso and is never recreated.
- **A new setting.** Read it in [config.py](app/config.py), and document it in `.env.example` and the README's Settings table.

## Tests and evals

```
python -m pytest -q                      # every test, against an in-memory SQLite
TEST_DB=remote python -m pytest -q       # every test again, through the hosted-database code (fake Turso)
python -m evals.run_eval                 # recorded conversations against a TMS that fails 15% of calls
python scripts/live_check.py <url>       # a deployment against the real TMS sandbox (needs test hooks)
```

- [evals/fake_tms.py](evals/fake_tms.py) behaves like the sandbox, including its key rule, and also fails or loses answers on purpose. The evals then check what the TMS ends up holding, not just what the agent said.
- [tests/fake_libsql.py](tests/fake_libsql.py) answers Turso's HTTP API from an in-memory SQLite.
- CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs all four suites and builds the Docker image on every push.

## Deploying

The production site is on Vercel, project `dellivery-ndr-rescue`, with the Turso database `ndr-desk-mumbai`. Every push to `main` deploys. [vercel.json](vercel.json) runs `app/main.py` as one function in `bom1`, bundles `app/`, `config/` and the demo conversations, and sets the daily cron. Settings live in the Vercel project, never in the repo. The README's "Deploy" section covers Render and setting up Vercel from scratch.

## Known limits

- **Vercel instances share no memory.** On Vercel these are kept per instance, not shared: the TMS rate limiter, the per-conversation locks, the sign-in throttle and the chat message limit. Under load, two instances could each use the full TMS budget. The fix is to move these into the database, or to run on one always-on server.
- **The desk refreshes by polling** every 4 s, and the customer chat every 2.5 s. There are no WebSockets.
- **Many functions are `async` but call the database synchronously.** That is fine while queries take a few milliseconds, as they do with the database next to the server. A slow database would hold up other requests in the same instance.
- **"Rescued" means agreed and stored in the TMS**, not delivered. The TMS does not report the next attempt's result.
