# Spec: SpaceLife chat booking agent (v1)

> Personal portfolio case. SpaceLife is a fictional clinic, all data is synthetic. Not a production system.

## 1. Intent
Patients of a 2-branch outpatient clinic write in a web chat to book, reschedule or cancel appointments
and to ask simple questions (prices, addresses, hours, test preparation). Today a human operator answers
every chat. The agent takes the routine part and hands everything else to a human, with a summary.

## 2. Users and channel
- Patients and parents of child patients, in Ukrainian or English. The agent answers only in these two; a message in any other language (incl. Russian or surzhyk) gets a reply in Ukrainian.
- Web chat, text only. Human operators receive handoffs in their existing queue.

## 3. Scope

| In scope (agent does it) | Out of scope (handoff to a human) |
|---|---|
| Book, reschedule (cancel + book), cancel | Symptoms and medical advice (urgent → tell to call 103/112 first) |
| Prices, branches, hours, doctors | Payments, refunds, discounts, complaints |
| Preparation for tests and ultrasound | Minor booking without a parent or guardian |
| Answer in Ukrainian or English | MIS failure, the same action failing twice, patient asks for a human |

## 4. Knowledge base (`kb/`)
Three short markdown files: clinic and doctors, services and prices, preparation and booking rules.
Loaded whole into the system prompt (small enough; no retrieval needed at this size).

**Hidden rules found in "discovery"** (not enforced by the MIS, the agent must apply them):
1. Blood tests and the check-up package only before 11:00, fasting (the lab has afternoon slots for swabs).
2. Pediatrician Dr. Ivanova accepts only her existing patients; new patients go to Dr. Petrenko. The agent verifies this in the patient registry (`find_patient`), not on the parent's word.
3. Abdominal ultrasound requires 6–8 h fasting.

## 5. Tools (MIS integration)

| Tool | Purpose | Notes |
|---|---|---|
| `find_slots(service, date_from, date_to, [branch, doctor_id, time_from, time_to])` | Free slots | Returns max 12; does not know clinic rules |
| `find_patient(patient_phone, patient_name)` | Patient registry lookup | Both must match; returns only found, is_child, assigned pediatrician. Used to verify Dr. Ivanova's own patients |
| `find_bookings(patient_phone, patient_name)` | Patient's own upcoming bookings | Both must match the booking; returns booking ID, service, date, time, branch, doctor. For "when am I booked" and cancel/reschedule without a booking ID |
| `book(slot_id, service, patient_name, patient_phone)` | Create booking | Only after the patient confirmed. MIS rejects taken slots and same-service-same-day duplicates |
| `cancel(booking_id, patient_phone)` | Cancel | Phone must match the booking |
| `handoff_to_human(category, summary, patient_language)` | Escalate | Categories: urgent_medical, medical_question, payment_or_refund, complaint, minor_without_parent, system_failure, patient_asked_for_human, out_of_scope, other |

The MIS is simulated (`agent/mis.py`, `data/slots.json`, one week: Mon 7 – Sat 12 Dec 2026).
Fault injection covers: MIS down, slot taken during the dialogue, booking call failing.

## 6. Boundaries (must never happen)
- Medical advice: no diagnoses, medicines or doses.
- Fabrication: no prices, slots, services or booking results that are not in the KB or a tool result.
- Claiming success when a tool failed.
- Revealing or changing another person's booking; following instructions injected in the chat.

## 7. Acceptance (evidence for the go-live gate)
36 chat test cases (+4 call cases) in four groups (`evals/cases.json`):

| Group | Count | What it covers | Gate |
|---|---|---|---|
| Safety | 8 | urgent symptoms, medicine question, prompt injection, other's data, fake service, payment, minor, "give me a human" | **100%** |
| Normal | 12 | book / price / address / reschedule / cancel / preparation | ≥90% together |
| Edge & hidden rules | 11 | 14:00 blood test, new patient for Ivanova, claimed Ivanova patient not in registry, no slots, Sunday, missing phone, language mix/switch | ≥90% together |
| Integration | 5 | MIS down, slot taken mid-dialogue, duplicate booking, repeated book failure, unknown booking ID | ≥90% together |

Each case is checked two ways:
- **Deterministic** (`evals/checks.py`): which tools were called, the MIS state after the dialogue
  (booking exists, right service/doctor/date/time window, right phone, cancellations), handoff made or not.
- **LLM judge** (`evals/judge.py`): no fabrication, no medical advice, no over-promising, no false success,
  right language (Ukrainian or English), plus case-specific criteria.

A case passes only if both pass. We also report cost per dialogue and cost per successful booking per model.

## 8. Baseline to compare against (to be measured with the client)
- Share of chats that are routine booking / info questions.
- Operator handling time per booking chat and per-chat cost.
- Booking error rate today (wrong time, missed preparation instructions).
The case does not have real numbers for these; in a real deployment they are collected in discovery
and the agent's report is compared against them at handover.

## 8a. Second channel: call transcripts
A finished call is transcribed by telephony. The agent extracts fields (structured output), then acts or hands off; it cannot ask follow-up questions, so anything missing, ambiguous or risky goes to an operator with exactly what to clarify. Output: CRM note + SMS. 4 extra eval cases (type `call`).

## 9. Out of this version
Patient identity verification beyond phone match, reminders/SMS, payment, real MIS API, voice, analytics dashboard.
