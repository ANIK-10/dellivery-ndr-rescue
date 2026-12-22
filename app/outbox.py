"""Write-back outbox. Every TMS write is stored with its key BEFORE it is sent, so a crash, a lost response or a
retry hours later always reuses the same key and cannot book a second attempt."""
import json
import logging
import uuid

from .db import DB, iso
from .pii import mask
from .tms import TMSClient, TMSError, TMSUnavailable, matches

log = logging.getLogger("outbox")


class WriteRejected(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class WritePending(Exception):
    """The TMS gave no definite answer. The intent is stored and the worker will finish it."""


class Outbox:
    def __init__(self, db: DB):
        self.db = db

    async def write(self, conv: dict, tms: TMSClient, action: str, payload: dict, actor: str = "agent") -> dict:
        body = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        row = None
        for r in self.db.q("SELECT * FROM outbox WHERE conv=? AND status='pending'", conv["id"]):
            if r["action"] == action and r["payload"] == body:
                row = r  # same intent, still unanswered: resend with the same key
            elif action in ("reattempt", "rto") and r["action"] in ("reattempt", "rto") or r["action"] == action:
                # The customer changed their mind; the old intent must never land after the new one.
                self.db.x("UPDATE outbox SET status='superseded' WHERE id=?", r["id"])
        if row is None:
            oid = uuid.uuid4().hex
            self.db.x("INSERT INTO outbox(id,conv,awb,action,payload,idem_key,status,created_at) VALUES(?,?,?,?,?,?,'pending',?)",
                      oid, conv["id"], conv["awb"], action, body, f"ndr-{conv['awb']}-{action}-{oid}", iso())
            row = self.db.one("SELECT * FROM outbox WHERE id=?", oid)
            self.db.event(conv, "WRITE_REQUESTED", f"{action} by {actor}")
        return await self.send(conv, tms, row)

    async def send(self, conv: dict, tms: TMSClient, row: dict, **kw) -> dict:
        action, payload = row["action"], json.loads(row["payload"])
        self.db.x("UPDATE outbox SET attempts=attempts+1 WHERE id=?", row["id"])
        try:
            result = await tms.write(conv["awb"], action, payload, row["idem_key"], **kw)
            if not matches(action, payload, result, conv["awb"]):
                # 200 but not our booking. Look at the real shipment before believing anything.
                result = await tms.shipment(conv["awb"], **kw)
                if not matches(action, payload, result, conv["awb"]):
                    self._finish(row, "failed", error="STATE_MISMATCH")
                    self.db.event(conv, "WRITE_FAILED", f"{action}: TMS state does not match the request")
                    raise WriteRejected("STATE_MISMATCH")
        except TMSError as e:
            self._finish(row, "failed", error=e.code)
            self.db.event(conv, "WRITE_REJECTED", f"{action}: {e.code}")
            raise WriteRejected(e.code) from e
        except TMSUnavailable as e:
            self.db.x("UPDATE outbox SET error=? WHERE id=?", mask(str(e)), row["id"])
            self.db.event(conv, "WRITE_DELAYED", f"{action}: no answer from the TMS, will retry with the same key")
            raise WritePending(action) from e
        self._finish(row, "done", result=result)
        detail = {"reattempt": lambda: f"{payload['date']} {payload['slot']}", "address": lambda: f"pincode {payload['pincode']}, {payload.get('city', '')}",
                  "prepaid": lambda: "payment link issued", "rto": lambda: payload["reason"], "opt_out": lambda: ""}[action]()
        kind = {"reattempt": "REATTEMPT_SCHEDULED", "address": "ADDRESS_UPDATED", "prepaid": "PAYMENT_LINK_SENT",
                "rto": "RTO_CONFIRMED", "opt_out": "CUSTOMER_OPTED_OUT"}[action]
        self.db.event(conv, kind, detail)
        return result

    def _finish(self, row: dict, status: str, error: str | None = None, result: dict | None = None) -> None:
        self.db.x("UPDATE outbox SET status=?, error=?, result=?, done_at=? WHERE id=?", status, error,
                  json.dumps({k: (result or {}).get(k) for k in ("status", "next_attempt", "payment_mode")}) if result else None, iso(), row["id"])
