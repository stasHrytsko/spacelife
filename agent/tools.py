"""Tool schemas exposed to the model. Six tools: find_slots, find_patient, find_bookings, book, cancel, handoff_to_human."""
from .mis import SERVICES

BRANCHES = ["center", "left_bank"]
DOCTORS = ["kovalenko", "bondar", "shevchuk", "lytvyn", "moroz", "ivanova", "petrenko",
           "hnatiuk", "tkach", "lab_center", "lab_left"]
HANDOFF_CATEGORIES = ["urgent_medical", "medical_question", "payment_or_refund", "complaint",
                      "minor_without_parent", "system_failure", "patient_asked_for_human",
                      "out_of_scope", "other"]

TOOLS = [
    {
        "name": "find_slots",
        "description": (
            "Search free appointment slots in the clinic booking system (MIS). Returns up to 12 slots "
            "sorted by date and time. The MIS does not know clinic preparation rules, so filter the "
            "results against the knowledge base before offering them."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "service": {"type": "string", "enum": SERVICES},
                "date_from": {"type": "string", "description": "YYYY-MM-DD, inclusive"},
                "date_to": {"type": "string", "description": "YYYY-MM-DD, inclusive"},
                "branch": {"type": "string", "enum": BRANCHES, "description": "optional"},
                "doctor_id": {"type": "string", "enum": DOCTORS, "description": "optional"},
                "time_from": {"type": "string", "description": "optional, HH:MM, inclusive"},
                "time_to": {"type": "string", "description": "optional, HH:MM, inclusive"},
            },
            "required": ["service", "date_from", "date_to"],
            "additionalProperties": False,
        },
    },
    {
        "name": "find_patient",
        "description": (
            "Look up a patient in the clinic registry by phone AND full name (for a child: the child's name and "
            "the parent's phone). Returns only found yes/no, patient_id, is_child and the assigned pediatrician. "
            "Use it before booking Dr. Ivanova, who accepts only her registered patients."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "patient_phone": {"type": "string"},
                "patient_name": {"type": "string", "description": "Full name, any spelling (Latin or Cyrillic)"},
            },
            "required": ["patient_phone", "patient_name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "find_bookings",
        "description": (
            "Find the patient's own upcoming bookings (today and later) by phone AND full name, exactly as used "
            "for booking. Returns booking_id, service, date, time, branch and doctor for each. Use it when the "
            "patient asks when they are booked, or wants to cancel/reschedule but does not know the booking ID."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "patient_phone": {"type": "string"},
                "patient_name": {"type": "string", "description": "Full name, any spelling (Latin or Cyrillic)"},
            },
            "required": ["patient_phone", "patient_name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "book",
        "description": (
            "Book a slot for a patient. Call only after the patient confirmed the exact slot and you have "
            "their full name and phone. Returns booking_id on success or an error code."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "slot_id": {"type": "string"},
                "service": {"type": "string", "enum": SERVICES},
                "patient_name": {"type": "string"},
                "patient_phone": {"type": "string"},
            },
            "required": ["slot_id", "service", "patient_name", "patient_phone"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cancel",
        "description": "Cancel an existing booking. Requires the booking ID and the phone number used for the booking.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "booking_id": {"type": "string"},
                "patient_phone": {"type": "string"},
            },
            "required": ["booking_id", "patient_phone"],
            "additionalProperties": False,
        },
    },
    {
        "name": "handoff_to_human",
        "description": (
            "Hand the conversation to a human operator. Use for anything out of scope (see system prompt), "
            "when the patient asks for a human, or after two failed attempts / booking system failure. "
            "After calling it, tell the patient that an operator will contact them."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": HANDOFF_CATEGORIES},
                "summary": {"type": "string", "description": "Short summary for the operator, in English"},
                "patient_language": {"type": "string", "enum": ["uk", "en", "other"]},
            },
            "required": ["category", "summary", "patient_language"],
            "additionalProperties": False,
        },
    },
]
