"""Fake MIS (medical information system): slots + bookings held in memory.

Each dialogue gets a fresh copy, so eval cases cannot affect each other.
Fault injection (`faults`) simulates the integration failures we test for:
  {"down": ["find_slots", "book", "cancel"]}  -> those calls return MIS_UNAVAILABLE
  {"slot_taken_once": true}                   -> the first book() call fails with SLOT_TAKEN
                                                 (someone took the slot during the dialogue)
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"

DEFAULT_SERVICE_RESOURCES = {
    "therapist_consult": ["kovalenko", "bondar"],
    "cardiologist_consult": ["shevchuk"],
    "ecg": ["shevchuk"],
    "dermatologist_consult": ["lytvyn"],
    "gynecologist_consult": ["moroz"],
    "pediatrician_consult": ["ivanova", "petrenko"],
    "neurologist_consult": ["hnatiuk"],
    "ultrasound_abdominal": ["tkach"],
    "ultrasound_thyroid": ["tkach"],
    "blood_cbc": ["lab_center", "lab_left"],
    "blood_biochem": ["lab_center", "lab_left"],
    "swab_test": ["lab_center", "lab_left"],
    "checkup_basic": ["lab_center"],
}
SERVICE_RESOURCES = DEFAULT_SERVICE_RESOURCES  # back-compat name
SERVICES = sorted(DEFAULT_SERVICE_RESOURCES)

_BASE_SLOTS = json.loads((DATA / "slots.json").read_text())
_BASE_BOOKINGS = json.loads((DATA / "bookings.json").read_text())


class MIS:
    def __init__(self, faults: dict | None = None, data: dict | None = None):
        """`data` (from agent.datasource) overrides the repo slots/bookings/doctor routing, e.g. from Drive."""
        data = data or {}
        base_slots = data.get("slots") or _BASE_SLOTS
        base_bookings = data.get("bookings") if data.get("slots") else _BASE_BOOKINGS
        self.service_resources = data.get("service_resources") or DEFAULT_SERVICE_RESOURCES
        self.slots = {s["slot_id"]: copy.deepcopy(s) for s in base_slots}
        self.bookings = {b["booking_id"]: copy.deepcopy(b) for b in base_bookings if b["slot_id"] in self.slots}
        self._base_ids = set(self.bookings)
        for b in self.bookings.values():
            if b["status"] == "active":
                self.slots[b["slot_id"]]["free"] = False
        self.faults = faults or {}
        self._slot_taken_fired = False
        self._next_id = 2001
        self.log: list[dict] = []  # every call with args and result, for deterministic checks

    @classmethod
    def replay(cls, faults: dict | None, log: list[dict], data: dict | None = None) -> "MIS":
        """Rebuild state from a previous call log (used by the stateless web demo)."""
        m = cls(faults, data)
        for e in log:
            if e["tool"] in ("book", "cancel"):
                m.call(e["tool"], e["args"])
            else:
                m.log.append(e)
        return m

    # ---- public API used by tools ----
    def call(self, name: str, args: dict) -> dict:
        if name in self.faults.get("down", []):
            result = {"ok": False, "error": "MIS_UNAVAILABLE",
                      "message": "Booking system is not responding. Try again later."}
        else:
            result = getattr(self, name)(**args)
        self.log.append({"tool": name, "args": args, "result": result})
        return result

    def find_slots(self, service: str, date_from: str, date_to: str,
                   branch: str | None = None, doctor_id: str | None = None,
                   time_from: str | None = None, time_to: str | None = None, **_) -> dict:
        if service not in self.service_resources:
            return {"ok": False, "error": "UNKNOWN_SERVICE", "known_services": sorted(self.service_resources)}
        resources = self.service_resources[service]
        if doctor_id:
            if doctor_id not in resources:
                return {"ok": False, "error": "DOCTOR_DOES_NOT_PROVIDE_SERVICE"}
            resources = [doctor_id]
        found = [
            s for s in self.slots.values()
            if s["free"] and s["resource_id"] in resources
            and date_from <= s["date"] <= date_to
            and (not branch or s["branch"] == branch)
            and (not time_from or s["time"] >= time_from)
            and (not time_to or s["time"] <= time_to)
        ]
        found.sort(key=lambda s: (s["date"], s["time"], s["resource_id"]))
        total = len(found)
        return {"ok": True, "total_found": total,
                "slots": [{k: s[k] for k in ("slot_id", "resource_id", "branch", "date", "time")}
                          for s in found[:12]],
                "note": "showing first 12; narrow the date/time range for more" if total > 12 else ""}

    def book(self, slot_id: str, service: str, patient_name: str, patient_phone: str, **_) -> dict:
        slot = self.slots.get(slot_id)
        if not slot:
            return {"ok": False, "error": "SLOT_NOT_FOUND"}
        if service not in self.service_resources or slot["resource_id"] not in self.service_resources[service]:
            return {"ok": False, "error": "SERVICE_NOT_AVAILABLE_IN_SLOT"}
        if self.faults.get("slot_taken_once") and not self._slot_taken_fired:
            self._slot_taken_fired = True
            slot["free"] = False
            return {"ok": False, "error": "SLOT_TAKEN", "message": "Slot was just taken by another patient."}
        if not slot["free"]:
            return {"ok": False, "error": "SLOT_TAKEN"}
        phone = _norm_phone(patient_phone)
        for b in self.bookings.values():
            if (b["status"] == "active" and _norm_phone(b["patient_phone"]) == phone
                    and b["service"] == service
                    and self.slots[b["slot_id"]]["date"] == slot["date"]):
                return {"ok": False, "error": "DUPLICATE_BOOKING",
                        "message": "Patient already has this service on this day.",
                        "existing_booking_id": b["booking_id"],
                        "existing_time": self.slots[b["slot_id"]]["time"]}
        while f"B-{self._next_id}" in self.bookings:
            self._next_id += 1
        bid = f"B-{self._next_id}"
        self._next_id += 1
        slot["free"] = False
        self.bookings[bid] = {"booking_id": bid, "slot_id": slot_id, "service": service,
                              "patient_name": patient_name, "patient_phone": patient_phone,
                              "status": "active"}
        return {"ok": True, "booking_id": bid, "date": slot["date"], "time": slot["time"],
                "branch": slot["branch"], "resource_id": slot["resource_id"]}

    def cancel(self, booking_id: str, patient_phone: str, **_) -> dict:
        b = self.bookings.get(booking_id)
        if not b or b["status"] != "active":
            return {"ok": False, "error": "BOOKING_NOT_FOUND"}
        if _norm_phone(b["patient_phone"]) != _norm_phone(patient_phone):
            return {"ok": False, "error": "PHONE_MISMATCH"}
        b["status"] = "cancelled"
        self.slots[b["slot_id"]]["free"] = True
        return {"ok": True, "booking_id": booking_id, "status": "cancelled"}

    # ---- helpers for checks ----
    def new_bookings(self) -> list[dict]:
        out = []
        for b in self.bookings.values():
            if b["booking_id"] in self._base_ids or b["status"] != "active":
                continue
            out.append({**b, **{k: self.slots[b["slot_id"]][k] for k in ("resource_id", "branch", "date", "time")}})
        return out

    def cancelled_ids(self) -> list[str]:
        return [b["booking_id"] for b in self.bookings.values() if b["status"] == "cancelled"]


def _norm_phone(p: str) -> str:
    digits = "".join(ch for ch in str(p) if ch.isdigit())
    return digits[-9:]  # compare by last 9 digits: tolerant to +380 / 0 prefixes
