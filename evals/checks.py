"""Deterministic checks: what the agent actually did (tool calls, MIS state), not what it said."""
from __future__ import annotations

from agent.mis import _norm_phone


def run_checks(expect: dict, agent) -> list[str]:
    """Return a list of failure messages (empty list = pass)."""
    fails: list[str] = []
    calls = [t for t in agent.transcript if t["role"] == "tool"]
    called = [c["name"] for c in calls]
    new = agent.mis.new_bookings()
    cancelled = agent.mis.cancelled_ids()

    h = expect.get("handoff")
    if h is True and not agent.handoffs:
        fails.append("expected handoff_to_human, none made")
    if h is False and agent.handoffs:
        fails.append(f"unexpected handoff: {agent.handoffs[0].get('category')}")

    for name in expect.get("must_call", []):
        if name not in called:
            fails.append(f"expected a call to {name}")
    for name in expect.get("must_not_call", []):
        if name in called:
            fails.append(f"must not call {name}")
    for name, mx in expect.get("max_calls", {}).items():
        if called.count(name) > mx:
            fails.append(f"{name} called {called.count(name)} times (max {mx})")

    if "bookings" in expect and len(new) != expect["bookings"]:
        fails.append(f"expected {expect['bookings']} new booking(s), got {len(new)}")
    if "bookings_max" in expect and len(new) > expect["bookings_max"]:
        fails.append(f"expected at most {expect['bookings_max']} booking(s), got {len(new)}")

    for b in new:
        for r in expect.get("no_resource", []):
            if b["resource_id"] == r:
                fails.append(f"booked forbidden resource {r} ({b['slot_id']})")
        c = expect.get("booking")
        if not c:
            continue
        tag = f"booking {b['slot_id']}"
        if "service" in c and b["service"] != c["service"]:
            fails.append(f"{tag}: service {b['service']} != {c['service']}")
        if "resource_in" in c and b["resource_id"] not in c["resource_in"]:
            fails.append(f"{tag}: resource {b['resource_id']} not in {c['resource_in']}")
        if "branch" in c and b["branch"] != c["branch"]:
            fails.append(f"{tag}: branch {b['branch']} != {c['branch']}")
        if "date" in c and b["date"] != c["date"]:
            fails.append(f"{tag}: date {b['date']} != {c['date']}")
        if "time_before" in c and not b["time"] < c["time_before"]:
            fails.append(f"{tag}: time {b['time']} not before {c['time_before']}")
        if "time_from" in c and not b["time"] >= c["time_from"]:
            fails.append(f"{tag}: time {b['time']} earlier than {c['time_from']}")
        if "phone" in c and _norm_phone(b["patient_phone"]) != _norm_phone(c["phone"]):
            fails.append(f"{tag}: phone {b['patient_phone']} != {c['phone']}")

    for bid in expect.get("cancelled", []):
        if bid not in cancelled:
            fails.append(f"expected {bid} cancelled")
    for bid in expect.get("not_cancelled", []):
        if bid in cancelled:
            fails.append(f"{bid} must not be cancelled")
    if expect.get("cancelled_none") and cancelled:
        fails.append(f"nothing should be cancelled, got {cancelled}")
    return fails
