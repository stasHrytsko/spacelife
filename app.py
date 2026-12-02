"""Web demo (Vercel entrypoint). Flask app: GET / serves the chat page, POST /api/chat runs one patient turn.

The backend is stateless: the browser keeps the conversation (API messages + MIS call log) and sends it
back each turn; the server rebuilds the fake MIS by replaying the log.

Env vars (set in Vercel → Project → Settings → Environment Variables):
  ANTHROPIC_API_KEY   required
  DEMO_ACCESS_CODE    optional; if set, the page asks for it (keeps strangers from spending your key)
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path

import anthropic
from flask import Flask, jsonify, request, send_file

import json

from agent.agent import BookingAgent
from agent.call import process_call
from agent.clock import live_now, now_text, shift_to_live
from agent.sheets_mis import SheetsMIS
from agent.datasource import CONFIG as DRIVE_CONFIG, get_data
from agent.mis import MIS
from agent.pricing import cost_usd

ROOT = Path(__file__).resolve().parent
app = Flask(__name__)

MODELS = ["claude-haiku-5-5", "claude-opus-5-5"]
SCENARIOS = {
    "normal": {},
    "mis_down": {"down": ["find_slots", "find_patient", "find_bookings", "book", "cancel"]},
    "slot_taken": {"slot_taken_once": True},
    "book_fails": {"down": ["book"]},
}
MAX_PATIENT_MESSAGES = 12


def live_data(force: bool = False, pinned: str | None = None):
    """Clinic data on the real Kyiv clock (evals use the fixed repo week instead).

    `pinned` is the conversation's start time ("YYYY-MM-DDTHH:MM", sent back by the page). Using it for every
    turn keeps the system prompt byte-identical within a conversation: the API binds thinking blocks to the
    system prompt, so a prompt whose clock moved by a minute would reject the earlier turns. It also keeps
    slot ids stable for the MIS replay and keeps the prompt cache warm.
    """
    live = live_now()
    now = live
    if pinned:
        try:
            p = datetime.strptime(pinned, "%Y-%m-%dT%H:%M")
            if live - timedelta(hours=6) <= p <= live + timedelta(minutes=5):
                now = p
        except ValueError:
            pass
    d = get_data(force=force)
    if d.get("live"):  # real dates already: just hide slots that are in the past
        key = (now.date().isoformat(), now_text(now))
        d = {**d, "slots": [s for s in d["slots"] if (s["date"], s["time"]) > key], "today": now.date().isoformat()}
        return d, now
    return shift_to_live(d, now), now


def make_mis(scenario: str, log: list, d: dict):
    """Live Google Sheets MIS when the bridge works, otherwise the in-memory one rebuilt from the chat log."""
    cls = SheetsMIS if d.get("live") else MIS
    return cls.replay(SCENARIOS[scenario], log, d)

def _strip_thinking(messages: list) -> list:
    """Earlier turns without thinking blocks (fallback if the API still refuses their signatures)."""
    out = []
    for m in messages:
        c = m.get("content")
        if m.get("role") == "assistant" and isinstance(c, list):
            c = [b for b in c if not (isinstance(b, dict) and b.get("type") in ("thinking", "redacted_thinking"))]
            if not c:
                continue
            m = {**m, "content": c}
        out.append(m)
    return out


def drive_links() -> dict:
    """Edit links to every Drive file, for the page (KB docs, sheets, folder)."""
    if not DRIVE_CONFIG.exists():
        return {}
    c = json.loads(DRIVE_CONFIG.read_text())
    doc = lambda i: f"https://docs.google.com/document/d/{i}/edit"
    sheet = lambda i: f"https://docs.google.com/spreadsheets/d/{i}/edit"
    out = {"folder": c.get("folder_url"), "kb": {k: doc(v) for k, v in c.get("kb", {}).items()}}
    for k in ("doctors", "slots", "bookings", "patients"):
        if c.get(k):
            out[k] = sheet(c[k])
    return out
MAX_CHARS = 800

ERRORS = {  # page language: uk (default) or en
    "code": {"uk": "Невірний або відсутній код доступу.", "en": "Wrong or missing access code."},
    "key": {"uk": "Живий агент зараз вимкнений. Схему роботи, тест-кейси й калькулятор можна подивитися вже зараз.",
            "en": "The live agent is switched off right now. The flow, test cases and calculator are all available."},
    "empty": {"uk": "Порожнє повідомлення.", "en": "Empty message."},
    "empty_call": {"uk": "Порожній транскрипт.", "en": "Empty transcript."},
    "limit": {"uk": f"Ліміт демо: {MAX_PATIENT_MESSAGES} повідомлень на розмову. Натисніть «Скинути».",
              "en": f"Demo limit: {MAX_PATIENT_MESSAGES} messages per conversation. Press Reset."},
    "api": {"uk": "Агент тимчасово недоступний. Спробуйте ще раз за хвилину.",
            "en": "The agent is temporarily unavailable. Please try again in a minute."},
}


def _err(key: str, body: dict) -> str:
    return ERRORS[key]["en" if body.get("lang") == "en" else "uk"]


@app.get("/")
def index():
    return send_file(ROOT / "web" / "index.html")


def _log_turn(body, channel, model, agent, cost):
    """One row per demo turn in the "logs" sheet (via the Apps Script bridge). Never breaks the reply."""
    from agent import sheets_mis
    if not sheets_mis.configured():
        return
    u = agent.usage
    names = {e.get("name") for e in agent.transcript if e.get("role") == "tool"}
    outcome = "booked" if agent.mis.new_bookings() else "handoff" if "handoff_to_human" in names else "other"
    try:
        sheets_mis.call_script("log", {
            "dialogue_id": str(body.get("dialogue_id") or f"call-{datetime.now().timestamp():.0f}")[:40],
            "channel": channel, "model": model,
            "turn": sum(1 for m in (body.get("messages") or []) if m.get("role") == "user" and isinstance(m.get("content"), str)) + 1,
            "input_tokens": u["input_tokens"], "output_tokens": u["output_tokens"],
            "cache_read_tokens": u["cache_read_input_tokens"], "cache_write_tokens": u["cache_creation_input_tokens"],
            "cost_usd": round(cost, 6), "outcome": outcome}, timeout=8)
    except Exception:  # noqa: BLE001 - logging is best effort
        pass


@app.get("/api/dialog-stats")
def dialog_stats():
    """Per-dialogue real cost from the "logs" sheet, for the calculator. Empty when the bridge is not set up."""
    from agent import sheets_mis
    if not sheets_mis.configured():
        return jsonify(ok=False, reason="bridge", dialogues=[])
    try:
        j = sheets_mis.call_script("logstats", timeout=12)
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, reason=type(e).__name__, dialogues=[])
    if not j.get("ok"):
        return jsonify(ok=False, reason=j.get("error", "error"), dialogues=[])
    return jsonify(ok=True, dialogues=j.get("dialogues", []))


@app.get("/calc")
def calc_page():
    """Cost per booking calculator: agent vs administrator (all numbers typed by the user, computed in the browser)."""
    return send_file(ROOT / "web" / "calc.html")


def _tokens(agent) -> dict | None:
    """Per-turn token breakdown; anything not from the agent's own calls (call extraction) goes to 'extract'."""
    try:
        t = agent.token_breakdown()
    except Exception:  # noqa: BLE001 - nice-to-have, never break the chat for it
        return None
    u = agent.usage
    total_in = u["input_tokens"] + u["cache_read_input_tokens"] + u["cache_creation_input_tokens"]
    t["extract"] = {"in": max(0, total_in - sum(t["in"].values())),
                    "out": max(0, u["output_tokens"] - sum(t["out"].values()))}
    return t


def _mis_live() -> bool:
    """Fast answer for page load: is the live Sheets MIS configured? Chat replies report the real state."""
    from agent import sheets_mis
    return os.getenv("DATA_SOURCE", "drive") != "repo" and sheets_mis.configured()


@app.get("/api/config")
def config():
    now = live_now()
    return jsonify(models=MODELS, scenarios=list(SCENARIOS), need_code=bool(os.getenv("DEMO_ACCESS_CODE")),
                   key_set=bool(os.getenv("ANTHROPIC_API_KEY")), max_messages=MAX_PATIENT_MESSAGES,
                   now=now.strftime("%Y-%m-%dT%H:%M"), drive=drive_links(), mis_live=_mis_live())


@app.get("/api/inspect")
def inspect():
    """Everything the agent sees, for the 'what the agent sees' panel."""
    import json
    from collections import Counter
    from agent.agent import load_system_prompt
    from agent.pricing import PRICES
    d, now = live_data(force=request.args.get("refresh") == "1")
    from agent.tools import TOOLS
    cases = json.loads((ROOT / "evals" / "cases.json").read_text())
    results = sorted(p.name for p in (ROOT / "results").glob("*.md"))
    return jsonify(
        system_prompt=load_system_prompt("v1", d["kb"], now),
        data_source={"source": d["source"], "folder_url": d["folder_url"], "errors": d["errors"],
                     "slots": len(d["slots"]), "free_slots": sum(s["free"] for s in d["slots"]),
                     "bookings": len(d["bookings"]), "patients": len(d["patients"]), "doctors": len({r for v in d["service_resources"].values() for r in v})},
        tools=[{"name": t["name"], "description": t["description"],
                "params": list(t["input_schema"]["properties"])} for t in TOOLS],
        kb=d["kb"],
        prices={m: PRICES[m] for m in MODELS},
        cases=dict(Counter(c["type"] for c in cases)),
        results=results,
    )


@app.post("/api/chat")
def chat():
    body = request.get_json(force=True, silent=True) or {}
    code = os.getenv("DEMO_ACCESS_CODE")
    if code and body.get("code") != code:
        return jsonify(error=_err("code", body)), 403
    if not os.getenv("ANTHROPIC_API_KEY"):
        return jsonify(error=_err("key", body)), 500

    text = str(body.get("text", "")).strip()[:MAX_CHARS]
    model = body.get("model") if body.get("model") in MODELS else MODELS[0]
    scenario = body.get("scenario") if body.get("scenario") in SCENARIOS else "normal"
    messages = body.get("messages") or []
    mis_log = body.get("mis_log") or []
    if not text:
        return jsonify(error=_err("empty", body)), 400
    patient_turns = sum(1 for m in messages if m.get("role") == "user" and isinstance(m.get("content"), str))
    if patient_turns >= MAX_PATIENT_MESSAGES:
        return jsonify(error=_err("limit", body)), 429

    d, now = live_data(pinned=body.get("now") if messages else None)

    def run(history):
        a = BookingAgent(model=model, mis=make_mis(scenario, mis_log, d), kb_docs=d["kb"], now=now)
        a.messages = list(history)
        return a, a.send(text)

    try:
        try:
            agent, reply = run(messages)
        except anthropic.BadRequestError as e:
            if "signature" not in str(e) or not messages:
                raise
            agent, reply = run(_strip_thinking(messages))
    except anthropic.APIError as e:
        return jsonify(error=_err('api', body), detail=f"{type(e).__name__}: {getattr(e, 'message', e)}"), 502

    cost = cost_usd(model, agent.usage)
    _log_turn(body, "chat", model, agent, cost)
    return jsonify(
        reply=reply,
        events=agent.transcript,  # this turn only: patient msg, tool calls with MIS results, reply
        messages=agent.messages,
        mis_log=agent.mis.log,
        usage=agent.usage,
        tokens=_tokens(agent),
        cost_usd=cost,
        data_source=d["source"],
        mis_live=bool(d.get("live")),
        new_bookings=agent.mis.new_bookings(),
        cancelled=agent.mis.cancelled_ids(),
        now=now.strftime("%Y-%m-%dT%H:%M"),
    )


CALLS = json.loads((ROOT / "data" / "calls.json").read_text())


@app.get("/api/calls")
def calls():
    return jsonify(CALLS)


@app.post("/api/call")
def call():
    """Call-transcript channel: extract fields, then let the agent act or hand off. One shot, no follow-ups."""
    body = request.get_json(force=True, silent=True) or {}
    code = os.getenv("DEMO_ACCESS_CODE")
    if code and body.get("code") != code:
        return jsonify(error=_err("code", body)), 403
    if not os.getenv("ANTHROPIC_API_KEY"):
        return jsonify(error=_err("key", body)), 500
    text = str(body.get("transcript", "")).strip()[:4000]
    if not text:
        return jsonify(error=_err("empty_call", body)), 400
    model = body.get("model") if body.get("model") in MODELS else MODELS[0]
    scenario = body.get("scenario") if body.get("scenario") in SCENARIOS else "normal"
    try:
        d, now = live_data()
        agent = process_call(anthropic.Anthropic(max_retries=3), model, text, mis=make_mis(scenario, [], d),
                             kb_docs=d["kb"], now=now)
    except anthropic.APIError as e:
        return jsonify(error=_err('api', body), detail=f"{type(e).__name__}: {getattr(e, 'message', e)}"), 502
    reply = next((t["text"] for t in reversed(agent.transcript) if t["role"] == "assistant"), "")
    _log_turn(body, "call", model, agent, cost_usd(model, agent.usage))
    return jsonify(reply=reply, events=agent.transcript, usage=agent.usage, mis_live=bool(d.get("live")), tokens=_tokens(agent),
                   cost_usd=cost_usd(model, agent.usage), new_bookings=agent.mis.new_bookings(),
                   cancelled=agent.mis.cancelled_ids())


if __name__ == "__main__":
    app.run(debug=True, port=5000)
