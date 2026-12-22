"""TMS client: rate limiting, retries with backoff, pagination, and writes that always carry an idempotency key.

Sandbox behaviour this is built around (found by probing, not in the docs):
  * The key is global per tenant and the body is NOT compared. Reusing a key with another date, or even another
    AWB, returns 200 with the OLD booking. So keys are never derived from data; one key = one stored intent,
    and every response is checked against what we asked for.
  * 4xx answers are not cached against the key; 200s are.
  * per_page is capped at 50 whatever you ask for.
"""
import asyncio
import logging
import random
import time
from collections import deque

import httpx

from .config import settings

log = logging.getLogger("tms")


class TMSError(Exception):
    """A definite answer from the TMS: the request was rejected and nothing was written."""

    def __init__(self, status: int, code: str, message: str = ""):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code = status, code


class TMSUnavailable(Exception):
    """No definite answer before the deadline. A write may or may not have happened."""


class RateLimiter:
    """Sliding one-minute window per key. Background callers get a smaller share than customer traffic."""

    def __init__(self, per_min: int, background_per_min: int, window: float = 60.0):
        self.per_min, self.background, self.window = per_min, min(background_per_min, per_min), window
        self.sent: deque[float] = deque()
        self.blocked_until = 0.0

    def _wait(self, background: bool) -> float:
        now = time.monotonic()
        while self.sent and now - self.sent[0] >= self.window:
            self.sent.popleft()
        if now < self.blocked_until:
            return self.blocked_until - now
        cap = self.background if background else self.per_min
        if len(self.sent) >= cap:
            return self.window - (now - self.sent[len(self.sent) - cap]) + 0.01
        return 0.0

    async def acquire(self, background: bool, deadline: float) -> None:
        while (wait := self._wait(background)) > 0:
            if time.monotonic() + wait > deadline:
                raise TMSUnavailable("rate limit budget exhausted before the deadline")
            await asyncio.sleep(wait)
        self.sent.append(time.monotonic())

    def block(self, seconds: float) -> None:
        self.blocked_until = max(self.blocked_until, time.monotonic() + seconds)


class TMSClient:
    def __init__(self, api_key: str, base_url: str | None = None, transport: httpx.AsyncBaseTransport | None = None,
                 per_min: int | None = None, backoff: float = 0.4):
        self.http = httpx.AsyncClient(base_url=base_url or settings.tms_base_url, transport=transport,
                                      headers={"Authorization": f"Bearer {api_key}"}, timeout=httpx.Timeout(15, connect=8))
        self.limiter = RateLimiter(per_min or settings.tms_rate_per_min, settings.tms_background_per_min)
        self.backoff = backoff
        self.stats = {"requests": 0, "retries": 0, "rate_limited": 0, "server_errors": 0, "network_errors": 0, "replays": 0}
        self._pincodes: dict[str, tuple[float, dict]] = {}

    async def close(self) -> None:
        await self.http.aclose()

    async def request(self, method: str, path: str, *, json: dict | None = None, params: dict | None = None,
                      idem_key: str | None = None, background: bool = False, deadline_s: float | None = None) -> dict:
        if method != "GET" and not idem_key:
            raise ValueError("TMS writes must carry an idempotency key")
        deadline = time.monotonic() + (deadline_s or settings.tms_deadline_s)
        headers = {"Idempotency-Key": idem_key} if idem_key else {}
        attempt = 0
        while True:
            await self.limiter.acquire(background, deadline)
            attempt += 1
            self.stats["requests"] += 1
            delay = None
            try:
                r = await self.http.request(method, path, json=json, params=params, headers=headers)
            except httpx.TransportError as e:
                # Includes "the write landed but the answer was lost": safe to resend, the key is the same.
                self.stats["network_errors"] += 1
                reason = type(e).__name__
            else:
                if r.status_code < 400:
                    if r.headers.get("idempotent-replay") == "true":
                        self.stats["replays"] += 1
                    try:
                        return r.json()
                    except ValueError:
                        reason = "unreadable body"
                elif r.status_code == 429:
                    self.stats["rate_limited"] += 1
                    try:
                        delay = float(r.headers.get("retry-after", 5)) + 0.25
                    except ValueError:
                        delay = 5.0
                    self.limiter.block(delay)
                    reason = "429"
                elif r.status_code >= 500 or r.status_code == 408:
                    self.stats["server_errors"] += 1
                    reason = str(r.status_code)
                else:
                    try:
                        err = r.json().get("error") or {}
                    except (ValueError, AttributeError):
                        err = {}
                    raise TMSError(r.status_code, err.get("code", "UNKNOWN"), err.get("message", ""))
            if delay is None:
                delay = min(self.backoff * 2 ** (attempt - 1), 8) * random.uniform(0.7, 1.3)
            if time.monotonic() + delay > deadline:
                raise TMSUnavailable(f"{method} gave no answer after {attempt} attempts, last: {reason}")
            self.stats["retries"] += 1
            log.info("tms retry %s %s after %s (attempt %d)", method, path, reason, attempt)
            await asyncio.sleep(delay)

    # --- reads -----------------------------------------------------------
    async def ndr_page(self, page: int, status: str = "open", background: bool = True) -> dict:
        return await self.request("GET", "/v1/ndr", params={"status": status, "page": page, "per_page": 50}, background=background)

    async def iter_ndrs(self, status: str = "open"):
        page: int | None = 1
        while page:
            body = await self.ndr_page(page, status)
            for ndr in body["data"]:
                yield ndr
            page = body.get("next_page")

    async def ndr(self, awb: str) -> dict | None:
        data = (await self.request("GET", "/v1/ndr", params={"awb": awb}))["data"]
        return next((n for n in data if n["awb"] == awb), None)

    async def shipment(self, awb: str, **kw) -> dict:
        return await self.request("GET", f"/v1/shipments/{awb}", **kw)

    async def pincode(self, pin: str) -> dict:
        hit = self._pincodes.get(pin)
        if hit and time.monotonic() - hit[0] < 3600:
            return hit[1]
        body = await self.request("GET", f"/v1/pincodes/{pin}")
        self._pincodes[pin] = (time.monotonic(), body)
        return body

    # --- writes ----------------------------------------------------------
    async def write(self, awb: str, action: str, payload: dict, idem_key: str, **kw) -> dict:
        path = {"reattempt": "reattempt", "address": "address", "prepaid": "payment-mode", "rto": "rto", "opt_out": "opt-out"}[action]
        return await self.request("POST", f"/v1/shipments/{awb}/{path}", json=payload, idem_key=idem_key, **kw)


def matches(action: str, payload: dict, shipment: dict, awb: str) -> bool:
    """Does this TMS shipment state show that the write we wanted is in place?"""
    if shipment.get("awb") != awb:
        return False
    if action == "reattempt":
        nxt = shipment.get("next_attempt") or {}
        return shipment.get("status") == "REATTEMPT_SCHEDULED" and (nxt.get("date"), nxt.get("slot")) == (payload["date"], payload["slot"])
    if action == "address":
        a = shipment.get("address") or {}
        return all((a.get(k) or "") == (payload.get(k) or "") for k in ("line1", "landmark", "pincode"))
    if action == "prepaid":
        return str(shipment.get("payment_mode", "")).upper().startswith("PREPAID")
    if action == "rto":
        return shipment.get("status") == "RTO_CONFIRMED"
    return bool(shipment.get("opted_out"))
