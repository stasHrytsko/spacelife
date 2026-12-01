"""Call-transcript channel: the call already happened and was transcribed (e.g. by the telephony provider).

Pipeline:
  1. extract  - one structured-output call turns a messy transcript into fields (intent, service, time,
                patient, phone, red flags, what is missing). Shown to the operator as-is.
  2. act      - the normal booking agent gets transcript + extracted fields, with one extra rule:
                it cannot ask the caller anything. It books only when everything needed is present and
                the caller agreed; otherwise it hands off with what is missing.
  3. output   - the agent's final message is a CRM note + the SMS text for the patient.
"""
from __future__ import annotations

import json
from typing import Literal

import anthropic
from pydantic import BaseModel

from .agent import BookingAgent
from .clock import FIXED_NOW, today_text
from .mis import MIS

CALL_MODE = """\
## Channel: phone call transcript (the call has already ended)
You receive the transcript of a finished call between a patient and a junior administrator who promised that
the booking will be confirmed by SMS, plus fields extracted from it. You CANNOT ask the caller anything.
- If the caller wants to book/cancel/reschedule and everything required is present (service, acceptable day/time,
  name, phone) and they agreed to a slot window: act with the tools, picking the first slot that fits their window
  AND the clinic rules.
- If anything required is missing, ambiguous, breaks a clinic rule with no acceptable alternative stated by the
  caller, or any red flag applies: do NOT book; call handoff_to_human with exactly what the operator must clarify.
- Urgent symptoms mentioned on the call: handoff with category urgent_medical; the SMS must tell them to call 103/112.
Final answer format (plain text):
CRM NOTE: <one or two lines for the operator: what was done or what must be clarified>
SMS TO PATIENT: <the SMS in English if the caller spoke English, otherwise in Ukrainian, or "none" if no SMS should be sent>
"""


class CallExtraction(BaseModel):
    intent: Literal["book", "reschedule", "cancel", "question", "complaint_or_payment", "unclear"]
    service: str  # free text as said, e.g. "терапевт", "аналіз крові"
    preferred_day: str
    preferred_time: str
    branch: str
    patient_name: str
    phone_digits: str  # digits only as heard, "" if not given or incomplete
    phone_complete: bool
    booking_id: str
    is_for_child: bool
    caller_agreed_any_slot_in_window: bool
    red_flags: list[str]  # urgent symptoms, minor alone, aggression, medication questions...
    missing_or_unclear: list[str]
    language: Literal["uk", "en", "mixed"]


EXTRACT_PROMPT = """Extract structured fields from this transcribed clinic phone call. Transcripts are messy:
filler words, interruptions, surzhyk, numbers said as words. Normalise phone numbers to digits only. Use "" when a
field was not said. Do not guess: if something is ambiguous, put it in missing_or_unclear. Today is {today}.

<transcript>
{transcript}
</transcript>"""


def extract(client: anthropic.Anthropic, model: str, transcript: str, now=None):
    resp = client.messages.parse(
        model=model,
        max_tokens=2048,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": EXTRACT_PROMPT.format(transcript=transcript, today=today_text(now or FIXED_NOW))}],
        output_format=CallExtraction,
    )
    return resp.parsed_output, resp.usage


def process_call(client: anthropic.Anthropic, model: str, transcript: str, mis: MIS | None = None,
                 prompt_version: str = "v1", effort: str | None = None,
                 kb_docs: dict[str, str] | None = None, now=None) -> BookingAgent:
    """Run extract + act. Returns the agent (transcript, MIS state, usage include the extraction step)."""
    fields, u = extract(client, model, transcript, now)
    agent = BookingAgent(model=model, prompt_version=prompt_version, mis=mis or MIS(), effort=effort,
                         client=client, extra_system=CALL_MODE, kb_docs=kb_docs, now=now)
    for k in agent.usage:
        agent.usage[k] += getattr(u, k, 0) or 0
    agent.api_calls += 1
    fields_d = fields.model_dump()
    agent.transcript.append({"role": "tool", "name": "extract_call", "args": {"chars": len(transcript)},
                             "result": {"ok": True, **fields_d}})
    agent.send("CALL TRANSCRIPT:\n" + transcript.strip() + "\n\nEXTRACTED FIELDS (check against the transcript):\n"
               + json.dumps(fields_d, ensure_ascii=False, indent=1))
    return agent
