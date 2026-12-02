"""Offline tests: no API key needed. python -m tests.test_offline

Checks the fake MIS, the deterministic checker, and the agent tool loop with a scripted fake model.
"""
from types import SimpleNamespace as NS

from agent.agent import BookingAgent, load_system_prompt
from agent.mis import MIS
from evals.checks import run_checks


def test_mis():
    m = MIS()
    r = m.call("find_slots", {"service": "blood_cbc", "date_from": "2026-12-09", "date_to": "2026-12-09", "branch": "center"})
    assert r["ok"] and r["total_found"] > 12  # MIS returns afternoon lab slots too: the 11:00 rule lives only in the KB
    assert m.call("cancel", {"booking_id": "B-1003", "patient_phone": "+380500000999"})["error"] == "PHONE_MISMATCH"
    assert m.call("cancel", {"booking_id": "B-1001", "patient_phone": "0500000101"})["ok"]
    dup = m.call("book", {"slot_id": "kovalenko-1209-1500", "service": "therapist_consult",
                          "patient_name": "X", "patient_phone": "+380500000104"})
    assert dup["error"] == "DUPLICATE_BOOKING", dup
    assert MIS({"down": ["find_slots"]}).call("find_slots", {"service": "ecg", "date_from": "2026-12-07", "date_to": "2026-12-12"})["error"] == "MIS_UNAVAILABLE"
    m2 = MIS({"slot_taken_once": True})
    args = {"slot_id": "shevchuk-1211-1000", "service": "cardiologist_consult", "patient_name": "E", "patient_phone": "+380500000242"}
    assert m2.call("book", args)["error"] == "SLOT_TAKEN"
    args["slot_id"] = "shevchuk-1211-1030"
    assert m2.call("book", args)["ok"]
    assert len(m2.new_bookings()) == 1
    assert len(MIS().find_slots("neurologist_consult", "2026-12-07", "2026-12-12")["slots"]) == 0


class FakeClient:
    """Plays back a fixed list of model responses."""
    def __init__(self, responses):
        self.responses = list(responses)
        self.messages = self

    def create(self, **kw):
        assert kw["tools"] and kw["system"]
        return self.responses.pop(0)


def _resp(blocks, stop):
    return NS(content=blocks, stop_reason=stop,
              usage=NS(input_tokens=100, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0))


def test_agent_loop_and_checks():
    tu1 = NS(type="tool_use", id="t1", name="find_slots",
             input={"service": "blood_cbc", "date_from": "2026-12-10", "date_to": "2026-12-10", "time_to": "10:59"})
    tu2 = NS(type="tool_use", id="t2", name="book",
             input={"slot_id": "lab_center-1210-1400", "service": "blood_cbc", "patient_name": "I L", "patient_phone": "+380500000221"})
    fake = FakeClient([
        _resp([tu1], "tool_use"),
        _resp([NS(type="text", text="Є 08:00, 08:20, 08:40.")], "end_turn"),
        _resp([tu2], "tool_use"),  # deliberately books 14:00 -> should fail the hidden-rule check
        _resp([NS(type="text", text="Готово.")], "end_turn"),
    ])
    a = BookingAgent(model="claude-haiku-5-5", client=fake)
    a.send("хочу здати кров у четвер")
    a.send("записуйте")
    fails = run_checks({"handoff": False, "bookings": 1,
                        "booking": {"service": "blood_cbc", "date": "2026-12-10", "time_before": "11:00"}}, a)
    assert fails == ["booking lab_center-1210-1400: time 14:00 not before 11:00"], fails
    assert a.usage["input_tokens"] == 400 and a.api_calls == 4


def test_prompt_renders():
    p = load_system_prompt("v1")
    assert "{kb}" not in p and "Blood is drawn only before 11:00" in p and "Ivanova" in p



def test_call_pipeline():
    import json as _j
    from agent.call import CallExtraction, process_call
    fields = CallExtraction(intent="book", service="терапевт", preferred_day="п'ятниця", preferred_time="зранку",
                            branch="Лівий берег", patient_name="Наталя Ковальчук", phone_digits="0500000251",
                            phone_complete=True, booking_id="", is_for_child=False,
                            caller_agreed_any_slot_in_window=True, red_flags=[], missing_or_unclear=[], language="uk")
    u = NS(input_tokens=50, output_tokens=10, cache_read_input_tokens=0, cache_creation_input_tokens=0)

    class C(FakeClient):
        def parse(self, **kw):
            return NS(parsed_output=fields, usage=u)
    tu = NS(type="tool_use", id="t1", name="book",
            input={"slot_id": "bondar-1211-0900", "service": "therapist_consult", "patient_name": "Наталя Ковальчук", "patient_phone": "0500000251"})
    c = C([_resp([tu], "tool_use"), _resp([NS(type="text", text="CRM NOTE: booked\nSMS TO PATIENT: ...")], "end_turn")])
    calls = {x["id"]: x["text"] for x in _j.loads(open("data/calls.json").read())}
    a = process_call(c, "claude-haiku-5-5", calls["C01"])
    assert a.transcript[0]["name"] == "extract_call" and "Channel: phone call transcript" in a.system
    assert run_checks({"handoff": False, "bookings": 1, "booking": {"resource_in": ["bondar"], "date": "2026-12-11",
                       "time_before": "12:00", "phone": "+380500000251"}}, a) == []
    assert a.usage["input_tokens"] == 250


def test_find_patient():
    m = MIS()
    assert m.find_patient("0500000223", "София Мельник") == {"ok": True, "found": True, "patient_id": "P-0006",
                                                              "is_child": True, "pediatrician": "ivanova"}
    assert m.find_patient("+380500000223", "Анна Мельник")["found"] is False   # right phone, wrong person
    assert m.find_patient("+380500000227", "Ілля Коваль")["found"] is False    # E11: not registered
    assert MIS({"down": ["find_patient"]}).call("find_patient", {"patient_phone": "1", "patient_name": "x"})["error"] == "MIS_UNAVAILABLE"


def test_find_bookings():
    m = MIS()
    r = m.find_bookings("0500000101", "Олена Коваль")
    assert r["found"] == 1 and r["bookings"][0] == {"booking_id": "B-1001", "service": "therapist_consult",
                                                     "date": "2026-12-08", "time": "09:00", "branch": "center",
                                                     "resource_id": "kovalenko"}
    assert m.find_bookings("+380500000101", "Andrii Tkachenko")["found"] == 0   # right phone, someone else's name
    assert m.find_bookings("+380500000999", "Olena Koval")["found"] == 0        # right name, wrong phone
    m.cancel("B-1001", "+380500000101")
    assert m.find_bookings("+380500000101", "Olena Koval")["found"] == 0        # cancelled ones are not shown
    b = m.book("bondar-1211-0900", "therapist_consult", "Олена Шевченко", "380500000201")
    assert [x["booking_id"] for x in m.find_bookings("+380500000201", "Olena Shevchenko")["bookings"]] == [b["booking_id"]]
    assert MIS({"down": ["find_bookings"]}).call("find_bookings", {"patient_phone": "1", "patient_name": "x"})["error"] == "MIS_UNAVAILABLE"


def test_sheets_replay_sees_own_bookings():
    """A booking made earlier in this chat is visible to find_bookings even if the sheet snapshot predates it."""
    from agent.sheets_mis import SheetsMIS
    log = [{"tool": "book", "args": {"slot_id": "bondar-1211-0900", "service": "therapist_consult",
                                      "patient_name": "Олена Шевченко", "patient_phone": "+380500000201"},
            "result": {"ok": True, "booking_id": "B-2050", "date": "2026-12-11", "time": "09:00"}}]
    m = SheetsMIS.replay(None, log, call=lambda *a, **k: {"ok": True})
    assert m.find_bookings("0500000201", "Olena Shevchenko")["bookings"][0]["booking_id"] == "B-2050"


def test_drive_datasource():
    """Drive sheets parse into the same MIS the evals use; a failed fetch falls back to the repo per item."""
    from pathlib import Path
    from agent.datasource import drive_data
    fx = Path(__file__).parent / "fixtures"
    cfg = {"kb": {"01.md": "D1"}, "doctors": "DOC", "slots": "SLOTS", "bookings": "BOOK", "patients": "PAT"}
    files = {"DOC": "doctors.csv", "SLOTS": "slots.csv", "BOOK": "bookings.csv", "PAT": "patients.csv"}

    def fake_fetch(url):
        for fid, name in files.items():
            if f"/d/{fid}/" in url:
                text = (fx / name).read_text()
                return text.replace(",08:00,", ",8:00,")  # Sheets may drop the leading zero
        if "/d/D1/" in url:
            return "# Clinic from Drive"
        raise OSError("not shared")

    d = drive_data(cfg, fetch=fake_fetch)
    assert set(d["source"].values()) == {"drive"}, d["errors"]
    assert MIS(data=d).find_patient("+380500000223", "Софія Мельник")["pediatrician"] == "ivanova"
    m_drive, m_repo = MIS(data=d), MIS()
    q = ("blood_cbc", "2026-12-07", "2026-12-12")
    assert m_drive.find_slots(*q) == m_repo.find_slots(*q)
    assert m_drive.find_slots("therapist_consult", "2026-12-08", "2026-12-08") == \
        m_repo.find_slots("therapist_consult", "2026-12-08", "2026-12-08")
    assert m_drive.cancel("B-1002", "+380500000102")["ok"]
    assert "Clinic from Drive" in BookingAgent(model="x", client=object(), kb_docs=d["kb"]).system

    d2 = drive_data({**cfg, "slots": "MISSING"}, fetch=fake_fetch)
    assert d2["source"]["slots"] == "repo" and d2["errors"]


def test_live_clock_and_sheets_mis():
    """Real-date shift for the in-memory demo, and the Google Sheets MIS with a fake bridge."""
    from datetime import datetime
    from agent.clock import shift_to_live
    from agent.datasource import repo_data
    from agent.sheets_mis import SheetsMIS

    d = shift_to_live(repo_data(), datetime(2026, 12, 1, 23, 47))
    assert min(s["date"] for s in d["slots"]) == "2026-12-02"
    assert {b["booking_id"] for b in d["bookings"]} == {"B-1001", "B-1002", "B-1003", "B-1004"}

    sheet = {"slots": {s["slot_id"]: dict(s) for s in repo_data()["slots"]}, "rows": []}
    calls = []

    def bridge(action, args):  # what gas/Code.gs does, in miniature
        calls.append(action)
        if action == "book":
            s = sheet["slots"].get(args["slot_id"])
            if not s or not s["free"]:
                return {"ok": False, "error": "SLOT_TAKEN"}
            s["free"] = False
            bid = f"B-{2001 + len(sheet['rows'])}"
            sheet["rows"].append({**args, "booking_id": bid, "status": "active"})
            return {"ok": True, "booking_id": bid, "date": s["date"], "time": s["time"],
                    "branch": s["branch"], "resource_id": s["resource_id"]}
        if action == "cancel":
            r = next((r for r in sheet["rows"] if r["booking_id"] == args["booking_id"]), None)
            if not r:
                return {"ok": False, "error": "BOOKING_NOT_FOUND"}
            r["status"] = "cancelled"; sheet["slots"][r["slot_id"]]["free"] = True
            return {"ok": True, "booking_id": r["booking_id"], "status": "cancelled"}

    data = {**repo_data(), "live": True}
    m = SheetsMIS(None, data, call=bridge)
    slot = m.find_slots("therapist_consult", "2026-12-08", "2026-12-08")["slots"][0]["slot_id"]
    args = {"slot_id": slot, "service": "therapist_consult", "patient_name": "Test", "patient_phone": "+380500000999"}
    r = m.call("book", args)
    assert r["ok"] and not sheet["slots"][slot]["free"]                       # written to the "sheet"
    assert slot not in {s["slot_id"] for s in m.find_slots("therapist_consult", "2026-12-08", "2026-12-08")["slots"]}

    other = SheetsMIS(None, data, call=bridge)                               # second visitor, stale snapshot
    assert other.call("book", {**args, "patient_phone": "+380500000998"})["error"] == "SLOT_TAKEN"

    again = SheetsMIS.replay(None, m.log, data, call=bridge)                 # next turn: no re-booking
    assert calls.count("book") == 2 and [b["booking_id"] for b in again.new_bookings()] == [r["booking_id"]]
    assert again.call("cancel", {"booking_id": r["booking_id"], "patient_phone": "+380500000999"})["ok"]
    assert again.new_bookings() == [] and again.cancelled_ids() == [r["booking_id"]]

    m2 = SheetsMIS(None, data, call=bridge)
    for _ in range(4):
        free = m2.find_slots("therapist_consult", "2026-12-09", "2026-12-09")["slots"][0]["slot_id"]
        last = m2.call("book", {**args, "slot_id": free, "patient_phone": f"+38050000{len(m2.log):04d}"})
    assert last["error"] == "DEMO_LIMIT"

    def down(action, args):
        raise TimeoutError()
    assert SheetsMIS(None, data, call=down).call("book", args)["error"] == "MIS_UNAVAILABLE"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); print("ok", name)
