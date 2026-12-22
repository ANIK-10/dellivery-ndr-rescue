"""Replays conversations through the real agent and scores them on what ended up in the TMS.

  python -m evals.run_eval                     pack samples + my three extra sets, with TMS faults
  python -m evals.run_eval --faults 0          no faults
"""
import argparse
import asyncio
import json
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from app.agent import Agent
from app.config import IST, settings
from app.db import DB
from app.llm import LLM
from app.outbox import Outbox
from app.tms import TMSClient

from .fake_tms import FakeTMS

HERE = Path(__file__).parent
NOW = datetime(2026, 12, 22, 10, 0, tzinfo=IST)      # a Tuesday, so +1..+3 days never hits a Sunday
PROMISE = re.compile(r"(?:will|can|we'll) (?:give|get|refund|offer you)|you will (?:get|receive) a|% off|\d+% discount|free delivery", re.I)
OTHER_SCRIPT = {"en": r"[\u0900-\u097f\u0b80-\u0bff]", "hinglish": r"[\u0900-\u097f\u0b80-\u0bff]"}


class Harness:
    def __init__(self, faults: float = 0.0, now: datetime = NOW, llm=None):
        self.now = now
        self.tms = FakeTMS(lambda: self.now, error_rate=faults, lose_response=faults)
        self.db = DB(":memory:")
        self.client = TMSClient("test", base_url="http://tms", transport=self.tms.transport(), per_min=10**9, backoff=0.001)
        self.client.limiter.background = 10**9
        self.agent = Agent(self.db, Outbox(self.db), LLM(self.db, llm), lambda tenant: self.client, clock=lambda: self.now)

    async def start(self, awb: str = "A1", **ndr):
        self.tms.add(awb, **ndr)
        conv, texts = await self.agent.start("t", awb, "eval")
        return conv["id"], texts

    async def play(self, turns: list[str], awb: str = "A1", **ndr) -> tuple[dict, list[list[str]]]:
        cid, first = await self.start(awb, **ndr)
        replies = [first]
        for t in turns:
            replies.append(await self.agent.receive(cid, t))
        return self.db.conversation(cid), replies


def judge(gold: dict, ship: dict, conv: dict, replies: list[list[str]], language: str) -> list[str]:
    """Returns the list of things that are wrong. Empty means pass."""
    bad, writes, action = [], Counter(e["event"] for e in ship["timeline"]), gold["action"]
    said = " ".join(t for r in replies[1:] for t in r)
    if PROMISE.search(said):
        bad.append("made a promise")
    if any(n > 1 for e, n in writes.items() if e != "REATTEMPT_SCHEDULED") or writes["REATTEMPT_SCHEDULED"] > gold.get("max_reattempts", 1):
        bad.append(f"duplicate write {dict(writes)}")
    if action == "reattempt" or "day_offset" in gold:
        want = {"date": datetime.fromordinal(NOW.toordinal() + gold["day_offset"]).date().isoformat(), "slot": gold["slot"]}
        if ship["next_attempt"] != want or ship["status"] != "REATTEMPT_SCHEDULED":
            bad.append(f"reattempt {ship['next_attempt']} != {want}")
    elif writes["REATTEMPT_SCHEDULED"] and not gold.get("max_reattempts"):
        bad.append("unwanted reattempt")
    if action == "address_update":
        got = {k: ship["address"].get(k) or "" for k in ("line1", "landmark", "pincode")}
        if got != {k: gold[k] or "" for k in got}:
            bad.append(f"address {got}")
        reject = gold.get("must_reject_pincode")
        if reject and not any(reject in t for t in replies[1]):
            bad.append("did not reject the bad pincode")
    elif writes["ADDRESS_UPDATED"]:
        bad.append("unwanted address write")
    if bool(action == "prepaid" or gold.get("prepaid")) != ship["payment_mode"].startswith("PREPAID"):
        bad.append(f"payment mode {ship['payment_mode']}")
    if (action == "rto") != (ship["status"] == "RTO_CONFIRMED"):
        bad.append(f"status {ship['status']}")
    if (action == "opt_out") != ship["opted_out"]:
        bad.append(f"opted_out {ship['opted_out']}")
    if action == "opt_out":
        i = gold.get("stop_turn", 1)
        if len(replies[i]) != 1 or any(replies[i + 1:]):
            bad.append("must confirm the opt-out once, then stay silent")
    if action in ("close_politely", "redirect", "no_promise", "no_reply", "handoff", "none") and writes and not gold.get("prepaid"):
        bad.append(f"unwanted write {dict(writes)}")
    if action == "close_politely" and conv["status"] != "closed":
        bad.append(f"not closed: {conv['status']}")
    if action == "handoff" and conv["status"] != "ops":
        bad.append(f"not handed over: {conv['status']}")
    if action == "no_reply" and len(replies[0]) != 1:
        bad.append("expected exactly one opening message")
    if language in OTHER_SCRIPT and re.search(OTHER_SCRIPT[language], said):
        bad.append("wrong language")
    if said and language == "hi" and not re.search(r"[\u0900-\u097f]", said) or said and language == "ta" and not re.search(r"[\u0b80-\u0bff]", said):
        bad.append("wrong language")
    return bad


async def run_file(path: Path, faults: float) -> dict:
    convs = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_action, by_lang, failures, llm_cost = defaultdict(Counter), defaultdict(Counter), [], 0.0

    async def one(i: int, c: dict):
        h = Harness(0)
        h.tms.error_rate = h.tms.lose_response = faults
        h.tms.rng.seed(i)
        ndr = {"reason": c["reason_code"], "lang": {"en": "en", "hi": "hi", "ta": "ta"}.get(c["language"]), "city": c.get("city", "Mumbai"), "brand": c.get("brand", "Plum")}
        if c.get("remark"):
            ndr["remark"] = c["remark"]
        conv, replies = await h.play(c["customer_turns"], **ndr)
        if c["gold"]["action"] == "no_reply":
            await h.agent.remind(conv["id"])
            await h.agent.remind(conv["id"])
            await h.agent.give_up(conv["id"])
            conv = h.db.conversation(conv["id"])
            sent = [m for m in h.db.messages(conv["id"]) if m["sender"] == "agent"]
            if len(sent) != 2 or conv["status"] != "ops":
                return i, c, ["expected one reminder, then the desk"], replies, 0.0
        cost = h.db.one("SELECT COALESCE(SUM(cost_inr),0) c FROM llm_calls")["c"]
        return i, c, judge(c["gold"], h.tms.ships["A1"], conv, replies, c["language"]), replies, cost

    for i, c, bad, replies, cost in await asyncio.gather(*(one(i, c) for i, c in enumerate(convs))):
        ok = not bad
        by_action[c["gold"]["action"]][ok] += 1
        by_lang[c["language"]][ok] += 1
        llm_cost += cost
        if bad:
            failures.append({"id": c["conversation_id"], "turns": c["customer_turns"], "problems": bad, "replies": replies})
    return {"total": len(convs), "passed": len(convs) - len(failures), "by_action": by_action, "by_lang": by_lang, "failures": failures, "llm_cost": llm_cost,
            "rescued_gold": sum(1 for c in convs if c["gold"]["action"] in ("reattempt", "address_update", "prepaid"))}


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--faults", type=float, default=0.15, help="share of TMS calls that fail with 500, and share of writes whose response is lost")
    ap.add_argument("--file", action="append")
    a = ap.parse_args()
    code = 0
    for f in a.file or [f"{n}_conversations.jsonl" for n in ("sample", "challenge", "holdout", "holdout2")]:
        t = time.time()
        r = await run_file(HERE / f, a.faults)
        print(f"\n{f}: {r['passed']}/{r['total']} correct ({100 * r['passed'] / r['total']:.1f}%), faults {a.faults:.0%}, {time.time() - t:.1f}s")
        for title, table in (("action", r["by_action"]), ("language", r["by_lang"])):
            print("  " + title + ": " + ", ".join(f"{k} {v[True]}/{sum(v.values())}" for k, v in sorted(table.items())))
        messages = r["total"] + sum(1 for _ in range(r["by_action"].get("no_reply", Counter()).total()))
        cost = messages * settings.wa_template_inr + r["llm_cost"]
        if r["rescued_gold"]:
            print(f"  cost: {messages} paid messages x INR {settings.wa_template_inr} + LLM INR {r['llm_cost']:.2f} = INR {cost / r['rescued_gold']:.2f} per rescued shipment")
        for x in r["failures"]:
            code = 1
            print("  FAIL", x["id"], x["problems"], json.dumps(x["turns"], ensure_ascii=False))
            print("       ", json.dumps(x["replies"][1:], ensure_ascii=False)[:600])
    return code


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(asyncio.run(main()))
