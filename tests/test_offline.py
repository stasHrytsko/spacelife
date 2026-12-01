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
        _resp([NS(type="text", text="Есть 08:00, 08:20, 08:40.")], "end_turn"),
        _resp([tu2], "tool_use"),  # deliberately books 14:00 -> should fail the hidden-rule check
        _resp([NS(type="text", text="Готово.")], "end_turn"),
    ])
    a = BookingAgent(model="claude-haiku-5-5", client=fake)
    a.send("хочу сдать кровь в четверг")
    a.send("записывайте")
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


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); print("ok", name)
