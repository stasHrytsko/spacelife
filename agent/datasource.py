"""Where the clinic data comes from: Google Drive (live, for the web demo) or the repo (fixed, for evals).

The demo reads the clinic docs and sheets from a Google Drive folder, so an operator can edit a price,
a doctor or a slot in Google Sheets/Docs and the agent uses it within a minute. No Google credentials:
the files are shared as "Anyone with the link: Viewer" and fetched via their public export URLs.

- Docs  -> https://docs.google.com/document/d/<id>/export?format=md  (replaces kb/*.md)
- Sheets -> https://docs.google.com/spreadsheets/d/<id>/export?format=csv
    doctors  -> which doctor provides which service (MIS routing)
    slots    -> the MIS schedule (status free/booked)
    bookings -> existing bookings (cancel / reschedule / duplicate checks)
    patients -> patient registry (find_patient: e.g. is this child Dr. Ivanova's patient?)

Anything that fails to load or parse falls back to the repo copy, per item, and the status says so.
Evals always use the repo (DATA_SOURCE=repo) so expected results stay deterministic.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "data" / "drive.json"
TTL = 60  # seconds

_lock = threading.Lock()
_cache: dict = {"at": 0.0, "data": None}


def _repo_kb() -> dict[str, str]:
    return {p.name: p.read_text() for p in sorted((ROOT / "kb").glob("*.md"))}


def repo_data() -> dict:
    from .mis import DEFAULT_SERVICE_RESOURCES  # local import: mis imports nothing from here
    return {
        "kb": _repo_kb(),
        "slots": json.loads((ROOT / "data" / "slots.json").read_text()),
        "bookings": json.loads((ROOT / "data" / "bookings.json").read_text()),
        "patients": json.loads((ROOT / "data" / "patients.json").read_text()),
        "service_resources": DEFAULT_SERVICE_RESOURCES,
        "source": {k: "repo" for k in ("kb", "doctors", "slots", "bookings", "patients")},
        "folder_url": None,
        "errors": [],
    }


# ---------- parsing (pure functions, tested offline) ----------

def _norm_time(v: str) -> str:
    m = re.match(r"^\s*(\d{1,2}):(\d{2})", v or "")
    if not m:
        raise ValueError(f"bad time {v!r}")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _norm_date(v: str) -> str:
    v = (v or "").strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(v, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    raise ValueError(f"bad date {v!r}")


def _branch(v: str) -> str:
    v = (v or "").lower()
    if "left" in v or "лів" in v or "лев" in v:
        return "left_bank"
    return "center"


def _rows(text: str) -> list[dict]:
    return [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
            for r in csv.DictReader(io.StringIO(text.lstrip("﻿")))]


def parse_doctors(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for r in _rows(text):
        did = r.get("doctor_id")
        if not did:
            continue
        for svc in re.split(r"[,;\s]+", r.get("services", "")):
            if svc:
                out.setdefault(svc, []).append(did)
    if not out:
        raise ValueError("no doctors with services")
    return out


def parse_slots(text: str) -> list[dict]:
    out = []
    for r in _rows(text):
        if not r.get("doctor_id") or not r.get("date"):
            continue
        date, tm, rid = _norm_date(r["date"]), _norm_time(r.get("time", "")), r["doctor_id"]
        sid = r.get("slot_id") or f"{rid}-{date[5:7]}{date[8:10]}-{tm.replace(':', '')}"
        out.append({"slot_id": sid, "resource_id": rid, "branch": _branch(r.get("branch", "")),
                    "date": date, "time": tm, "free": r.get("status", "").lower() in ("free", "вільно", "свободно")})
    if not out:
        raise ValueError("no slots")
    return out


def parse_bookings(text: str, slot_ids: set[str]) -> list[dict]:
    out = []
    for r in _rows(text):
        if not r.get("booking_id"):
            continue
        if r.get("slot_id") not in slot_ids:
            continue  # a booking on a slot that is not in the schedule cannot be honoured; skip it
        out.append({"booking_id": r["booking_id"], "slot_id": r["slot_id"], "service": r.get("service", ""),
                    "patient_name": r.get("patient_name", ""), "patient_phone": r.get("patient_phone", ""),
                    "status": (r.get("status") or "active").lower()})
    return out


def parse_patients(text: str) -> list[dict]:
    out = [{"patient_id": r.get("patient_id", ""), "full_name": r.get("full_name", ""),
            "birth_date": _norm_date(r["birth_date"]) if r.get("birth_date") else "",
            "phone": r.get("phone", ""), "pediatrician": r.get("pediatrician", "").lower(), "notes": r.get("notes", "")}
           for r in _rows(text) if r.get("full_name") and r.get("phone")]
    if not out:
        raise ValueError("no patients")
    return out


# ---------- fetching ----------

def _fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "spacelife-demo/1.0"})
    with urllib.request.urlopen(req, timeout=6) as r:
        body = r.read().decode("utf-8")
        ctype = r.headers.get("Content-Type", "")
    if "text/html" in ctype or body.lstrip().lower().startswith("<!doctype html"):
        raise ValueError("got a Google sign-in page: the file is not shared as 'Anyone with the link'")
    return body


def _doc_url(fid: str) -> str:
    return f"https://docs.google.com/document/d/{fid}/export?format=md"


def _sheet_url(fid: str) -> str:
    return f"https://docs.google.com/spreadsheets/d/{fid}/export?format=csv"


def drive_data(cfg: dict, fetch=_fetch) -> dict:
    data = repo_data()
    data["folder_url"] = cfg.get("folder_url")
    errors = data["errors"]

    kb = {}
    for name, fid in cfg.get("kb", {}).items():
        try:
            kb[name] = fetch(_doc_url(fid))
        except Exception as e:  # noqa: BLE001 - any failure means fall back
            errors.append(f"kb {name}: {e}")
    if kb and len(kb) == len(cfg.get("kb", {})):
        data["kb"], data["source"]["kb"] = kb, "drive"

    try:
        data["service_resources"] = parse_doctors(fetch(_sheet_url(cfg["doctors"])))
        data["source"]["doctors"] = "drive"
    except Exception as e:  # noqa: BLE001
        errors.append(f"doctors: {e}")
    try:
        data["slots"] = parse_slots(fetch(_sheet_url(cfg["slots"])))
        data["source"]["slots"] = "drive"
    except Exception as e:  # noqa: BLE001
        errors.append(f"slots: {e}")
    try:
        data["bookings"] = parse_bookings(fetch(_sheet_url(cfg["bookings"])), {s["slot_id"] for s in data["slots"]})
        data["source"]["bookings"] = "drive"
    except Exception as e:  # noqa: BLE001
        errors.append(f"bookings: {e}")
    if cfg.get("patients"):
        try:
            data["patients"] = parse_patients(fetch(_sheet_url(cfg["patients"])))
            data["source"]["patients"] = "drive"
        except Exception as e:  # noqa: BLE001
            errors.append(f"patients: {e}")
    if data["source"]["bookings"] == "repo":  # repo bookings must point at slots that exist
        ids = {s["slot_id"] for s in data["slots"]}
        data["bookings"] = [b for b in data["bookings"] if b["slot_id"] in ids]
    return data


def sheets_data(force: bool = False) -> dict:
    """Live Google Sheets through the Apps Script bridge (agent/sheets_mis.py). Real dates, real writes."""
    from . import sheets_mis
    d = sheets_mis.fetch_data(force=force)
    data = repo_data()
    data.update(slots=d["slots"], bookings=d["bookings"], patients=d["patients"],
                service_resources=d.get("service_resources") or data["service_resources"], live=True)
    data["source"] = {k: "sheets" for k in ("doctors", "slots", "bookings", "patients")}
    kb = d.get("kb") or {}
    if kb and set(kb) == set(data["kb"]):
        data["kb"], data["source"]["kb"] = kb, "sheets"
    else:
        data["source"]["kb"] = "repo"
        data["errors"] += d.get("kb_errors") or []
    if CONFIG.exists():
        data["folder_url"] = json.loads(CONFIG.read_text()).get("folder_url")
    return data


def get_data(force: bool = False) -> dict:
    """Clinic data for the demo: live Sheets (if the bridge is configured), else Drive exports, else the repo."""
    if os.getenv("DATA_SOURCE", "drive") == "repo":
        return repo_data()
    from . import sheets_mis
    if sheets_mis.configured():
        try:
            return sheets_data(force)
        except Exception as e:  # noqa: BLE001 - bridge down: keep the demo alive on the in-memory copy
            data = repo_data()
            data["errors"].append(f"sheets bridge: {type(e).__name__}: {e}")
            return data
    if not CONFIG.exists():
        return repo_data()
    with _lock:
        if force or not _cache["data"] or time.time() - _cache["at"] > TTL:
            _cache["data"] = drive_data(json.loads(CONFIG.read_text()))
            _cache["at"] = time.time()
        return _cache["data"]
