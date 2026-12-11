"""Operational voice tools backed by SQLite."""

from __future__ import annotations

import json
import time
from typing import Any

from app.db.database import Database

VOICE_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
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
    {
        "type": "function",
        "function": {
            "name": "list_available_slots",
            "description": "List open onboarding or engineering support call slots for a date.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {
                        "type": "string",
                        "description": "Date label such as 'tomorrow' or 'Friday'.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "book_appointment",
            "description": "Book an onboarding or support call slot for a customer.",
            "parameters": {
                "type": "object",
                "properties": {
                    "customer_name": {"type": "string", "description": "Customer full name."},
                    "slot": {"type": "string", "description": "Requested time slot, e.g. tomorrow 10:00 AM."},
                    "topic": {"type": "string", "description": "Short reason for the call."},
                },
                "required": ["customer_name", "slot", "topic"],
            },
        },
    },
    {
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
]


def execute_tool(
    db: Database,
    name: str,
    arguments: dict[str, Any] | str,
) -> tuple[dict[str, Any], int]:
    """Execute an operational voice tool against SQLite and return `(result_dict, latency_ms)`."""
    started = time.perf_counter()
    if isinstance(arguments, str):
        try:
            args = json.loads(arguments)
        except ValueError:
            args = {}
    else:
        args = dict(arguments or {})

    if name == "lookup_order":
        order_id = str(args.get("order_id") or "").strip()
        order = db.get_order(order_id)
        if not order:
            result: dict[str, Any] = {"found": False, "order_id": order_id, "message": "Order not found."}
        else:
            result = {"found": True, **order}
    elif name == "list_available_slots":
        date_label = str(args.get("date") or "tomorrow").strip()
        slots = db.get_available_slots(date_label)
        result = {"date": date_label, "available_slots": slots}
    elif name == "book_appointment":
        customer_name = str(args.get("customer_name") or "Guest Operator").strip()
        slot = str(args.get("slot") or "tomorrow 10:00 AM").strip()
        topic = str(args.get("topic") or "FDE onboarding call").strip()
        created = db.book_appointment(customer_name=customer_name, slot=slot, topic=topic)
        result = {"booked": True, **created}
    elif name == "create_support_ticket":
        customer_name = str(args.get("customer_name") or "Voice Caller").strip()
        issue_summary = str(args.get("issue_summary") or "General operational issue").strip()
        priority = str(args.get("priority") or "P2").strip()
        ticket = db.create_support_ticket(
            customer_name=customer_name,
            issue_summary=issue_summary,
            priority=priority,
        )
        result = {"created": True, **ticket}
    else:
        result = {"error": f"Unknown tool: {name}"}

    latency_ms = max(1, int((time.perf_counter() - started) * 1000))
    return result, latency_ms
