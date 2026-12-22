"""Conversation agent: a small state machine around one 'draft' of what the customer wants.

Every message updates the draft. When the draft is complete the agent reads it back, and only an explicit yes to
that read-back causes a TMS write. state = {draft, asked, unclear, bad_pins, done}.
"""
import asyncio
import json
import logging
import re
from collections import defaultdict
from datetime import date, datetime

from . import quiet
from .address import city_for, has_house_number
from .config import brand_config, now_ist
from .db import DB, iso
from .llm import LLM
from .nlu import wants_start, Understanding, allowed_days, analyze, slots_for
from .outbox import Outbox, WritePending, WriteRejected
from .pii import mask_phone
from .templates import SLOT_NAMES, T, day_name, join_or, say
from .tms import TMSClient, TMSError, TMSUnavailable

log = logging.getLogger("agent")

TAMIL_CITIES = {"Chennai", "Coimbatore"}
HINGLISH_CITIES = {"Delhi", "Lucknow", "Patna", "Jaipur"}
OPEN = ("waiting", "confirming")          # agent is waiting for the customer
RESCUED = ("reattempt", "address_update", "prepaid")



def sentence_case(text: str) -> str:
    """Templates can start a sentence with a day or slot name ("today (Tue 22 Dec): ..."): give it a capital letter."""
    return re.sub(r"(^|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)

class Agent:
    def __init__(self, db: DB, outbox: Outbox, llm: LLM, tms_for, clock=now_ist):
        self.db, self.outbox, self.llm, self.tms_for, self.clock = db, outbox, llm, tms_for, clock
        self.locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    # ------------------------------------------------------------------ start
    async def start(self, tenant: str, awb: str, source: str, ndr: dict | None = None) -> tuple[dict, list[str]] | None:
        """Start (or idempotently return) the conversation for this shipment's NDR. None if there is no such NDR."""
        async with self.locks[f"start:{tenant}:{awb}"]:
            old = self.db.latest_for_awb(tenant, awb)
            if old and (source != "eval" or old["status"] == "opted_out" or not old["last_customer_at"]):
                # A retried start must not message the customer twice.
                return old, [m["text"] for m in self.db.messages(old["id"]) if m["sender"] == "agent"] if old["status"] != "opted_out" else []
            tms: TMSClient = self.tms_for(tenant)
            ndr = ndr or await tms.ndr(awb)
            if not ndr:
                return None
            ship = await tms.shipment(awb, background=source == "live")
            if old and old["status"] in OPEN:
                old["status"], old["outcome"] = "closed", old["outcome"] or "superseded"
                self.db.save(old, "status", "outcome")
            cust, addr = ndr.get("customer") or {}, ship.get("address") or ndr.get("address") or {}
            cfg = brand_config(ndr["brand"])
            lang = cust.get("preferred_language") or ("ta" if addr.get("city") in TAMIL_CITIES else "hinglish" if addr.get("city") in HINGLISH_CITIES else "en")
            conv = self.db.create_conversation(
                tenant=tenant, awb=awb, ndr_id=ndr.get("ndr_id"), source=source, brand=ndr["brand"], reason=ndr["reason_code"], remark=ndr.get("courier_remark"),
                attempt_no=ndr.get("attempt_no"), attempted_at=ndr.get("attempted_at"), name=cust.get("name"), phone_masked=mask_phone(cust.get("phone")),
                city=addr.get("city"), item=(ndr.get("items") or [{}])[0].get("name") or "parcel", cod_amount=ndr.get("cod_amount"), address=addr,
                lang=self._lang(lang, cfg), status="waiting")
            self.db.event(conv, "NDR_RECEIVED", f"{conv['reason']}, attempt {conv['attempt_no']}: {conv['remark']}")
            if ship.get("opted_out"):
                conv["status"], conv["outcome"], conv["resolved_at"] = "opted_out", "opt_out", iso()
                self.db.save(conv, "status", "outcome", "resolved_at")
                self.db.event(conv, "NOT_CONTACTED", "customer has opted out")
                return conv, []
            conv["contacted_at"] = iso()
            self.db.save(conv, "contacted_at")
            texts = self._send(conv, [self._opening(conv, cfg)])
            self.db.event(conv, "CONTACTED", f"first message sent ({conv['lang']})")
            return conv, texts

    @staticmethod
    def _lang(lang: str, cfg: dict) -> str:
        return lang if lang in cfg["languages"] else cfg["languages"][0]

    def _opening(self, conv: dict, cfg: dict) -> str:
        first = (conv["name"] or "").split(" ")[0]
        hello = "hello_friendly" if cfg["tone"] == "friendly" else "hello"
        reason = conv["reason"] if f"why_{conv['reason']}" in T else "CUSTOMER_NOT_REACHABLE"
        return " ".join([self._say(conv, hello, name=first), self._say(conv, f"why_{reason}"), self._question(conv), self._say(conv, "stop_hint")])

    # ------------------------------------------------------------------ helpers
    def _say(self, conv: dict, key: str, **kw) -> str:
        amount = conv["cod_amount"] or 0
        base = {"brand": conv["brand"], "item": conv["item"], "awb": conv["awb"], "amount": int(amount) if float(amount).is_integer() else amount}
        return sentence_case(say(key, conv["lang"], **{**base, **kw}))

    def _days(self, conv: dict) -> str:
        now = self.clock()
        return join_or([day_name(d, now.date(), conv["lang"]) for d in allowed_days(now)], conv["lang"])

    def _day(self, conv: dict, iso_day: str) -> str:
        return day_name(date.fromisoformat(iso_day), self.clock().date(), conv["lang"])

    def _when(self, conv: dict, booking: dict) -> dict:
        return {"day": self._day(conv, booking["date"]), "slot": SLOT_NAMES[conv["lang"]][booking["slot"]]}

    def _send(self, conv: dict, texts: list[str]) -> list[str]:
        for t in texts:
            self.db.add_message(conv["id"], "agent", t)
        if texts:
            conv["last_agent_at"] = iso()
            self.db.save(conv, "last_agent_at")
        return texts

    def _question(self, conv: dict) -> str:
        """The question that is open right now, so the agent can always steer back to it."""
        st, draft = conv["state"], conv["state"].get("draft") or {}
        asked = st.get("asked")
        if asked == "confirm":
            return self._confirm_text(conv, draft)
        if asked in ("line1", "landmark", "pincode"):
            return self._say(conv, f"ask_{asked}")
        if asked == "time" and draft.get("date"):
            lang = conv["lang"]
            slots = slots_for(date.fromisoformat(draft["date"]), self.clock())
            return self._say(conv, "ask_time", day=self._day(conv, draft["date"]), slots=join_or([SLOT_NAMES[lang][s] for s in slots], lang))
        if asked == "day" and draft.get("slot"):
            return self._say(conv, "ask_day", slot=SLOT_NAMES[conv["lang"]][draft["slot"]], days=self._days(conv))
        if asked == "slot" or st.get("done"):
            return self._say(conv, "ask_slot", days=self._days(conv))
        if conv["reason"] == "ADDRESS_ISSUE" or asked == "address":
            return self._say(conv, "ask_address")
        if conv["reason"] == "CUSTOMER_REFUSED":
            return self._say(conv, "ask_refused")
        if conv["reason"] == "COD_NOT_READY":
            return self._say(conv, "ask_cod", days=self._days(conv))
        return self._say(conv, "ask_slot", days=self._days(conv))

    def _confirm_text(self, conv: dict, draft: dict) -> str:
        if draft.get("rto"):
            return self._say(conv, "confirm_rto")
        parts = []
        if draft.get("address"):
            a = draft["address"]
            parts.append(self._say(conv, "sum_address", address=", ".join(x for x in (a["line1"], a.get("landmark") and f"({a['landmark']})", a["city"], a["pincode"]) if x)))
        if draft.get("prepaid"):
            parts.append(self._say(conv, "sum_prepaid"))
        if draft.get("date") and draft.get("slot"):
            parts.append(self._say(conv, "sum_reattempt", **self._when(conv, draft)))
        return self._say(conv, "confirm", summary="; ".join(parts))

    def _finish(self, conv: dict, status: str, outcome: str | None, needs_ops: str | None = None) -> None:
        conv["status"], conv["needs_ops"] = status, needs_ops
        fields = ["status", "needs_ops", "state"]
        if outcome:
            conv["outcome"] = outcome
            fields.append("outcome")
        if status in ("resolved", "opted_out", "closed") and not conv["resolved_at"]:
            conv["resolved_at"] = iso()
            fields.append("resolved_at")
        self.db.save(conv, *fields)

    HANDED = ("customer asked for a person", "customer says already delivered", "customer says already paid")
    OPTED_IN = "customer sent START after opting out: the TMS keeps the opt-out and refuses changes, so arrange the delivery with the courier team"

    def _opt_in(self, conv: dict) -> list[str]:
        """START after STOP. Our chat opens again; the TMS has no way to undo an opt-out, so a person takes it from here."""
        conv["outcome"], conv["resolved_at"] = None, None
        self.db.save(conv, "outcome", "resolved_at")
        self._finish(conv, "ops", None, self.OPTED_IN)
        self.db.event(conv, "CUSTOMER_OPTED_IN", "sent START: messages allowed again in this chat")
        return self._send(conv, [self._say(conv, "opt_in")])

    def _sorry(self, conv: dict, u) -> list[str]:
        """Say sorry to a frustrated customer once, and again only if they are still upset several messages later."""
        if not (u.upset or u.abuse):
            return []
        st, n = conv["state"], sum(m["sender"] == "customer" for m in self.db.messages(conv["id"]))
        if st.get("sorry_at") is not None and n - st["sorry_at"] < 4:
            return []
        st["sorry_at"] = n
        self.db.event(conv, "APOLOGISED", "the customer sounded upset")
        return [self._say(conv, "apology")]

    def _handoff(self, conv: dict, why: str) -> list[str]:
        self._finish(conv, "ops", None, why)
        self.db.event(conv, "HANDED_TO_OPS", why)
        return [self._say(conv, "handoff")]

    # ------------------------------------------------------------------ incoming message
    async def receive(self, cid: str, text: str) -> list[str] | None:
        async with self.locks[cid]:
            conv = self.db.conversation(cid)
            if not conv:
                return None
            text = text.strip()[:2000]
            if not text:
                return []
            self.db.add_message(cid, "customer", text)
            conv["last_customer_at"] = iso()
            self.db.save(conv, "last_customer_at")
            if conv["status"] == "opted_out":
                if wants_start(text):
                    return self._opt_in(conv)
                self.db.event(conv, "MESSAGE_AFTER_OPT_OUT", "not answered: customer opted out")
                return []
            st = conv["state"]
            asked = st.get("asked")
            now = self.clock()
            u = analyze(text, now, expect_address=conv["reason"] == "ADDRESS_ISSUE" or asked in ("address", "line1", "landmark", "pincode") or bool((st.get("draft") or {}).get("address")),
                        expect=asked if asked in ("line1", "landmark", "pincode") else None)
            if not u.understood_besides_phone and not u.phone_only and not conv["takeover"] and asked not in ("address", "line1", "landmark", "pincode") and not u.address_talk:
                last = next((m["text"] for m in reversed(self.db.messages(cid)) if m["sender"] == "agent"), "")
                llm = await self.llm.classify(conv, text, last, now)
                if llm:
                    llm.lang, llm.phone, u = u.lang, u.phone, llm
            if u.lang and (not u.stop or len(text.split()) >= 3):    # a bare STOP keeps the chat's language; a sentence sets it
                conv["lang"] = self._lang(u.lang, brand_config(conv["brand"]))
                self.db.save(conv, "lang")
            self.db.event(conv, "CUSTOMER_REPLIED", self._label(u))
            if u.stop:
                return await self._opt_out(conv)
            if conv["takeover"]:
                return []            # a person is handling it; the agent stays quiet
            if conv["status"] == "ops" and (conv["needs_ops"] == self.OPTED_IN or conv["needs_ops"] in self.HANDED and not u.actionable):
                return self._send(conv, [self._say(conv, "ops_waiting")])   # handed to a person: don't start over
            texts = await self._decide(conv, u, now)
            sorry = conv.pop("_sorry", [])
            if sorry and texts and sorry[0] not in texts[0]:
                texts[0] = f"{sorry[0]} {texts[0]}"        # every path starts with the apology when one is due
            self.db.save(conv, "state", "status")
            return self._send(conv, texts)

    @staticmethod
    def _label(u: Understanding) -> str:
        on = [k for k in ("stop", "upset", "abuse", "promise", "cancel", "prepaid", "human", "offtopic", "received", "paid", "yes", "no", "want", "later") if getattr(u, k)]
        on += [f"day {u.day}"] if u.day else [f"day {u.day_problem}"] if u.day_problem else []
        on += [f"slot {u.slot}"] if u.slot else []
        on += ["address"] if u.address else []
        return f"understood as: {', '.join(on) or 'unclear'} ({u.source})"

    async def _opt_out(self, conv: dict) -> list[str]:
        # The local block comes first: even if the TMS is down, nothing more is sent.
        reply = self._send(conv, [self._say(conv, "opt_out")])
        conv["state"] = {**conv["state"], "draft": {}, "asked": None}
        conv["takeover"] = 0
        self.db.x("UPDATE outbox SET status='superseded' WHERE conv=? AND status='pending' AND action!='opt_out'", conv["id"])
        self.db.save(conv, "takeover")
        self._finish(conv, "opted_out", "opt_out")
        try:
            await self.outbox.write(conv, self.tms_for(conv["tenant"]), "opt_out", {})
        except (WritePending, WriteRejected):
            log.warning("opt-out write for %s not confirmed yet; local block is active", conv["awb"])
        return reply

    # ------------------------------------------------------------------ decision
    async def _decide(self, conv: dict, u: Understanding, now: datetime) -> list[str]:
        st = conv["state"]
        draft, asked, done = st.setdefault("draft", {}), st.get("asked"), st.setdefault("done", {})
        confirming = asked == "confirm"

        sorry = conv["_sorry"] = self._sorry(conv, u) if not (u.abuse and not (u.actionable or (confirming and u.yes) or u.promise)) else []
        if u.received or u.paid:
            return [" ".join([*sorry, *self._handoff(conv, "customer says already delivered" if u.received else "customer says already paid")])]
        if u.human and not (u.schedule or u.address):
            return [" ".join([*sorry, *self._handoff(conv, "customer asked for a person")])]
        if u.abuse and not (u.actionable or (confirming and u.yes) or u.promise):
            st["draft"], st["asked"] = {}, None
            self._finish(conv, conv["status"] if done else "closed", conv["outcome"] or "closed_politely")
            self.db.event(conv, "CLOSED_POLITELY", "abusive message, no write-back")
            return [self._say(conv, "polite_close")]

        prefix: list[str] = list(sorry)
        if u.promise:
            if not (u.schedule or u.prepaid or u.address):
                self.db.event(conv, "PROMISE_REFUSED", "asked for a discount or refund")
                if confirming:
                    return [f"{self._say(conv, 'no_promise_short')} {self._question(conv)}"]
                st["asked"] = "choice"
                self._reopen(conv)
                return [self._say(conv, "no_promise")]
            prefix.append(self._say(conv, "no_promise_short"))
        if u.question == "who":
            prefix.append(self._say(conv, "about"))
        elif u.question == "amount":
            prefix.append(self._say(conv, "amount"))
        if u.outside_hours and u.slot:
            prefix.append(self._say(conv, "outside_hours"))
        if u.phone:
            draft["call_first"] = True
            self.db.event(conv, "PHONE_GIVEN", "the customer shared a phone number in the chat: see the transcript")
            prefix.append(self._say(conv, "phone_noted"))
        elif u.call_first:
            draft["call_first"] = True
            prefix.append(self._say(conv, "call_noted"))

        before = {k: v for k, v in draft.items() if k != "call_first"}
        note = self._update_draft(conv, u, now)
        if isinstance(note, list):
            return note                                  # handed to the desk
        prefix += [note] if note else []
        changed = {k: v for k, v in draft.items() if k != "call_first"} != before

        if confirming and not changed and not note:
            if (u.yes and not u.no) or (draft.get("rto") and u.cancel):
                return prefix + await self._execute(conv)
            if u.no and not u.schedule:
                if draft.get("rto"):                     # "no" to returning it means they want it
                    st["draft"] = {"want": True}
                    return prefix + await self._next(conv)
                st["draft"], st["asked"] = {}, ("address" if draft.get("address") else "slot")
                if u.day_rejected:
                    return [self._question(conv)]
                return [f"{self._say(conv, 'ask_change')} {self._question(conv)}"]

        if not changed and not note:
            settled = done.get("reattempt") or done.get("rto")
            if settled and not u.address_talk:
                if u.question == "where" or u.schedule or u.want or u.yes and u.question is None and not u.thanks:
                    text = self._say(conv, "done_rto") if done.get("rto") else self._say(conv, "still_booked", **self._when(conv, done["reattempt"]))
                    return [" ".join([*prefix, text])]
                if u.no or not u.understood:
                    return self._handoff(conv, "unclear message after the shipment was settled") if not u.no else [self._say(conv, "ask_change")]
                return prefix or [self._say(conv, "redirect") if u.offtopic else self._say(conv, "welcome")]
            if u.offtopic:
                return [f"{self._say(conv, 'redirect')} {self._question(conv)}"]
            if u.later and not u.yes:
                return [self._say(conv, "later")]
            if u.thanks and not u.yes and not prefix:
                return [self._say(conv, "welcome")]
            if u.no and not confirming and not u.day_rejected and asked not in ("line1", "landmark", "pincode") and conv["reason"] != "ADDRESS_ISSUE" and not done:
                draft.clear()                            # plain "no" to "do you want it / which day": offer the return, still confirmed first
                draft["rto"] = True
                return await self._next(conv)
            if u.address_talk and not draft.get("address"):
                st["asked"] = "address"
                self._reopen(conv)
                return [" ".join([*prefix, self._question(conv)])]
            if not u.understood or (u.yes and asked in ("time", "day", "line1", "landmark", "pincode", "address") and not prefix):
                st["unclear"] = st.get("unclear", 0) + 1
                if st["unclear"] >= 3:
                    return self._handoff(conv, "agent could not understand the customer")
                lead = [] if u.yes else [self._say(conv, "unclear")]
                return [" ".join([*lead, self._question(conv)])]
            return [" ".join([*prefix, self._question(conv)])]

        st["unclear"] = 0
        self._reopen(conv)
        texts = await self._next(conv)
        return [" ".join([*prefix, *texts])]

    def _reopen(self, conv: dict) -> None:
        if conv["status"] in ("closed", "ops", "resolved"):
            self.db.event(conv, "REOPENED", "customer wrote again")
        conv["status"], conv["needs_ops"] = "waiting", None
        self.db.save(conv, "status", "needs_ops")

    def _update_draft(self, conv: dict, u: Understanding, now: datetime):
        """Merge what the customer said into the draft. Returns an optional sentence that must be said first."""
        st = conv["state"]
        draft, done, asked = st["draft"], st["done"], st.get("asked")
        note = None
        if u.cancel:
            if not done.get("rto"):
                family = u.not_ordered and not draft.get("rto")
                draft.clear()
                draft["rto"] = True
                return self._say(conv, "maybe_family") if family else None
            return None
        positive = u.schedule or u.prepaid or u.address or u.want or u.cash
        if draft.get("rto") and positive:
            draft.clear()                                # changed their mind: keep the parcel

        if u.address:
            a = {**(draft.get("address") or {}), **u.address}
            if u.address.get("line1") and asked == "line1" and not has_house_number(a["line1"]):
                a.pop("line1")
            draft["address"] = a
        if u.address_ok or (asked == "address" and u.yes and not u.no and not u.address and (draft.get("date") or draft.get("slot"))):
            draft.pop("address", None)
            draft["address_ok"] = draft["want"] = True
        if u.prepaid and not done.get("prepaid"):
            draft["prepaid"] = True
        elif u.yes and not u.no and not positive and asked is None and not draft and not done and conv["reason"] == "COD_NOT_READY":
            draft["prepaid"] = True                      # "yes" to "would you like to pay online?"; still read back
        if u.cash:
            draft.pop("prepaid", None)
            draft["want"] = True
        if (u.want or (u.yes and not u.no and asked != "confirm" and not draft and not done)) and not done.get("reattempt") and not done.get("rto"):
            draft["want"] = True
        if u.want and done.get("rto") and not u.schedule:
            draft["want"] = True

        if u.day_rejected and draft.get("date"):
            draft.pop("date"), draft.pop("slot", None)
            draft["want"] = True
        if u.slot_rejected and u.slot_rejected == draft.get("slot"):
            draft.pop("slot")
        booked = done.get("reattempt")
        same = booked and (u.day is None or u.day.isoformat() == booked["date"]) and (u.slot is None or u.slot == booked["slot"])
        if u.day_problem:
            note = self._say(conv, u.day_problem)
            draft["want"] = True
            if u.slot:
                draft["slot"] = u.slot
            if u.day_problem == "sunday":               # offer the next working day, else the last one before it
                days = allowed_days(now)
                after = [d for d in days if d > u.day_asked]
                if after or days:
                    draft["date"] = (after[0] if after else days[-1]).isoformat()
            else:
                draft.pop("date", None)
        elif (u.day or u.slot) and not same:
            if u.day:
                if u.day.isoformat() != draft.get("date") and not u.slot and asked == "confirm" and booked is None and draft.get("slot"):
                    pass                                 # "yes but on Friday": keep the slot they already chose
                draft["date"] = u.day.isoformat()
            elif not draft.get("date") and booked:
                draft["date"] = booked["date"]           # "make it evening instead" after booking
            if u.slot:
                draft["slot"] = u.slot
            elif booked and not draft.get("slot"):
                draft["slot"] = booked["slot"]
        if u.any_slot and draft.get("date") and not draft.get("slot"):
            draft["slot"] = slots_for(date.fromisoformat(draft["date"]), now)[0]
        if draft.get("date") and draft.get("slot") and draft["slot"] not in slots_for(date.fromisoformat(draft["date"]), now):
            draft.pop("slot")                            # today's slot is already over
            note = self._say(conv, "past")
            if not slots_for(date.fromisoformat(draft["date"]), now):
                draft.pop("date")
        return note

    async def _next(self, conv: dict) -> list[str]:
        """Ask for whatever is missing, or read the draft back."""
        st = conv["state"]
        draft, done = st["draft"], st["done"]
        cfg = brand_config(conv["brand"])

        def ask(what: str, lead: str = "") -> list[str]:
            st["asked"] = what
            conv["status"] = "confirming" if what == "confirm" else "waiting"
            return [f"{lead} {self._question(conv)}".strip()]

        wants = {"rto": draft.get("rto"), "address": draft.get("address"), "prepaid": draft.get("prepaid"), "reattempt": draft.get("date")}
        blocked = [k for k, v in wants.items() if v and k not in cfg["allowed_actions"]]
        if blocked:
            return self._handoff(conv, f"brand policy does not allow the agent to do: {', '.join(blocked)}")
        if draft.get("rto"):
            return ask("confirm")

        a = draft.get("address")
        if a:
            pin = a.get("pincode")
            if pin and not a.get("pin_ok"):
                problem = await self._pincode_problem(conv, pin)
                if problem:
                    a.pop("pincode")
                    self.db.event(conv, "PINCODE_REJECTED", f"{pin}: {problem}")
                    st["bad_pins"] = st.get("bad_pins", 0) + 1
                    if st["bad_pins"] >= 4:
                        return self._handoff(conv, "no serviceable pincode after 4 tries")
                    st["asked"] = "pincode"
                    conv["status"] = "waiting"
                    return [self._say(conv, "bad_pincode" if problem == "invalid" else "unserviceable", pin=pin)]
                a["pin_ok"] = True
            current = conv["address"]
            if not a.get("line1"):
                # Only the pincode or landmark was wrong: keep the street the TMS already has, and read it back.
                if "house number" in (conv["remark"] or "").lower() or not has_house_number(current.get("line1", "")):
                    return ask("line1")
                a["line1"] = current["line1"]
            if not has_house_number(a["line1"]):
                return ask("line1")
            if "landmark" not in a:
                return ask("landmark")
            if not a.get("pincode"):
                return ask("pincode")
            a["city"] = city_for(a["pincode"], conv["city"] or "")
        elif conv["reason"] == "ADDRESS_ISSUE" and not done.get("address") and not draft.get("address_ok") and (draft.get("date") or draft.get("slot") or draft.get("want") or draft.get("prepaid")):
            st["asked"] = "address"
            conv["status"] = "waiting"
            return [self._say(conv, "ask_address_or_ok")]

        if draft.get("date") and not draft.get("slot"):
            return ask("time")
        if draft.get("slot") and not draft.get("date"):
            return ask("day")
        if a or draft.get("prepaid") or draft.get("date"):
            return ask("confirm")
        return ask("slot")

    async def _pincode_problem(self, conv: dict, pin: str) -> str | None:
        if len(pin) != 6 or pin[0] == "0":
            return "invalid"
        try:
            r = await self.tms_for(conv["tenant"]).pincode(pin)
        except TMSError:
            return "invalid"
        except TMSUnavailable:
            return None                                  # the address write itself still rejects a bad pincode
        return None if r.get("serviceable") else "invalid" if not r.get("valid", True) else "unserviceable"

    # ------------------------------------------------------------------ write-back
    async def _execute(self, conv: dict) -> list[str]:
        """The customer said yes to the read-back. Order matters: fix the address before booking the courier."""
        st = conv["state"]
        draft, done = st["draft"], st["done"]
        tms = self.tms_for(conv["tenant"])
        self.db.event(conv, "CUSTOMER_CONFIRMED", ", ".join(k for k in ("rto", "address", "prepaid", "date") if draft.get(k)).replace("date", "reattempt"))
        steps: list[tuple[str, dict]] = []
        if draft.get("rto"):
            steps.append(("rto", {"reason": f"Customer confirmed on chat: {'not ordered' if conv['remark'] == 'Customer says not ordered' else 'does not want the order'}"}))
        else:
            if draft.get("address"):
                steps.append(("address", {k: draft["address"].get(k) or "" for k in ("line1", "landmark", "city", "pincode")}))
            if draft.get("prepaid"):
                steps.append(("prepaid", {"mode": "prepaid"}))
            if draft.get("date"):
                payload = {"date": draft["date"], "slot": draft["slot"]}
                payload["note"] = "Confirmed by customer on chat" + (". Call before coming" if draft.get("call_first") else "")
                steps.append(("reattempt", payload))
        texts: list[str] = []
        for action, payload in steps:
            key = "date" if action == "reattempt" else action
            try:
                result = await self.outbox.write(conv, tms, action, payload)
            except WritePending:
                st["asked"] = None
                conv["outcome"] = conv["outcome"] or self._outcome(done)
                self._finish(conv, "ops", conv["outcome"], "TMS is not answering, the write is being retried")
                st["queued"] = [[a, p] for a, p in steps[[s[0] for s in steps].index(action) + 1:]]
                st["draft"] = {}
                return [" ".join([*texts, self._say(conv, "delayed")])]
            except WriteRejected as e:
                return await self._rejected(conv, action, e.code, texts)
            texts.append(self._applied(conv, action, payload, result))
            draft.pop(key, None)
        return self._settle(conv, texts)

    def _applied(self, conv: dict, action: str, payload: dict, result: dict) -> str:
        done = conv["state"]["done"]
        if action == "reattempt":
            done.pop("rto", None)
            done["reattempt"] = {"date": payload["date"], "slot": payload["slot"]}
            return self._say(conv, "done_reattempt", **self._when(conv, payload))
        if action == "rto":
            if done.pop("reattempt", None):
                self.db.event(conv, "CHECK_COURIER_RUN", "TMS keeps the old next_attempt after an RTO; make sure the courier does not go")
            done["rto"] = True
            return self._say(conv, "done_rto")
        if action == "address":
            if payload["city"] != (conv["city"] or ""):
                self.db.event(conv, "CITY_CHANGED", f"{conv['city']} to {payload['city']}: parcel needs re-routing")
            conv["address"], conv["city"] = dict(payload), payload["city"]
            self.db.save(conv, "address", "city")
            done["address"] = True
            return self._say(conv, "done_address")
        done["prepaid"] = result.get("payment_link") or True
        return self._say(conv, "done_prepaid", link=result.get("payment_link") or "")

    @staticmethod
    def _outcome(done: dict) -> str | None:
        return next((o for k, o in (("rto", "rto"), ("address", "address_update"), ("prepaid", "prepaid"), ("reattempt", "reattempt")) if done.get(k)), None)

    def _settle(self, conv: dict, texts: list[str]) -> list[str]:
        """After the writes: finished, or still needing a delivery slot (an address fix alone does not send a courier)."""
        st = conv["state"]
        done = st["done"]
        st["draft"], st["queued"] = {}, []
        if done.get("rto") or done.get("reattempt"):
            st["asked"] = None
            if done.get("reattempt") and not any(self._say(conv, "done_reattempt", **self._when(conv, done["reattempt"])) == t for t in texts):
                texts.append(self._say(conv, "still_booked", **self._when(conv, done["reattempt"])))
            self._finish(conv, "resolved", self._outcome(done))
        else:
            st["asked"] = "slot"
            conv["outcome"] = self._outcome(done)
            conv["status"] = "waiting"
            self.db.save(conv, "outcome", "status", "state")
            texts.append(self._question(conv))
        return [" ".join(texts)]

    async def _rejected(self, conv: dict, action: str, code: str, texts: list[str]) -> list[str]:
        st = conv["state"]
        draft = st["draft"]
        if code == "OPTED_OUT":                          # opted out through another channel: go silent
            self._finish(conv, "opted_out", "opt_out")
            return []
        lead = " ".join(texts)
        if code in ("BAD_DATE", "BAD_SLOT"):
            draft.pop("date", None), draft.pop("slot", None)
            st["asked"] = "slot"
            conv["status"] = "waiting"
            return [f"{lead} {self._say(conv, 'far')} {self._question(conv)}".strip()]
        if code in ("BAD_PINCODE", "NOT_SERVICEABLE"):
            pin = draft["address"].pop("pincode")
            draft["address"].pop("pin_ok", None)
            st["asked"] = "pincode"
            conv["status"] = "waiting"
            return [self._say(conv, "bad_pincode" if code == "BAD_PINCODE" else "unserviceable", pin=pin)]
        if code == "BAD_ADDRESS":
            draft["address"].pop("line1", None)
            st["asked"] = "line1"
            conv["status"] = "waiting"
            return [self._question(conv)]
        return ([lead] if lead else []) + self._handoff(conv, f"TMS rejected {action}: {code}")

    # ------------------------------------------------------------------ background jobs
    async def retry_write(self, row: dict) -> None:
        """Finish a write that got no answer earlier, with its original key, then tell the customer."""
        async with self.locks[row["conv"]]:
            row = self.db.one("SELECT * FROM outbox WHERE id=? AND status='pending'", row["id"])
            conv = self.db.conversation(row["conv"]) if row else None
            if not conv:
                return
            tms = self.tms_for(conv["tenant"])
            st = conv["state"]
            st.setdefault("draft", {}), st.setdefault("done", {})
            try:
                result = await self.outbox.send(conv, tms, row, background=True)
                texts = []
                if row["action"] != "opt_out":
                    texts.append(self._applied(conv, row["action"], json.loads(row["payload"]), result))
                    while st.get("queued"):
                        action, payload = st["queued"].pop(0)
                        texts.append(self._applied(conv, action, payload, await self.outbox.write(conv, tms, action, payload)))
            except WritePending:
                self.db.save(conv, "state")
                return
            except WriteRejected as e:
                if conv["status"] != "opted_out":
                    self._finish(conv, "ops", None, f"TMS rejected {row['action']}: {e.code}")
                return
            if row["action"] == "opt_out" or conv["status"] == "opted_out":
                return
            texts = self._settle(conv, texts)
            if not conv["takeover"]:
                self._send(conv, texts)

    async def remind(self, cid: str) -> None:
        async with self.locks[cid]:
            conv = self.db.conversation(cid)
            if conv["status"] not in OPEN or conv["reminded_at"] or conv["takeover"]:
                return
            if quiet.active(self.clock()):
                return                                   # still due: it goes out when quiet hours end
            conv["reminded_at"] = iso()
            self.db.save(conv, "reminded_at")            # saved before sending: a crash may skip a reminder, never double it
            self._send(conv, [" ".join([self._say(conv, "reminder"), self._question(conv), self._say(conv, "stop_hint")])])
            self.db.event(conv, "REMINDER_SENT", "the only reminder")

    async def give_up(self, cid: str) -> None:
        async with self.locks[cid]:
            conv = self.db.conversation(cid)
            if conv["status"] not in OPEN or not conv["reminded_at"] or conv["takeover"]:
                return
            self._finish(conv, "ops", conv["outcome"] or (None if conv["last_customer_at"] else "no_reply"), "no reply after one reminder")
            self.db.event(conv, "HANDED_TO_OPS", "no reply after one reminder")

    # ------------------------------------------------------------------ desk actions
    async def desk_write(self, cid: str, action: str, payload: dict) -> str:
        async with self.locks[cid]:
            conv = self.db.conversation(cid)
            if conv["status"] == "opted_out":
                raise WriteRejected("OPTED_OUT")
            st = conv["state"]
            st.setdefault("done", {})
            if action == "reattempt" and st["done"].get("reattempt") == {k: payload[k] for k in ("date", "slot")}:
                return "already booked"                  # double click, or the agent got there first
            result = await self.outbox.write(conv, self.tms_for(conv["tenant"]), action, payload, actor="desk")
            text = self._applied(conv, action, payload, result)
            self._finish(conv, "resolved", self._outcome(st["done"]))
            self._send(conv, [text])
            return text

