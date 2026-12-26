"""Twilio/Sipgate TwiML generation and post-turn Calendar/SMS/Email dispatch hooks."""

from __future__ import annotations

from typing import Any
from xml.sax.saxutils import escape

from app.db.database import Database
from app.models.schemas import ToolExecutionRecord


def build_twiml_greeting(
    tenant: dict[str, Any],
    integration: dict[str, Any],
    action_url: str = "/api/telephony/twilio/gather",
) -> str:
    """Build valid Twilio TwiML XML announcing DSGVO disclosure and greeting for the matched tenant."""
    lang = "en-US" if tenant.get("language") == "en" else "de-DE"
    disclosure = str(integration.get("dsgvo_disclosure") or "").strip()
    greeting = str(tenant.get("greeting") or "Guten Tag!").strip()
    spoken = f"{disclosure} {greeting}".strip()
    no_input_msg = (
        "Thank you for calling. Please call back if you need assistance."
        if lang == "en-US"
        else "Vielen Dank für Ihren Anruf. Bitte rufen Sie uns gerne wieder an."
    )

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        f'  <Gather input="speech" language="{lang}" speechTimeout="auto" action="{escape(action_url)}" method="POST">\n'
        f'    <Say language="{lang}">{escape(spoken)}</Say>\n'
        "  </Gather>\n"
        f'  <Say language="{lang}">{escape(no_input_msg)}</Say>\n'
        "</Response>"
    )


def dispatch_post_turn_events(
    db: Database,
    tenant: dict[str, Any],
    tool_calls: list[ToolExecutionRecord],
    caller_phone: str = "",
) -> list[dict[str, Any]]:
    """Emit simulated Calendar Sync, SMS Confirmation, and Staff Email alerts after tool execution."""
    if not tool_calls:
        return []

    tenant_id = str(tenant["id"])
    integration = db.get_tenant_integration(tenant_id)
    is_en = tenant.get("language") == "en"
    cal_provider = integration["calendar_provider"]
    cal_id = integration["calendar_id"]
    emitted: list[dict[str, Any]] = []

    for tc in tool_calls:
        res = tc.result or {}
        if tc.name == "book_appointment" and res.get("booked"):
            apt_id = res.get("id")
            slot = res.get("slot")
            recipient = str(res.get("phone") or caller_phone or "patient-on-file")
            emitted.append(
                db.record_notification(
                    tenant_id=tenant_id,
                    channel="calendar_sync",
                    recipient=f"{cal_provider}:{cal_id}",
                    status="synced_simulated",
                    summary=f"Created event {apt_id} ({slot}) for {res.get('customer_name')}",
                    payload={"action": "create_event", "appointment_id": apt_id, "slot": slot},
                )
            )
            if integration["sms_confirmations"]:
                sms_text = (
                    f"{tenant['name']}: Confirmed {apt_id} on {slot}."
                    if is_en
                    else f"{tenant['name']}: Ihr Termin {apt_id} am {slot} ist bestätigt."
                )
                emitted.append(
                    db.record_notification(
                        tenant_id=tenant_id,
                        channel="sms",
                        recipient=recipient,
                        status="sent_simulated",
                        summary=sms_text,
                        payload={"appointment_id": apt_id},
                    )
                )
            if integration["email_confirmations"]:
                emitted.append(
                    db.record_notification(
                        tenant_id=tenant_id,
                        channel="email",
                        recipient=f"reception@{tenant_id}.de",
                        status="sent_simulated",
                        summary=f"New booking {apt_id}: {res.get('customer_name')} ({slot})",
                        payload={"appointment_id": apt_id, "details": res.get("details", {})},
                    )
                )

        elif tc.name == "reschedule_appointment" and res.get("rescheduled"):
            apt_id = res.get("id")
            new_slot = res.get("slot")
            recipient = str(res.get("phone") or caller_phone or "patient-on-file")
            emitted.append(
                db.record_notification(
                    tenant_id=tenant_id,
                    channel="calendar_sync",
                    recipient=f"{cal_provider}:{cal_id}",
                    status="synced_simulated",
                    summary=f"Moved event {apt_id}: {res.get('previous_slot')} → {new_slot}",
                    payload={"action": "update_event", "appointment_id": apt_id, "new_slot": new_slot},
                )
            )
            if integration["sms_confirmations"]:
                emitted.append(
                    db.record_notification(
                        tenant_id=tenant_id,
                        channel="sms",
                        recipient=recipient,
                        status="sent_simulated",
                        summary=f"{tenant['name']}: Termin {apt_id} verschoben auf {new_slot}.",
                        payload={"appointment_id": apt_id},
                    )
                )

        elif tc.name == "cancel_appointment" and res.get("cancelled"):
            apt_id = res.get("id")
            freed = res.get("freed_slot")
            recipient = str(res.get("phone") or caller_phone or "patient-on-file")
            emitted.append(
                db.record_notification(
                    tenant_id=tenant_id,
                    channel="calendar_sync",
                    recipient=f"{cal_provider}:{cal_id}",
                    status="synced_simulated",
                    summary=f"Deleted event {apt_id} (freed {freed})",
                    payload={"action": "delete_event", "appointment_id": apt_id, "freed_slot": freed},
                )
            )
            if integration["sms_confirmations"]:
                emitted.append(
                    db.record_notification(
                        tenant_id=tenant_id,
                        channel="sms",
                        recipient=recipient,
                        status="sent_simulated",
                        summary=f"{tenant['name']}: Termin {apt_id} wurde storniert.",
                        payload={"appointment_id": apt_id},
                    )
                )

        elif tc.name == "leave_callback_message" and res.get("created"):
            emitted.append(
                db.record_notification(
                    tenant_id=tenant_id,
                    channel="email",
                    recipient=f"{res.get('department', 'reception')}@{tenant_id}.de",
                    status="sent_simulated",
                    summary=f"[{str(res.get('urgency', 'normal')).upper()}] Callback {res.get('id')}: {res.get('caller_name')} ({res.get('phone')})",
                    payload={"callback_id": res.get("id"), "summary": res.get("summary")},
                )
            )

    return emitted
