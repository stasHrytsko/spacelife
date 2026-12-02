"""Live MIS on Google Sheets, through the Apps Script bridge in gas/Code.gs.

Reads (find_slots, find_patient, find_bookings) use a snapshot of the sheets fetched at the start of the request.
Writes (book, cancel) go to the script, which re-checks everything under a lock: if another visitor took the
slot a moment ago, book() returns SLOT_TAKEN, exactly like a real booking system would.

Env (Vercel): MIS_WEBAPP_URL, MIS_WEBAPP_TOKEN. Without them the demo falls back to the in-memory MIS.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request

from .mis import MIS

TTL = 20  # seconds; writes invalidate the cache of this instance immediately
MAX_BOOKINGS_PER_CHAT = 3  # keeps one visitor from filling the whole schedule

_lock = threading.Lock()
_cache: dict = {"at": 0.0, "data": None}


def _token() -> str:
    """Tolerant to copy-paste from the Apps Script log: line breaks, spaces, quotes, the 'MIS_WEBAPP_TOKEN =' prefix."""
    t = os.getenv("MIS_WEBAPP_TOKEN", "")
    t = re.sub(r"^\s*MIS_WEBAPP_TOKEN\s*=", "", t)
    t = re.sub(r"[\s'\"]+", "", t)
    m = re.search(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", t)  # setup() makes 64 hex chars; ignore anything copied around it
    return m.group(0) if m else t


def _url() -> str:
    return os.getenv("MIS_WEBAPP_URL", "").strip().strip("'\"")


def configured() -> bool:
    return bool(_url() and _token())


def call_script(action: str, args: dict | None = None, timeout: int = 25) -> dict:
    body = json.dumps({"token": _token(), "action": action, "args": args or {}}).encode()
    req = urllib.request.Request(_url(), data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:  # Apps Script answers via a 302 to googleusercontent
        text = r.read().decode("utf-8")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        raise ValueError("MIS bridge did not return JSON (is the web app deployed with access 'Anyone'?)")


def fetch_data(force: bool = False, call=call_script) -> dict:
    """Snapshot of the live sheets, cached for TTL seconds per server instance."""
    with _lock:
        if force or not _cache["data"] or time.time() - _cache["at"] > TTL:
            d = call("data")
            if not d.get("ok"):
                hint = f" (token length {len(_token())}, expected 64)" if d.get("error") == "UNAUTHORIZED" else ""
                raise ValueError(f"MIS bridge: {d.get('error')}{hint} {d.get('message', '')}".strip())
            _cache["data"], _cache["at"] = d, time.time()
        return _cache["data"]


def invalidate() -> None:
    with _lock:
        _cache["at"] = 0.0


class SheetsMIS(MIS):
    """Same tool API as the in-memory MIS; book/cancel are real writes to the Google Sheets."""

    live = True

    def __init__(self, faults: dict | None = None, data: dict | None = None, call=call_script):
        super().__init__(faults, data)
        self._call = call

    @classmethod
    def replay(cls, faults, log, data=None, call=call_script) -> "SheetsMIS":
        """Never re-run writes: they already happened in the sheet. Keep the log for the page counters,
        and apply this chat's earlier writes to the snapshot in case it is older than they are."""
        m = cls(faults, data, call=call)
        for e in log:
            m.log.append(e)
            r = e.get("result") or {}
            if not r.get("ok"):
                continue
            if e["tool"] == "book" and e["args"].get("slot_id") in m.slots:
                m.slots[e["args"]["slot_id"]]["free"] = False
                m.bookings.setdefault(r["booking_id"], {k: e["args"].get(k) for k in
                                      ("slot_id", "service", "patient_name", "patient_phone")}
                                      | {"booking_id": r["booking_id"], "status": "active"})
            if e["tool"] == "cancel":
                b = m.bookings.get(e["args"].get("booking_id"))
                if b:
                    b["status"] = "cancelled"
        return m

    def book(self, slot_id: str, service: str, patient_name: str, patient_phone: str, **_) -> dict:
        if len(self.new_bookings()) >= MAX_BOOKINGS_PER_CHAT:
            return {"ok": False, "error": "DEMO_LIMIT",
                    "message": f"Demo limit: at most {MAX_BOOKINGS_PER_CHAT} bookings per conversation."}
        if service not in self.service_resources:
            return {"ok": False, "error": "UNKNOWN_SERVICE", "known_services": sorted(self.service_resources)}
        r = self._write("book", {"slot_id": slot_id, "service": service,
                                 "patient_name": patient_name, "patient_phone": patient_phone})
        if r.get("ok") or r.get("error") == "SLOT_TAKEN":
            if slot_id in self.slots:
                self.slots[slot_id]["free"] = False
        if r.get("ok") and slot_id in self.slots:
            self.bookings[r["booking_id"]] = {"booking_id": r["booking_id"], "slot_id": slot_id, "service": service,
                                              "patient_name": patient_name, "patient_phone": patient_phone,
                                              "status": "active"}
        return r

    def cancel(self, booking_id: str, patient_phone: str, **_) -> dict:
        r = self._write("cancel", {"booking_id": booking_id, "patient_phone": patient_phone})
        if r.get("ok"):
            b = self.bookings.get(booking_id)
            if b:
                b["status"] = "cancelled"
                if b["slot_id"] in self.slots:
                    self.slots[b["slot_id"]]["free"] = True
        return r

    def _write(self, action: str, args: dict) -> dict:
        try:
            r = self._call(action, args)
        except Exception as e:  # noqa: BLE001 - network or bridge failure is a MIS outage for the agent
            return {"ok": False, "error": "MIS_UNAVAILABLE", "message": f"Booking system is not responding ({type(e).__name__})."}
        invalidate()
        return r

    # page counters come from this chat's own log, not from the (shared) sheet
    def new_bookings(self) -> list[dict]:
        made, gone = {}, set(self.cancelled_ids())
        for e in self.log:
            r = e.get("result") or {}
            if e["tool"] == "book" and r.get("ok"):
                made[r["booking_id"]] = {"booking_id": r["booking_id"], "slot_id": e["args"].get("slot_id"),
                                         "service": e["args"].get("service"), "status": "active",
                                         **{k: r.get(k) for k in ("resource_id", "branch", "date", "time")}}
        return [b for k, b in made.items() if k not in gone]

    def cancelled_ids(self) -> list[str]:
        return [e["args"]["booking_id"] for e in self.log
                if e["tool"] == "cancel" and (e.get("result") or {}).get("ok")]
