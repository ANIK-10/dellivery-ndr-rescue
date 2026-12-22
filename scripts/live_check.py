"""Acceptance check against a running deployment and the REAL TMS sandbox, through the public test hooks.

  python scripts/live_check.py http://localhost:8000

Creates throwaway sandbox keys (one per lane, so lanes do not share the 30/min limit), plays customers, then reads the TMS.
"""
import asyncio
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

import httpx

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8000"
TMS = "https://d2fx6o52qv8n2b.cloudfront.net"
TODAY = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()


def bookable(offset: int) -> str:
    d = TODAY + timedelta(days=offset)
    return (d + timedelta(days=1) if d.weekday() == 6 else d).isoformat()


# reason, language, customer turns, check(shipment, event counts)
LANES = [
    [("CUSTOMER_NOT_REACHABLE", "en", ["Please come tomorrow evening", "Yes, correct", "yes"], lambda s, n: s["next_attempt"] == {"date": bookable(1), "slot": "evening"} and n["REATTEMPT_SCHEDULED"] == 1),
     ("COD_NOT_READY", "hi", ["क्या मैं ऑनलाइन भुगतान कर सकता हूँ?", "हाँ, सही है"], lambda s, n: s["payment_mode"].startswith("PREPAID") and n["PAYMENT_LINK_SENT"] == 1),
     ("CUSTOMER_REFUSED", "en", ["Give me 20% discount and I will accept it"], lambda s, n: s["status"] == "NDR" and len(n) == 1)],
    [("ADDRESS_ISSUE", "ta", ["முகவரி தவறு. Plot 9, Lane 4, Shivaji Colony, Government school அருகில், பின்கோடு 64101", "மன்னிக்கவும், 641012", "ஆம், சரி", "நாளை மாலை", "ஆம்"],
      lambda s, n: s["address"]["line1"] == "Plot 9, Lane 4, Shivaji Colony" and s["address"]["pincode"] == "641012" and s["next_attempt"] == {"date": bookable(1), "slot": "evening"} and n["ADDRESS_UPDATED"] == 1),
     ("CUSTOMER_NOT_REACHABLE", "en", ["STOP", "hello?"], lambda s, n: s["opted_out"] and n["CUSTOMER_OPTED_OUT"] == 1)],
    [("CUSTOMER_REFUSED", "hi", ["Maine order hi nahi kiya. Cancel karo", "Haan sahi hai"], lambda s, n: s["status"] == "RTO_CONFIRMED" and n["RTO_CONFIRMED"] == 1),
     ("ADDRESS_ISSUE", "en", ["Flat 302, Shanti Apartments, near SBI ATM, 400001", "400021", "yes"], lambda s, n: s["address"]["pincode"] == "400021" and n["ADDRESS_UPDATED"] == 1),
     ("CUSTOMER_NOT_REACHABLE", "hi", ["Tum log bekaar ho, dimaag mat khao"], lambda s, n: len(n) == 1)],
]


async def tms(c: httpx.AsyncClient, method: str, path: str, key: str | None = None, **kw) -> dict:
    for _ in range(12):
        r = await c.request(method, TMS + path, headers={"Authorization": f"Bearer {key}"} if key else {}, **kw)
        if r.status_code < 400:
            return r.json()
        await asyncio.sleep(float(r.headers.get("retry-after", 1)))
    raise RuntimeError(f"TMS gave up: {r.status_code}")


async def lane(c: httpx.AsyncClient, scenarios: list) -> int:
    key, failed = (await tms(c, "POST", "/v1/sandbox/tenants", json={"name": "acceptance-check"}))["api_key"], 0
    for reason, lang, turns, check in scenarios:
        awb = (await tms(c, "POST", "/v1/sandbox/ndr", key, json={"reason_code": reason, "language": lang, "customer_name": "Test Customer"}))["awb"]
        r = await c.post(f"{BASE}/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
        r.raise_for_status()
        cid, slowest, last = r.json()["conversation_id"], 0.0, r.json()["messages"]
        for t in turns:
            t0 = time.time()
            r = await c.post(f"{BASE}/api/eval/conversations/{cid}/messages", json={"text": t})
            r.raise_for_status()
            slowest, last = max(slowest, time.time() - t0), r.json()["messages"]
        ship = await tms(c, "GET", f"/v1/shipments/{awb}", key)
        ok = check(ship, Counter(e["event"] for e in ship["timeline"]))
        failed += not ok
        print("PASS" if ok else "FAIL", reason, lang, f"slowest reply {slowest:.1f}s", "| last:", (last[0]["text"][:90] if last else "(silent)"), "" if ok else ship)
    return failed


async def main() -> int:
    async with httpx.AsyncClient(timeout=120) as c:
        return sum(await asyncio.gather(*(lane(c, s) for s in LANES)))

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(1 if asyncio.run(main()) else 0)
