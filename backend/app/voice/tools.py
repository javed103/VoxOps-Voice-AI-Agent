"""Tenant-scoped operational & appointment-lifecycle voice tools backed by SQLite."""

from __future__ import annotations

import json
import time
from typing import Any

from app.db.database import Database

TOOL_SCHEMAS_BY_NAME: dict[str, dict[str, Any]] = {
    "list_available_slots": {
        "type": "function",
        "function": {
            "name": "list_available_slots",
            "description": "List open appointment or consultation slots for this office on a given date.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {
                        "type": "string",
                        "description": "Date label such as 'tomorrow', 'morgen', or 'Friday'.",
                    }
                },
                "required": [],
            },
        },
    },
    "book_appointment": {
        "type": "function",
        "function": {
            "name": "book_appointment",
            "description": (
                "Book a new appointment for a patient, client, or caller. Rejects double-booked slots automatically."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "customer_name": {"type": "string", "description": "Full name of patient, client, or caller."},
                    "slot": {"type": "string", "description": "Slot string e.g. 'tomorrow 10:30 AM'."},
                    "topic": {"type": "string", "description": "Reason for visit, consultation, or call."},
                    "phone": {"type": "string", "description": "Callback phone number if provided."},
                    "insurance_type": {"type": "string", "description": "Medical insurance: GKV or PKV."},
                    "date_of_birth": {"type": "string", "description": "Date of birth if provided (e.g. 12.04.1991)."},
                    "patient_status": {"type": "string", "description": "Neupatient or Bestandspatient."},
                    "company_or_role": {"type": "string", "description": "Company or client type (e.g. GmbH, Privatperson)."},
                    "email": {"type": "string", "description": "Caller email address for booking confirmation if provided."},
                    "notes": {"type": "string", "description": "Additional intake notes."},
                },
                "required": ["customer_name", "slot", "topic"],
            },
        },
    },
    "find_appointments": {
        "type": "function",
        "function": {
            "name": "find_appointments",
            "description": "Find existing appointments strictly within this office by appointment ID (APT-...), name, or phone.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Appointment ID (e.g. APT-MED101), caller name, or phone number.",
                    }
                },
                "required": ["query"],
            },
        },
    },
    "reschedule_appointment": {
        "type": "function",
        "function": {
            "name": "reschedule_appointment",
            "description": "Reschedule an existing appointment in this office to a new open slot.",
            "parameters": {
                "type": "object",
                "properties": {
                    "appointment_id": {"type": "string", "description": "Appointment ID such as APT-MED101."},
                    "new_slot": {"type": "string", "description": "Requested new slot e.g. 'tomorrow 03:30 PM'."},
                    "reason": {"type": "string", "description": "Optional reason for rescheduling."},
                },
                "required": ["appointment_id", "new_slot"],
            },
        },
    },
    "cancel_appointment": {
        "type": "function",
        "function": {
            "name": "cancel_appointment",
            "description": "Cancel an existing appointment in this office and immediately free its slot.",
            "parameters": {
                "type": "object",
                "properties": {
                    "appointment_id": {"type": "string", "description": "Appointment ID such as APT-MED102."},
                    "reason": {"type": "string", "description": "Optional cancellation reason."},
                },
                "required": ["appointment_id"],
            },
        },
    },
    "leave_callback_message": {
        "type": "function",
        "function": {
            "name": "leave_callback_message",
            "description": "Take a structured callback message when lines are busy or the caller wants a team member to call back.",
            "parameters": {
                "type": "object",
                "properties": {
                    "caller_name": {"type": "string", "description": "Caller's full name."},
                    "phone": {"type": "string", "description": "Callback phone number."},
                    "summary": {"type": "string", "description": "Short message describing what the caller needs."},
                    "department": {"type": "string", "description": "Target team e.g. reception, sales, recruiting, doctor."},
                    "urgency": {"type": "string", "enum": ["low", "normal", "urgent"], "description": "Callback urgency."},
                },
                "required": ["caller_name", "phone", "summary"],
            },
        },
    },
    "lookup_order": {
        "type": "function",
        "function": {
            "name": "lookup_order",
            "description": "Look up a customer hardware or enterprise order by order ID (e.g. ORD-1002).",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {
                        "type": "string",
                        "description": "Order ID such as ORD-1001 or ORD-1002.",
                    }
                },
                "required": ["order_id"],
            },
        },
    },
    "create_support_ticket": {
        "type": "function",
        "function": {
            "name": "create_support_ticket",
            "description": "Create an operational support ticket for an outage, delay, or technical issue.",
            "parameters": {
                "type": "object",
                "properties": {
                    "customer_name": {"type": "string", "description": "Customer or caller name."},
                    "issue_summary": {"type": "string", "description": "Concise issue description."},
                    "priority": {
                        "type": "string",
                        "enum": ["P1", "P2", "P3"],
                        "description": "Ticket severity level.",
                    },
                },
                "required": ["customer_name", "issue_summary"],
            },
        },
    },
}


def get_tools_schema(enabled_tools: list[str] | None = None) -> list[dict[str, Any]]:
    """Return OpenAI-format tool definitions enabled for the active tenant."""
    if not enabled_tools:
        return list(TOOL_SCHEMAS_BY_NAME.values())
    return [TOOL_SCHEMAS_BY_NAME[name] for name in enabled_tools if name in TOOL_SCHEMAS_BY_NAME]


def execute_tool(
    db: Database,
    tenant_id: str,
    name: str,
    arguments: dict[str, Any] | str,
) -> tuple[dict[str, Any], int]:
    """Execute a strictly tenant-scoped tool against SQLite and return `(result_dict, latency_ms)`."""
    started = time.perf_counter()
    if isinstance(arguments, str):
        try:
            args = json.loads(arguments)
        except ValueError:
            args = {}
    else:
        args = dict(arguments or {})

    if name == "list_available_slots":
        date_label = str(args.get("date") or "tomorrow").strip()
        if date_label.lower() == "morgen":
            date_label = "tomorrow"
        slots = db.get_available_slots(tenant_id, date_label)
        result: dict[str, Any] = {"tenant_id": tenant_id, "date": date_label, "available_slots": slots}

    elif name == "book_appointment":
        details: dict[str, Any] = {}
        for key in ("insurance_type", "date_of_birth", "patient_status", "company_or_role", "email"):
            val = str(args.get(key) or "").strip()
            if val:
                details[key] = val
        raw_slot = str(args.get("slot") or "tomorrow 10:30 AM").strip()
        raw_slot = raw_slot.replace("morgen", "tomorrow").replace("Morgen", "tomorrow").replace(" at ", " ")
        result = db.book_appointment(
            tenant_id=tenant_id,
            customer_name=str(args.get("customer_name") or "Guest Caller").strip(),
            slot=raw_slot,
            topic=str(args.get("topic") or "Consultation").strip(),
            phone=str(args.get("phone") or "").strip(),
            details=details,
            notes=str(args.get("notes") or "").strip(),
        )

    elif name == "find_appointments":
        query = str(args.get("query") or "").strip()
        matches = db.find_appointments(tenant_id, query)
        result = {"found": len(matches) > 0, "count": len(matches), "appointments": matches}

    elif name == "reschedule_appointment":
        new_slot = str(args.get("new_slot") or "").strip().replace("morgen", "tomorrow").replace(" at ", " ")
        result = db.reschedule_appointment(
            tenant_id=tenant_id,
            appointment_id=str(args.get("appointment_id") or "").strip(),
            new_slot=new_slot,
            reason=str(args.get("reason") or "").strip(),
        )

    elif name == "cancel_appointment":
        result = db.cancel_appointment(
            tenant_id=tenant_id,
            appointment_id=str(args.get("appointment_id") or "").strip(),
            reason=str(args.get("reason") or "").strip(),
        )

    elif name == "leave_callback_message":
        result = db.create_callback(
            tenant_id=tenant_id,
            caller_name=str(args.get("caller_name") or "Caller").strip(),
            phone=str(args.get("phone") or "not provided").strip(),
            summary=str(args.get("summary") or "Requested callback").strip(),
            department=str(args.get("department") or "reception").strip(),
            urgency=str(args.get("urgency") or "normal").strip(),
        )

    elif name == "lookup_order":
        order_id = str(args.get("order_id") or "").strip()
        order = db.get_order(tenant_id, order_id)
        if not order:
            result = {"found": False, "order_id": order_id, "message": "Order not found for this office."}
        else:
            result = {"found": True, **order}

    elif name == "create_support_ticket":
        result = db.create_support_ticket(
            tenant_id=tenant_id,
            customer_name=str(args.get("customer_name") or "Voice Caller").strip(),
            issue_summary=str(args.get("issue_summary") or "General operational issue").strip(),
            priority=str(args.get("priority") or "P2").strip(),
        )

    else:
        result = {"error": f"Unknown tool: {name}"}

    latency_ms = max(1, int((time.perf_counter() - started) * 1000))
    return result, latency_ms
