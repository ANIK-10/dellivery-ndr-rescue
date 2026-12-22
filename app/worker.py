"""Background jobs: NDR polling, first contact, one reminder, hand-off, and finishing unanswered TMS writes."""
import asyncio
import time
import json
import logging
from datetime import datetime, timedelta

from . import quiet
from .agent import Agent
from .config import now_utc, settings
from .db import DB, iso
from .pii import mask_phone
from .tms import TMSError, TMSUnavailable

log = logging.getLogger("worker")


class Worker:
    def __init__(self, db: DB, agent: Agent, tms_for, tenant: str | None):
        self.db, self.agent, self.tms_for, self.tenant = db, agent, tms_for, tenant
        self.tasks: list[asyncio.Task] = []
        self.sweep_page = 1

    def start(self) -> None:
        self.tasks.append(asyncio.create_task(self._every(10, self.tick)))
        if self.tenant and settings.poll_enabled:
            self.tasks.append(asyncio.create_task(self._every(settings.poll_interval_s, self.poll)))

    async def stop(self) -> None:
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def _every(self, seconds: float, job) -> None:
        while True:
            try:
                await job()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("background job %s failed; it will run again", job.__name__)
            await asyncio.sleep(seconds)

    # --- NDR intake --------------------------------------------------------
    def enqueue(self, tenant: str, ndr: dict) -> bool:
        ndr = json.loads(json.dumps(ndr))
        if ndr.get("customer"):
            ndr["customer"]["phone"] = mask_phone(ndr["customer"].get("phone"))   # the web chat does not need the number
        return bool(self.db.x("INSERT INTO ndr_queue VALUES(?,?,?,?,?,'new') ON CONFLICT DO NOTHING",
                              tenant, ndr["awb"], json.dumps(ndr, ensure_ascii=False), ndr.get("attempted_at"), iso()))

    async def poll(self) -> None:
        """The webhook drops events, so polling is the source of truth. Each run reads the last page (where new NDRs
        are appended) and moves a rolling sweep forward, so every open NDR is seen again every few minutes."""
        tms = self.tms_for(self.tenant)
        try:
            first = await tms.ndr_page(1)
            pages = max(1, -(-first["total"] // 50))
            sweep = int(self.db.get("sweep_page", "1") or 1) if settings.serverless else self.sweep_page
            todo = {pages, *(((sweep + i - 1) % pages) + 1 for i in range(3))} - {1}
            bodies = [first] + [await tms.ndr_page(p) for p in sorted(todo)]
            self.sweep_page = (sweep + 2) % pages + 1
            if settings.serverless:            # the next tick may run in another process
                self.db.set("sweep_page", self.sweep_page)
        except (TMSUnavailable, TMSError) as e:
            log.warning("poll skipped: %s", e)
            return
        new = sum(self.enqueue(self.tenant, n) for b in bodies for n in b["data"])
        self.db.set("last_poll", iso())
        if new:
            log.info("poll found %d new NDRs", new)
        await self.contact(settings.max_new_per_poll)

    async def contact(self, limit: int) -> None:
        """Newest failures first: they are the ones we can still reach within 30 minutes."""
        if quiet.active(self.agent.clock()):
            return          # NDRs stay queued; the first messages go out when quiet hours end
        for row in self.db.q("SELECT * FROM ndr_queue WHERE tenant=? AND state='new' ORDER BY attempted_at DESC LIMIT ?", self.tenant, limit):
            try:
                await self.agent.start(row["tenant"], row["awb"], "live", json.loads(row["ndr"]))
            except (TMSUnavailable, TMSError) as e:
                log.warning("first contact postponed: %s", e)
                return
            self.db.x("UPDATE ndr_queue SET state='started' WHERE tenant=? AND awb=?", row["tenant"], row["awb"])

    # --- one round, for hosts without an always-on process --------------------
    def lease(self, seconds: float) -> bool:
        """Only one round at a time, across every process: the first to move the lease forward wins."""
        now = time.time()
        if self.db.x("UPDATE kv SET v=? WHERE k='tick_lease' AND CAST(v AS REAL)<?", str(now + seconds), now):
            return True
        return bool(self.db.x("INSERT INTO kv VALUES('tick_lease', ?) ON CONFLICT(k) DO NOTHING", str(now + seconds)))

    async def round(self) -> dict:
        """What the loops do, once: timers and pending TMS writes, then a poll when one is due."""
        if not self.lease(55):
            return {"ran": False, "why": "another round is running"}
        done = {"ran": True, "polled": False}
        try:
            await self.tick()
            last = self.db.get("last_poll")
            due = not last or (now_utc() - datetime.fromisoformat(last)).total_seconds() >= settings.poll_interval_s
            if self.tenant and settings.poll_enabled and due:
                await self.poll()
                done["polled"] = True
            self.db.set("last_tick", iso())
        finally:
            self.db.x("UPDATE kv SET v='0' WHERE k='tick_lease'")
        return done

    # --- timers ------------------------------------------------------------
    async def tick(self) -> None:
        now = now_utc()
        remind_before = (now - timedelta(minutes=settings.reminder_after_min)).isoformat(timespec="milliseconds")
        give_up_before = (now - timedelta(minutes=settings.handoff_after_min)).isoformat(timespec="milliseconds")
        idle = "MAX(COALESCE(last_agent_at,''), COALESCE(last_customer_at,''))"
        if not quiet.active(self.agent.clock()):    # due reminders wait for the morning
            for r in self.db.q(f"SELECT id FROM conversations WHERE status IN ('waiting','confirming') AND takeover=0 AND reminded_at IS NULL AND {idle}<? LIMIT 200", remind_before):
                await self.agent.remind(r["id"])
        for r in self.db.q(f"SELECT id FROM conversations WHERE status IN ('waiting','confirming') AND takeover=0 AND reminded_at IS NOT NULL AND {idle}<? LIMIT 200", give_up_before):
            await self.agent.give_up(r["id"])
        await self.flush_outbox()

    async def flush_outbox(self) -> None:
        for r in self.db.q("SELECT * FROM outbox WHERE status='pending' ORDER BY created_at LIMIT 20"):
            age = (now_utc() - datetime.fromisoformat(r["created_at"])).total_seconds()
            if age > 86400 and r["action"] != "opt_out":
                self.db.x("UPDATE outbox SET status='failed', error='EXPIRED', done_at=? WHERE id=?", iso(), r["id"])
                continue
            await self.agent.retry_write(r)
