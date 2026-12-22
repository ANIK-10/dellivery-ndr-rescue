"""Offline stand-in for the TMS sandbox, copying the behaviour measured on the real one, plus fault injection.

lose_response: the write IS applied, then the connection drops. This is the case that causes double bookings.
"""
import json
import random
from datetime import date, datetime, timedelta

import httpx

UNSERVICEABLE = {"400001", "302001", "600001", "700001", "999999"}


class FakeTMS:
    def __init__(self, clock, error_rate: float = 0.0, lose_response: float = 0.0, seed: int = 1):
        self.clock, self.error_rate, self.lose_response = clock, error_rate, lose_response
        self.rng = random.Random(seed)
        self.ndrs: dict[str, dict] = {}
        self.ships: dict[str, dict] = {}
        self.keys: dict[str, dict] = {}
        self.down = False
        self.lose_next = 0                 # drop the response to the next N writes after applying them
        self.down_after_write = False      # apply one write, lose its response, then stay down
        self.writes_without_key = 0

    def add(self, awb: str, reason: str = "CUSTOMER_NOT_REACHABLE", lang: str | None = "en", brand: str = "Plum", city: str = "Mumbai",
            remark: str = "Phone switched off, no answer at door", line1: str = "108, Civil Lines", pincode: str = "400013", opted_out: bool = False) -> dict:
        address = {"line1": line1, "city": city, "pincode": pincode}
        self.ndrs[awb] = {"ndr_id": "N" + awb, "awb": awb, "brand": brand, "reason_code": reason, "courier_remark": remark, "attempt_no": 1,
                          "attempted_at": "2026-12-22T04:00:00.000Z", "payment_mode": "COD", "cod_amount": 399,
                          "customer": {"name": "Kavya Sharma", "phone": "9167021521", "preferred_language": lang}, "address": address, "items": [{"sku": "S1", "name": "Kurta", "qty": 1}]}
        self.ships[awb] = {"awb": awb, "brand": brand, "status": "NDR", "payment_mode": "COD", "cod_amount": 399, "address": dict(address), "next_attempt": None,
                           "payment_link": None, "opted_out": opted_out, "timeline": []}
        return self.ndrs[awb]

    def count(self, awb: str, event: str) -> int:
        return sum(e["event"] == event for e in self.ships[awb]["timeline"])

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    @staticmethod
    def _err(status: int, code: str) -> httpx.Response:
        return httpx.Response(status, json={"error": {"code": code, "message": code}})

    async def _handle(self, req: httpx.Request) -> httpx.Response:
        if self.down or self.rng.random() < self.error_rate:
            return self._err(500, "INTERNAL")
        parts = req.url.path.strip("/").split("/")
        if req.method == "GET":
            if parts[1] == "ndr":
                awb = req.url.params.get("awb")
                data = [self.ndrs[awb]] if awb in self.ndrs else [] if awb else list(self.ndrs.values())
                page, total = int(req.url.params.get("page", 1)), len(data)
                chunk = data[(page - 1) * 50:page * 50]
                return httpx.Response(200, json={"data": chunk, "page": page, "per_page": 50, "total": total, "next_page": page + 1 if page * 50 < total else None})
            if parts[1] == "pincodes":
                valid = len(parts[2]) == 6
                return httpx.Response(200, json={"pincode": parts[2], "valid": valid, "serviceable": valid and parts[2] not in UNSERVICEABLE})
            ship = self.ships.get(parts[2])
            return httpx.Response(200, json=ship) if ship else self._err(404, "NOT_FOUND")
        key = req.headers.get("idempotency-key")
        if not key:
            self.writes_without_key += 1
        elif key in self.keys:             # global per tenant, body not compared, exactly like the sandbox
            return httpx.Response(200, json=self.keys[key], headers={"idempotent-replay": "true"})
        ship, body = self.ships.get(parts[2]), json.loads(req.content or b"{}")
        if not ship:
            return self._err(404, "NOT_FOUND")
        if ship["opted_out"] and parts[3] != "opt-out":
            return self._err(409, "OPTED_OUT")
        event, detail = "", ""
        if parts[3] == "reattempt":
            today = self.clock().date()
            d = date.fromisoformat(body["date"])
            if not today <= d <= today + timedelta(days=3) or d.weekday() == 6:
                return self._err(422, "BAD_DATE")
            if body["slot"] not in ("morning", "afternoon", "evening"):
                return self._err(422, "BAD_SLOT")
            ship.update(status="REATTEMPT_SCHEDULED", next_attempt={"date": body["date"], "slot": body["slot"]})
            event, detail = "REATTEMPT_SCHEDULED", f"{body['date']} {body['slot']}"
        elif parts[3] == "address":
            if len(body.get("pincode", "")) != 6:
                return self._err(422, "BAD_PINCODE")
            if body["pincode"] in UNSERVICEABLE:
                return self._err(422, "NOT_SERVICEABLE")
            if len(body.get("line1", "")) < 5:
                return self._err(422, "BAD_ADDRESS")
            ship["address"] = {k: body.get(k) for k in ("line1", "landmark", "city", "pincode")}
            event = "ADDRESS_UPDATED"
        elif parts[3] == "payment-mode":
            ship.update(payment_mode="PREPAID_PENDING", payment_link=f"https://pay.dellivery.example/{parts[2]}")
            event = "PAYMENT_LINK_SENT"
        elif parts[3] == "rto":
            ship["status"] = "RTO_CONFIRMED"   # next_attempt is left as it was: the sandbox does that too
            event = "RTO_CONFIRMED"
        else:
            ship["opted_out"] = True
            event = "CUSTOMER_OPTED_OUT"
        ship["timeline"].append({"at": datetime.now().isoformat(), "event": event, "detail": detail})
        out = {k: v for k, v in json.loads(json.dumps(ship)).items() if k != "timeline"}
        if key:
            self.keys[key] = out
        if self.down_after_write:
            self.down, self.down_after_write = True, False
            raise httpx.ReadError("connection lost after the write was applied", request=req)
        if self.lose_next or self.rng.random() < self.lose_response:
            self.lose_next = max(0, self.lose_next - 1)
            raise httpx.ReadError("connection lost after the write was applied", request=req)
        return httpx.Response(200, json=out)
