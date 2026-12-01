"""Generate data/slots.json: a fake MIS schedule for one week (Mon 7 – Sat 12 Dec 2026).

Deterministic: running it twice gives the same file. Run: python data/generate_slots.py
"""
import hashlib
import json
from datetime import date, datetime, timedelta
from pathlib import Path

WEEK_START = date(2026, 12, 7)  # Monday
DAYS = 6  # Mon..Sat, Sunday closed

# resource_id: (branch, weekdays 0=Mon, weekday hours, saturday hours, step minutes)
RESOURCES = {
    "kovalenko": ("center", [0, 1, 2, 3, 4], (9, 17), None, 30),
    "bondar": ("left_bank", [0, 1, 2, 3, 4, 5], (9, 17), (9, 13), 30),
    "shevchuk": ("center", [0, 2, 4], (10, 16), None, 30),
    "lytvyn": ("left_bank", [1, 3, 5], (10, 17), (9, 13), 30),
    "moroz": ("center", [1, 3, 5], (9, 15), (9, 14), 30),
    "ivanova": ("center", [0, 1, 2, 3, 4], (9, 14), None, 30),
    "petrenko": ("left_bank", [0, 1, 2, 3, 4, 5], (10, 17), (9, 13), 30),
    "hnatiuk": ("center", [], (9, 15), None, 30),  # on leave
    "tkach": ("center", [0, 1, 2, 3, 4], (8, 18), None, 30),
    # Lab: slots all day (afternoon is meant for swabs only, MIS does not know that)
    "lab_center": ("center", [0, 1, 2, 3, 4, 5], (8, 17), (9, 14), 20),
    "lab_left": ("left_bank", [0, 1, 2, 3, 4, 5], (8, 17), (9, 13), 20),
}


def taken(slot_id: str) -> bool:
    """~30% of slots are already booked by other patients."""
    return int(hashlib.sha256(slot_id.encode()).hexdigest(), 16) % 10 < 3


def main() -> None:
    slots = []
    for rid, (branch, weekdays, hours, sat_hours, step) in RESOURCES.items():
        for d in range(DAYS):
            day = WEEK_START + timedelta(days=d)
            wd = day.weekday()
            if wd not in weekdays:
                continue
            start_h, end_h = sat_hours if (wd == 5 and sat_hours) else hours
            t = datetime(day.year, day.month, day.day, start_h)
            end = datetime(day.year, day.month, day.day, end_h)
            while t < end:
                sid = f"{rid}-{t:%m%d-%H%M}"
                slots.append({
                    "slot_id": sid,
                    "resource_id": rid,
                    "branch": branch,
                    "date": f"{t:%Y-%m-%d}",
                    "time": f"{t:%H:%M}",
                    "free": not taken(sid),
                })
                t += timedelta(minutes=step)
    out = Path(__file__).with_name("slots.json")
    out.write_text(json.dumps(slots, indent=1, ensure_ascii=False))
    print(f"wrote {len(slots)} slots to {out}")


if __name__ == "__main__":
    main()
