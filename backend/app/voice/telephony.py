"""Twilio/Sipgate TwiML generation, live <Gather> call loop, and real Twilio SMS dispatch."""

from __future__ import annotations

import re
from typing import Any, Literal
from urllib.parse import quote
from xml.sax.saxutils import escape

import httpx

from app.config import Settings
from app.db.database import Database
from app.models.schemas import ToolExecutionRecord

_ENGLISH_MARKERS = (
    "appointment",
    "tomorrow",
    "confirmed",
    "available",
    "please",
    "thank you",
    "hello",
    "your ",
    "would you",
    "booked",
)
_GERMAN_MARKERS = (
    "termin",
    "morgen",
    "guten",
    "bitte",
    "praxis",
    "storniert",
    "verschoben",
    "vielen dank",
    "gerne",
    "ihr ",
    "sie ",
)
_TRANSFER_PHRASES = (
    "mitarbeiter",
    "mensch",
    "rezeption",
    "verbinden",
    "human",
    "operator",
    "transfer me",
    "speak to someone",
    "real person",
)
_HANGUP_PHRASES = (
    "tschüss",
    "tschuss",
    "auf wiederhören",
    "wiederhören",
    "das war alles",
    "goodbye",
    "bye",
    "that's all",
    "hang up",
)


def _twilio_voice_and_lang(
    tenant: dict[str, Any],
    spoken_text: str = "",
    caller_text: str = "",
) -> tuple[str, str]:
    """Select an appropriate Twilio Polly neural voice and BCP-47 speech language."""
    lang = str(tenant.get("language") or "bilingual")
    if lang == "en":
        return ("Polly.Joanna", "en-US")
    if lang == "de":
        return ("Polly.Vicki", "de-DE")

    caller_lower = caller_text.lower()
    if "english" in caller_lower or "englisch" in caller_lower:
        return ("Polly.Joanna", "en-US")

    lower = spoken_text.lower()
    has_umlaut = any(ch in lower for ch in "äöüß")
    has_de = has_umlaut or any(marker in lower for marker in _GERMAN_MARKERS)
    has_en = any(marker in lower for marker in _ENGLISH_MARKERS)
    if has_en and not has_de:
        return ("Polly.Joanna", "en-US")
    return ("Polly.Vicki", "de-DE")


def _action_with_tenant(action_url: str, tenant_id: str) -> str:
    """Append tenant_id query parameter to TwiML <Gather> action URL if absent."""
    if "tenant_id=" in action_url:
        return action_url
    sep = "&" if "?" in action_url else "?"
    return f"{action_url}{sep}tenant_id={quote(tenant_id, safe='')}"


def detect_call_intent(utterance: str) -> Literal["continue", "hangup", "transfer"]:
    """Detect whether the caller wants to transfer to a human or end the call."""
    lower = utterance.lower().strip()
    if any(phrase in lower for phrase in _TRANSFER_PHRASES):
        return "transfer"
    if any(phrase in lower for phrase in _HANGUP_PHRASES):
        return "hangup"
    return "continue"


def build_twiml_greeting(
    tenant: dict[str, Any],
    integration: dict[str, Any],
    action_url: str = "/api/telephony/twilio/gather",
) -> str:
    """Build valid Twilio TwiML XML announcing DSGVO disclosure and greeting for the matched tenant."""
    disclosure = str(integration.get("dsgvo_disclosure") or "").strip()
    greeting = str(tenant.get("greeting") or "Guten Tag!").strip()
    spoken = f"{disclosure} {greeting}".strip()
    voice, lang = _twilio_voice_and_lang(tenant, spoken)
    target_action = _action_with_tenant(action_url, str(tenant["id"]))
    no_input_msg = (
        "Thank you for calling. Please call back if you need assistance."
        if lang == "en-US"
        else "Vielen Dank für Ihren Anruf. Bitte rufen Sie uns gerne wieder an."
    )

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        f'  <Gather input="speech" language="{lang}" speechTimeout="auto" action="{escape(target_action)}" method="POST">\n'
        f'    <Say voice="{voice}" language="{lang}">{escape(spoken)}</Say>\n'
        "  </Gather>\n"
        f'  <Say voice="{voice}" language="{lang}">{escape(no_input_msg)}</Say>\n'
        "</Response>"
    )


def build_twiml_gather_reply(
    tenant: dict[str, Any],
    integration: dict[str, Any],
    reply_text: str,
    action_url: str = "/api/telephony/twilio/gather",
    end_call: bool = False,
    transfer_number: str = "",
    caller_text: str = "",
) -> str:
    """Build TwiML response speaking the assistant reply, then looping, transferring, or hanging up."""
    spoken = reply_text.strip() or (
        "I am sorry, I did not catch that. Could you please repeat?"
        if tenant.get("language") == "en"
        else "Entschuldigung, das habe ich nicht verstanden. Könnten Sie das bitte wiederholen?"
    )
    voice, lang = _twilio_voice_and_lang(tenant, spoken, caller_text=caller_text)
    clean_transfer = transfer_number.strip()

    if clean_transfer:
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            "<Response>\n"
            f'  <Say voice="{voice}" language="{lang}">{escape(spoken)}</Say>\n'
            f"  <Dial>{escape(clean_transfer)}</Dial>\n"
            "</Response>"
        )

    if end_call:
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            "<Response>\n"
            f'  <Say voice="{voice}" language="{lang}">{escape(spoken)}</Say>\n'
            "  <Hangup/>\n"
            "</Response>"
        )

    target_action = _action_with_tenant(action_url, str(tenant["id"]))
    no_input_msg = (
        "Thank you for calling. Goodbye."
        if lang == "en-US"
        else "Vielen Dank für Ihren Anruf. Auf Wiederhören."
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        f'  <Gather input="speech" language="{lang}" speechTimeout="auto" action="{escape(target_action)}" method="POST">\n'
        f'    <Say voice="{voice}" language="{lang}">{escape(spoken)}</Say>\n'
        "  </Gather>\n"
        f'  <Say voice="{voice}" language="{lang}">{escape(no_input_msg)}</Say>\n'
        "  <Hangup/>\n"
        "</Response>"
    )


def _to_e164(number: str) -> str:
    """Best-effort E.164 normalization for German/international phone numbers."""
    cleaned = re.sub(r"[^0-9+]", "", number.strip())
    if cleaned.startswith("00") and len(cleaned) > 4:
        return "+" + cleaned[2:]
    if cleaned.startswith("0") and not cleaned.startswith("00") and len(cleaned) >= 7:
        return "+49" + cleaned[1:]
    return cleaned


async def send_twilio_sms(
    settings: Settings | None,
    to_number: str,
    body: str,
    from_number: str = "",
) -> tuple[str, dict[str, Any]]:
    """Send a real SMS confirmation via Twilio REST API when credentials are configured."""
    to_e164 = _to_e164(to_number)
    if settings is None or not settings.twilio_sms_configured or not (to_e164.startswith("+") and len(to_e164) >= 8):
        return ("sent_simulated", {"to": to_number})

    sid = settings.twilio_account_sid.strip()
    token = settings.twilio_auth_token.strip()
    sender = from_number.strip() or settings.twilio_sms_from.strip()
    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(
                url,
                auth=(sid, token),
                data={"From": sender, "To": to_e164, "Body": body},
            )
        if 200 <= resp.status_code < 300:
            data = resp.json()
            return ("sent_twilio", {"twilio_sid": data.get("sid"), "to": to_e164, "from": sender})
        return ("twilio_sms_failed", {"error": f"HTTP {resp.status_code}: {resp.text[:200]}", "to": to_e164})
    except Exception as exc:
        return ("twilio_sms_failed", {"error": str(exc)[:200], "to": to_e164})


async def dispatch_post_turn_events(
    db: Database,
    tenant: dict[str, Any],
    tool_calls: list[ToolExecutionRecord],
    caller_phone: str = "",
    settings: Settings | None = None,
) -> list[dict[str, Any]]:
    """Emit Calendar Sync, live or simulated SMS Confirmation, and Staff Email alerts after tool execution."""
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
                sms_status, sms_meta = await send_twilio_sms(settings, recipient, sms_text)
                emitted.append(
                    db.record_notification(
                        tenant_id=tenant_id,
                        channel="sms",
                        recipient=recipient,
                        status=sms_status,
                        summary=sms_text,
                        payload={"appointment_id": apt_id, **sms_meta},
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
                sms_text = f"{tenant['name']}: Termin {apt_id} verschoben auf {new_slot}."
                sms_status, sms_meta = await send_twilio_sms(settings, recipient, sms_text)
                emitted.append(
                    db.record_notification(
                        tenant_id=tenant_id,
                        channel="sms",
                        recipient=recipient,
                        status=sms_status,
                        summary=sms_text,
                        payload={"appointment_id": apt_id, **sms_meta},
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
                sms_text = f"{tenant['name']}: Termin {apt_id} wurde storniert."
                sms_status, sms_meta = await send_twilio_sms(settings, recipient, sms_text)
                emitted.append(
                    db.record_notification(
                        tenant_id=tenant_id,
                        channel="sms",
                        recipient=recipient,
                        status=sms_status,
                        summary=sms_text,
                        payload={"appointment_id": apt_id, **sms_meta},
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
