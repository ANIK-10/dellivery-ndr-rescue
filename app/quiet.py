"""Quiet hours (IST): nothing we start ourselves reaches a customer at night.

Held during quiet hours: the first message to a new NDR, the one reminder, and desk voice calls. These wait in place
(NDRs stay in the queue, reminders stay due) and go out when the window ends.
Not held: answers to a customer who writes to us, a write the customer already confirmed (and its "done" message),
STOP, and what the desk does by hand (typed replies, bookings). A person who writes at 23:00 still gets an answer at 23:00.
"""
import re
from functools import lru_cache
from datetime import datetime, time, timedelta

from .config import IST, settings

Window = tuple[time, time]


@lru_cache(maxsize=8)
def parse(spec: str | None) -> Window | None:
    """'21:00-09:00' -> (21:00, 09:00). 'off', 'none' or an empty string -> None (no quiet hours)."""
    spec = (spec or "").strip().lower()
    if spec in ("", "off", "none", "0", "false", "no"):
        return None
    m = re.fullmatch(r"(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})", spec)
    if not m:
        raise ValueError(f"QUIET_HOURS must look like 21:00-09:00 or be 'off', got {spec!r}")
    h1, m1, h2, m2 = map(int, m.groups())
    if h1 > 23 or h2 > 23 or m1 > 59 or m2 > 59:
        raise ValueError(f"QUIET_HOURS has an impossible time: {spec!r}")
    start, end = time(h1, m1), time(h2, m2)
    return None if start == end else (start, end)


def window() -> Window | None:
    return parse(settings.quiet_hours)


def active(now: datetime, win: Window | None = None) -> bool:
    win = win if win is not None else window()
    if not win:
        return False
    t, (start, end) = now.astimezone(IST).time(), win
    return start <= t < end if start < end else t >= start or t < end   # the second form wraps past midnight


def ends_at(now: datetime, win: Window | None = None) -> datetime | None:
    """When the current quiet period ends, or None if we are not in one."""
    win = win if win is not None else window()
    if not active(now, win):
        return None
    local = now.astimezone(IST)
    end = local.replace(hour=win[1].hour, minute=win[1].minute, second=0, microsecond=0)
    return end if end > local else end + timedelta(days=1)


def label(win: Window | None = None) -> str:
    win = win if win is not None else window()
    return f"{win[0]:%H:%M}–{win[1]:%H:%M} IST" if win else "off"


def status(now: datetime) -> dict:
    end = ends_at(now)
    return {"window": label(), "on": window() is not None, "active": end is not None, "until": end.isoformat() if end else None}
