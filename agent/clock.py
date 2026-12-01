"""What "today" is.

Evals and offline tests use a fixed clock (Mon 7 Dec 2026, 09:00) so expected dates stay deterministic.
The web demo runs on the real Kyiv date and time: the one-week template schedule (repo or Drive) is
moved onto the current and following weeks, weekdays preserved, and slots already in the past are dropped.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

KYIV = ZoneInfo("Europe/Kyiv")
FIXED_NOW = datetime(2026, 12, 7, 9, 0)
WEEKS_AHEAD = 3  # template week copied onto this many weeks, starting with the current one


def live_now() -> datetime:
    """Current Kyiv wall-clock time, naive, to the minute."""
    return datetime.now(KYIV).replace(tzinfo=None, second=0, microsecond=0)


def today_text(now: datetime) -> str:
    return f"{now:%A}, {now.day} {now:%B %Y}"  # e.g. "Tuesday, 1 December 2026"


def now_text(now: datetime) -> str:
    return f"{now:%H:%M}"


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def shift_to_live(data: dict, now: datetime) -> dict:
    """Copy of `data` with slots moved onto real weeks starting from the current one.

    Slot ids are rebuilt as <resource>-<MMDD>-<HHMM> (unique per resource/date/time). Existing bookings
    move to the first future copy of their slot, so B-1001… stay cancellable in the demo.
    """
    slots = data["slots"]
    if not slots:
        return data
    tpl_monday = _monday(min(date.fromisoformat(s["date"]) for s in slots))
    base = _monday(now.date()) - tpl_monday
    now_key = (now.date().isoformat(), now_text(now))

    new_slots, copies = [], {}  # copies: template slot_id -> [new slot dicts], earliest first
    for k in range(WEEKS_AHEAD):
        shift = base + timedelta(weeks=k)
        for s in slots:
            d = date.fromisoformat(s["date"]) + shift
            if (d.isoformat(), s["time"]) <= now_key:
                continue  # already in the past
            ns = {**s, "date": d.isoformat(), "slot_id": f"{s['resource_id']}-{d:%m%d}-{s['time'].replace(':', '')}"}
            new_slots.append(ns)
            copies.setdefault(s["slot_id"], []).append(ns)

    new_bookings = []
    for b in data["bookings"]:
        target = (copies.get(b["slot_id"]) or [None])[0]
        if target:
            new_bookings.append({**b, "slot_id": target["slot_id"]})

    return {**data, "slots": new_slots, "bookings": new_bookings, "today": now.date().isoformat()}
