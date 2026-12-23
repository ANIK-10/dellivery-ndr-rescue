# Dellivery NDR Rescue

An agent that messages customers after a failed cash-on-delivery attempt, agrees a fix in their language, and writes it to the TMS exactly once. The NDR desk sees every conversation and can take over.

- [Architecture](ARCHITECTURE.md): how the code fits together, for developers joining the project
- [Discovery note](docs/discovery.md) (two pages)
- [Walkthrough notes](docs/walkthrough.md): demo order, the wrong-booking conversation, trade-offs, week-1 metrics

## Run it
Needs Python 3.13.

```
pip install -r requirements-dev.txt
cp .env.example .env          # fill in TMS_API_KEY and OPS_PASSWORD (the team access code)
uvicorn app.main:app --env-file .env --port 8000
```

| Page | What it is |
|---|---|
| `/ops` | Desk console: metrics, filters, conversation, takeover, timeline |
| `/chat/{token}` | Customer chat, linked from each conversation |
| `/call/{token}` | Voice call in the browser (Chrome, microphone needed) |
| `/healthz` | Health, and the time of the last TMS poll |

**Deploy, always-on server:** `render.yaml` and the `Dockerfile` set up one always-on instance with a disk. Set `TMS_API_KEY` and `OPS_PASSWORD` in the host's settings.

**Deploy, Vercel:** `vercel.json` runs `app/main.py` as one Vercel function.
1. Import the GitHub repository in Vercel. It finds `vercel.json` by itself.
2. In the project, open **Storage**, add a **Turso** database and connect it. That sets `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN`. Without it the data lives in `/tmp` and is lost whenever Vercel starts a new instance, which `/healthz` shows as `"storage": "temporary"`.
3. Set `TMS_API_KEY`, `OPS_PASSWORD`, `SESSION_SECRET` and `CRON_SECRET` (both long random strings), plus `ENABLE_POLLER=1` and `DEMO_MODE=1` if wanted. Redeploy.
4. A function only runs while it answers a request, so the background work (polling the TMS, reminders, handing silent chats to the desk, retrying TMS writes) runs in rounds at `/api/cron/tick`. Three things call it: the open desk page every minute, Vercel's cron once a day (the most the free plan allows), and `.github/workflows/tick.yml` every 10 minutes. For the last, add the repository variable `DESK_URL` (the site's address) and the secret `CRON_SECRET` in GitHub.

On Vercel the login throttle, the TMS call budget and the conversation locks are kept per instance, not shared, so under load more than one instance can each use the full TMS budget.

## Test hooks
On only when `ENABLE_EVAL_HOOKS=1`. They are on at the live site, https://dellivery-ndr-rescue-three.vercel.app: send sandbox TMS keys only.

| Call | Body | Returns |
|---|---|---|
| `POST /api/eval/conversations` | `{"awb","tms_api_key"}` | `{"conversation_id","messages":[{"text"}]}` |
| `POST /api/eval/conversations/{id}/messages` | `{"text"}` | `{"messages":[{"text"}]}`, after any TMS write has finished |

If the TMS stays down for 50 seconds, the reply says the request is saved and still being processed. The write completes later with the same key.

## How it works
```
TMS poll + webhook hint ─> queue ─> agent ─> customer chat / voice
                                     │
         rules (4 languages) ─> draft ─> read-back ─> "yes" ─> outbox ─> TMS
                 │                                               │
        optional AI label for                           timeline + console
        unclear, masked messages
```

- **Only an explicit yes writes.** The agent collects a draft, reads it back, and writes after a yes. If it is unsure, it asks again. STOP is the exception: it acts at once.
- **No double bookings.** The decision and a unique key are stored before the first call. Every retry reuses that key, including after a restart. The answer is compared with what we asked for. If the customer changes their mind while a write is unanswered, the old one is dropped.
- **Quiet hours.** From 21:00 to 09:00 IST nothing we start ourselves goes out: new NDRs stay queued, the reminder stays due, and the desk cannot place a voice call. All of it goes out when the window ends. A customer who writes at night still gets an answer, and a confirmed booking is still written. Set `QUIET_HOURS`, or `off`.
- **Translation for the desk.** Every message in another language has a Translate link, each chat has a Translate button, and the Translation menu sets the target language and can translate every chat automatically, new messages included. With `ANTHROPIC_API_KEY` set, Claude translates on the server: names, phone numbers and address words are swapped for placeholders before the text leaves, and results are cached. Without a key, Chrome's on-device translator handles Hindi and Tamil script. Its language packs set themselves up once per computer while the desk works (Chrome fetches one pack per click, so each ordinary click starts the next missing one, the open chat's languages first); nobody presses Download. In that mode, and romanised Hindi or Tamil from the customer shows what the agent's rules understood, labelled as such. Translations of the chat are for the desk to read only.
- **Replying in the customer's language.** When the desk has taken over, it can write in its own language and translate the reply into the customer's language (Hindi, Hinglish, Tamil, romanised Tamil and more; the romanised ones need Claude). The translation shows first, with a translation back into the desk's language, and only goes out when the desk presses Send. The discount and refund check runs on what the desk wrote too, and the timeline records the original words.
- **Upset customers.** A customer who is frustrated ("3 baar aaya hi nahi", "nobody came!!!", "कोई नहीं आया") gets one short apology, then the normal help. It is said again only if they are still upset several messages later. An angry complaint about the missed delivery is answered this way even with a word like "worst"; messages that tell us to go away or use slurs still get the polite close.
- **START after STOP.** STOP opts out at once, and the reply says START brings messages back. START (also "unstop", "messages phir se bhejo", "शुरू करो") reopens the chat and hands it to the desk. The TMS cannot undo an opt-out and refuses every change after it, so the desk is told to arrange the delivery with the courier team.
- **Slot times.** Every slot is named with its clock time, IST: morning 9 am–12 pm, afternoon 12–4 pm, evening 4–8 pm, in all four languages and in the desk's booking menus. A customer who asks for a time outside 9 am–8 pm ("aaj raat 10 baje", "7 am") gets the nearest slot and a one-line note that couriers deliver between 9 am and 8 pm.
- **Customer chat page.** The top shows the order (item, tracking number, cash to pay) and where it stands: attempt missed, re-attempt booked with day and time, returning, or address updated. It also shows date separators, a typing indicator while the agent answers, and an incoming-call strip when the desk places a voice call. All of it is in the customer's language. The page shows no address or phone number.
- **Voice call page.** It looks like a phone call: Accept and Decline while it rings, then a call timer and a transcript of what is said. Type, Speak and End buttons sit at the bottom, and Back to chat shows when the call ends. Everything is in the customer's language.
- **Desk accounts.** Each person on the desk creates their own account with their name, work email and a password of at least 8 characters. On the computer that runs the server (opened as 127.0.0.1 or localhost) no code is asked for. From anywhere else, creating an account needs the team access code (`OPS_PASSWORD`), so only people the team lead gives it to can join. A request only counts as local when the browser address, the connection and the absence of proxy headers all say so, so a deployed desk asks unless `OPEN_SIGNUP=1`. `OPEN_SIGNUP=1` drops the code everywhere (the live demo runs this way): then anyone who can open the desk can make an account and read customer chats; after that they sign in with their own email and password. Passwords are stored as scrypt hashes, never as text. Email is not case-sensitive, and a wrong email and a wrong password get the same message. After 20 failed tries from one address in 5 minutes, sign-in is refused for a while. Taking over a chat, handing it back and placing a call are logged with the person's name. Sessions last 12 hours.
- **Your account.** The initials button at the top right opens a window over the desk, like Translation and Demo tools. It shows when the account was made, the sign-in before this one, when the password last changed and when this session ends. You can change your name, and your email (that needs your current password). You can also change your password (current, new and confirm), which keeps you signed in here and signs out every other computer. The window also has Sign out, and Sign out everywhere, which ends every session of the account at once.
- **Forgot password.** "Forgot password?" on the sign-in screen asks for your email and makes a one-time link that works for 30 minutes. The answer is the same whether or not the email has an account. With `SMTP_HOST` set, the link is emailed as a short branded message with a button and a plain-text copy. Links point at `PUBLIC_URL`, or, when that is empty, at the address you opened the desk on if that is this computer (127.0.0.1 or localhost); an address taken from any other request is never trusted, because a forged Host header could send the link to someone else's site. Without email, or if sending fails, the link is written to the server log (`PASSWORD RESET for desk user …`) for whoever runs the server to pass on. Check the mail settings with `python -m app.mailer you@example.com`: it sends a test email and explains common errors, such as Gmail needing an app password. Only a hash of the link is stored, a newer link cancels the older one, and setting a new password signs the person in and ends every other session of that account.
- **Sign-in screen.** It has two tabs, Sign in and Create account. On wide screens a brand panel on the left shows what the desk does and a sample rescued chat; on phones only the form shows. The form has a show/hide password button, a Caps Lock warning, a message under the field that needs fixing, and a "Signing in…" state.
- **Broken links.** A wrong or old chat or call link opens a branded page that tells the customer to use the link in their latest message, in English and Hindi. Any other unknown page links back to the desk. API addresses keep their JSON errors.
- **Light, dark or automatic.** The switch at the top right of the desk (sun, moon, screen) picks the colours; Automatic follows the computer's setting. The choice is kept in this browser, and the chat preview and call window inside the desk follow it. Customers' chat pages follow their own phone's setting.
- **Rate limit.** 28 calls a minute per key, with at most 12 for polling and first contact, so customers do not wait for background work. `Retry-After` is honoured.
- **Webhook as a hint only.** It is unsigned and drops events, so we take the shipment number from it and read the rest from the TMS. Polling is the source of truth.
- **Fixed templates.** The AI never writes to a customer, so it cannot promise anything. Desk messages that mention refunds, discounts, cashback or free delivery are blocked, also when they are spelt with hyphens, spaces, hidden characters, look-alike letters or small misspellings.
- **Desk safety.** Booking a re-attempt after a confirmed return, or moving a booked slot, asks the desk to confirm first. The chat in the customer profile is a read-only preview. Failed sign-ins are counted per computer, so one person cannot lock everyone out, and the sign-out button ends the session. A customer link accepts at most 20 messages a minute.
- **Personal data.** Only the last four phone digits are stored. Names, numbers and address words are masked before the AI step, and messages recognised as addresses skip it. Logs pass through the same phone, email and key masking. Chats and addresses are stored in our own database, because the desk needs them.
- **Brand rules** are in `config/brands.json`: tone, languages, allowed actions. Removing an action sends that request to the desk.

## Test results
`python -m pytest -q` runs 338 tests; `TEST_DB=remote python -m pytest -q` runs them all again against the hosted-database code path, using a stand-in for Turso. `python -m evals.run_eval` replays conversations through the real agent against a copy of the TMS that fails 15% of calls and loses the response to 15% of writes, then checks what the TMS holds.

| Set | First run | Now |
|---|---|---|
| Pilot pack samples (300 chats, only 136 distinct texts) | not recorded | 300/300 |
| `challenge`: harder multi-turn chats, used while building | not recorded | 74/74 |
| `holdout`: written afterwards, scored before any fix | 53/62 (85%) | 62/62 |
| `holdout2`: written after those fixes, scored before any fix | **50/54 (93%)** | 54/54 |

**93% is the best guide to new customers, not 100%.** The "now" column includes fixes for the misses in each set. I wrote the last three sets myself, so real customers may score lower. In `holdout2` every miss was the agent asking again; nothing wrong was written.

`python scripts/live_check.py <url>` plays eight customers through the test hooks against the real sandbox and reads the TMS afterwards. Last local run: 8/8, each write exactly once.

**Cost:** about ₹0.26 per rescued shipment on the pack samples, with rules only. This assumes ₹0.15 per paid WhatsApp message, which is **our assumption, not a quote**. Set the contract price in `WA_TEMPLATE_INR`. Hosting and desk time are not included.

## What we found in the TMS sandbox
Useful for Karan. None of this is in the API docs.

- An `Idempotency-Key` is matched per account, and the body is **not** compared. Reusing a key with another date, or even another shipment, returns 200 with the old booking. So keys must be unique per decision, and the response must be checked.
- `per_page` is capped at 50, and new NDRs are added to the **last** page. Reading only page 1 misses them.
- A re-attempt on a shipment already marked RTO is accepted without a warning, and RTO leaves the old `next_attempt` in place.
- An address update or a switch to prepaid does not schedule a courier. The agent therefore asks for a slot afterwards.
- After an opt-out, every later write returns 409. A prepaid call without a key is applied twice.

## Settings
| Variable | Default | Meaning |
|---|---|---|
| `TMS_API_KEY`, `TMS_BASE_URL` | none, sandbox | TMS account |
| `OPS_PASSWORD`, `SESSION_SECRET` | none, random | `OPS_PASSWORD` is the team access code needed to create a desk account from another computer; without it accounts can only be made on the server's own computer. `SESSION_SECRET` signs the sign-in cookie: set it, or everyone is signed out when the server restarts |
| `OPEN_SIGNUP` | off | `1` lets anyone who can open the desk create an account without the team access code. Leave off on a desk that is online |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM` | none, 587 | Mail server for password reset links (port 465 uses SSL, others STARTTLS). For Gmail use `smtp.gmail.com` and an app password. Without it the link goes to the server log |
| `ENABLE_EVAL_HOOKS`, `ENABLE_POLLER`, `DEMO_MODE` | off | Test hooks, NDR polling, demo buttons |
| `TMS_RATE_PER_MIN`, `TMS_BACKGROUND_PER_MIN` | 28, 12 | Call budget, and the share for background work |
| `REMINDER_AFTER_MIN`, `HANDOFF_AFTER_MIN` | 45, 60 | One reminder, then the desk |
| `QUIET_HOURS` | `21:00-09:00` | IST window with no first messages, reminders or calls. `off` turns it off. A malformed value stops the start |
| `MAX_NEW_PER_POLL`, `POLL_INTERVAL_S` | 25, 60 | How fast new conversations start |
| `ANTHROPIC_API_KEY`, `LLM_MODEL`, `LLM_DISABLED` | off, `claude-opus-5-6`, off | Optional AI step. This model needs 30-day data retention at Anthropic, so Legal should agree first |
| `WA_TEMPLATE_INR`, `USD_INR`, `LLM_USD_PER_MTOK_IN`, `LLM_USD_PER_MTOK_OUT` | 0.15, 90, 4, 20 | Cost assumptions |
| `DB_PATH`, `PUBLIC_URL`, `TMS_DEADLINE_S` | `data/ndr.db`, none, 50 | Storage, webhook address, longest wait for the TMS |
| `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN` | none | Hosted libSQL database (Turso) instead of the SQLite file. Needed on Vercel |
| `CRON_SECRET` | none | Lets the scheduler run a background round at `/api/cron/tick`. Without it that address always refuses |
| `SERVERLESS` | off, on when `VERCEL=1` | No background loop: work runs in rounds and inside each request |

## Known limits
- The chat is a web page, not WhatsApp, and the voice call is not a phone call.
- "Rescued" means agreed and stored in the TMS, not delivered. The TMS does not return the next run's result.
- Quiet hours default to 21:00–09:00 IST. The exact window is Dellivery's decision. NDRs that fail late in the evening are first contacted at 09:00, which lowers "contacted within 30 min".
- The AI step has been tested only with a stand-in, not with a real key.
- With the test hooks on, the TMS keys sent to them are stored in the database so unfinished writes can complete. Use sandbox keys only.
- Anyone with the team access code can create a desk account; there are no roles yet, so every account can do everything.
