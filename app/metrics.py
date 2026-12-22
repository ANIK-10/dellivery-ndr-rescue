"""Pilot metrics. 'Rescued' means the customer agreed to a fix and the TMS has it. It is NOT 'delivered': the TMS
does not expose the result of the next run, so delivered % has to come from Dellivery's own reports."""
from datetime import datetime
from statistics import median

from .agent import RESCUED
from .config import settings
from .db import DB


def _minutes(a: str | None, b: str | None) -> float | None:
    if not a or not b:
        return None
    p = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))  # noqa: E731
    return (p(b) - p(a)).total_seconds() / 60


def compute(db: DB, source: str | None = None) -> dict:
    where, args = ("WHERE source=?", (source,)) if source else ("", ())
    rows, llm_rows, write_rows, poll_rows = db.batch(          # one round trip to the database
        (f"SELECT id,brand,reason,status,outcome,contacted_at,attempted_at,resolved_at,last_customer_at,reminded_at,takeover FROM conversations {where}", *args),
        ("SELECT conv,cost_inr FROM llm_calls",),
        ("SELECT status, COUNT(*) n FROM outbox GROUP BY status",),
        ("SELECT v FROM kv WHERE k='last_poll'",))
    contacted = [r for r in rows if r["contacted_at"]]
    n = len(contacted)
    rescued = [r for r in contacted if r["outcome"] in RESCUED]
    resolved = [r for r in contacted if r["status"] in ("resolved", "closed", "opted_out")]
    pct = lambda x, of: round(100 * x / of, 1) if of else None  # noqa: E731
    ttr = [m for r in contacted if r["status"] == "resolved" and (m := _minutes(r["contacted_at"], r["resolved_at"])) is not None]
    ttc = [m for r in contacted if (m := _minutes(r["attempted_at"], r["contacted_at"])) is not None]
    ids = {r["id"] for r in rows}
    llm = [c for c in llm_rows if c["conv"] in ids]
    llm_cost = sum(c["cost_inr"] or 0 for c in llm)
    paid_messages = n + sum(1 for r in contacted if r["reminded_at"])
    cost = llm_cost + paid_messages * settings.wa_template_inr

    def group(key: str) -> list[dict]:
        out = {}
        for r in contacted:
            g = out.setdefault(r[key], {"name": r[key], "contacted": 0, "rescued": 0, "rto": 0})
            g["contacted"] += 1
            g["rescued"] += r["outcome"] in RESCUED
            g["rto"] += r["outcome"] == "rto"
        return sorted(({**g, "rescued_pct": pct(g["rescued"], g["contacted"])} for g in out.values()), key=lambda g: -g["contacted"])

    outcomes: dict[str, int] = {}
    for r in contacted:
        k = r["outcome"] or ("needs_desk" if r["status"] == "ops" else "in_progress")
        outcomes[k] = outcomes.get(k, 0) + 1
    writes = {r["status"]: r["n"] for r in write_rows}
    return {
        "last_poll": poll_rows[0]["v"] if poll_rows else "",
        "contacted": n, "replied": sum(1 for r in contacted if r["last_customer_at"]), "replied_pct": pct(sum(1 for r in contacted if r["last_customer_at"]), n),
        "resolved": len(resolved), "resolved_pct": pct(len(resolved), n), "rescued": len(rescued), "rescued_pct": pct(len(rescued), n),
        "needs_desk": sum(1 for r in contacted if r["status"] == "ops"), "opted_out": sum(1 for r in contacted if r["status"] == "opted_out"),
        "median_minutes_to_resolve": round(median(ttr), 1) if ttr else None, "contacted_within_30_min_pct": pct(sum(m <= 30 for m in ttc), len(ttc)),
        "outcomes": outcomes, "by_reason": group("reason"), "by_brand": group("brand"),
        "cost_inr": round(cost, 2), "cost_per_rescued_inr": round(cost / len(rescued), 2) if rescued else None,
        "llm_calls": len(llm), "llm_cost_inr": round(llm_cost, 2), "wa_template_inr": settings.wa_template_inr, "writes": writes}
